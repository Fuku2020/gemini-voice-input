import asyncio
import datetime
import io
import logging
import re
import time
import wave
from typing import Callable, Optional
from zoneinfo import ZoneInfo

from google import genai
from google.genai import types

logger = logging.getLogger("voice_input")

BATCH_SYSTEM_PROMPT = (
    "你是一个高精度语音转文字引擎。请将用户语音准确转写为文本：\n"
    "1. 自动识别中文、英文及中英混说，准确保留专业术语、代码词汇、品牌名和快捷键名称。\n"
    "2. 中文汉字之间绝对不要插入空格；自动添加自然准确的中文标点符号，适当去除无意义的口癖（如连续的“嗯、啊、那个”），但不要改变原意。\n"
    "3. 只输出最终转写文本本身，绝对不要添加任何解释、前缀、引号或额外对话。\n"
    "4. 如果音频中只有静音或无意义杂音，直接输出空字符串。"
)

_CJK = r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]"
_CJK_PUNCT = r"[，。！？、；：（）【】《》“”‘’]"
_RE_CJK_SPACE = re.compile(rf"({_CJK})[ \t]+(?={_CJK})")
_RE_CJK_BEFORE_PUNCT = re.compile(rf"({_CJK})[ \t]+(?=[,?!.;:]|{_CJK_PUNCT})")
_RE_PUNCT_BEFORE_CJK = re.compile(rf"({_CJK_PUNCT})[ \t]+(?={_CJK})")


def clean_transcript_text(text: str) -> str:
    """Strips stray spaces inserted between Chinese characters while preserving English word spacing."""
    if not text:
        return ""
    s = text.strip()
    # Collapse spaces between CJK characters (e.g. '因 为 如 果' -> '因为如果')
    s = _RE_CJK_SPACE.sub(r"\1", s)
    # Remove stray spaces right before/after punctuation adjacent to CJK
    s = _RE_CJK_BEFORE_PUNCT.sub(r"\1", s)
    s = _RE_PUNCT_BEFORE_CJK.sub(r"\1", s)
    # Convert stray ASCII comma/question/exclamation sandwiched next to CJK to natural CJK punctuation
    s = re.sub(rf"({_CJK}),[ \t]*(?={_CJK})", r"\1，", s)
    s = re.sub(rf"({_CJK})\?[ \t]*", r"\1？", s)
    s = re.sub(rf"({_CJK})![ \t]*", r"\1！", s)
    return s.strip()


def pcm16_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)  # int16
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def is_rate_limit_error(exc: Exception) -> bool:
    msg = str(exc).upper()
    return "429" in msg or "RESOURCE_EXHAUSTED" in msg or "QUOTA" in msg


class LiveTranscribeSession:
    """Streams 16kHz PCM audio to gemini-transcribe-live-1 (v1beta) in real time."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-transcribe-live-1",
        on_text_update: Optional[Callable[[str, str], None]] = None,
    ):
        self.api_key = api_key
        self.model = model
        self.on_text_update = on_text_update
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._audio_queue: Optional[asyncio.Queue] = None
        self._task = None
        self._final_chunks: list[str] = []
        self._interim_text: str = ""
        self._seen_input_transcription: bool = False
        self.error: Optional[Exception] = None
        self.connected = False

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._audio_queue = asyncio.Queue()
        self._task = asyncio.run_coroutine_threadsafe(self._run(), loop)

    def push_pcm(self, pcm_chunk: bytes) -> None:
        if self._loop and self._audio_queue and not self.error:
            self._loop.call_soon_threadsafe(self._audio_queue.put_nowait, pcm_chunk)

    def finish_and_get_text(self, timeout: float = 5.0) -> str:
        if self._loop and self._audio_queue:
            self._loop.call_soon_threadsafe(self._audio_queue.put_nowait, None)
        if self._task:
            try:
                self._task.result(timeout=timeout)
            except Exception as e:
                if not self.error:
                    self.error = e
        combined = "".join(self._final_chunks) + self._interim_text
        return clean_transcript_text(combined)

    async def _run(self) -> None:
        client = genai.Client(
            api_key=self.api_key,
            http_options={"api_version": "v1beta"},
        )
        config = types.LiveConnectConfig(
            response_modalities=["TEXT"],
            input_audio_transcription=types.AudioTranscriptionConfig(
                mode=types.AudioTranscriptionConfigMode.SMART,
            ),
        )
        try:
            async with client.aio.live.connect(model=self.model, config=config) as session:
                self.connected = True
                logger.info("Live session connected: %s (v1beta SMART + interim)", self.model)

                stream_ended = asyncio.Event()
                last_rx_time = [0.0]

                async def sender():
                    while True:
                        chunk = await self._audio_queue.get()
                        if chunk is None:
                            try:
                                await session.send_realtime_input(audio_stream_end=True)
                            except Exception:
                                pass
                            last_rx_time[0] = time.monotonic()
                            stream_ended.set()
                            break
                        await session.send_realtime_input(
                            audio=types.Blob(
                                data=chunk,
                                mime_type="audio/pcm;rate=16000",
                            )
                        )

                async def receiver():
                    logged_sample = 0
                    async for response in session.receive():
                        sc = getattr(response, "server_content", None)
                        if not sc:
                            continue
                        got_new = False

                        # 1. Real-time self-correcting interim transcript
                        interim = getattr(sc, "interim_input_transcription", None)
                        if interim and getattr(interim, "text", None) is not None:
                            self._interim_text = interim.text or ""
                            got_new = True

                        # 2. Finalized input_transcription (primary authoritative stream)
                        it = getattr(sc, "input_transcription", None)
                        it_text = getattr(it, "text", None) if it else None
                        if it_text:
                            self._seen_input_transcription = True
                            if not self._final_chunks or self._final_chunks[-1] != it_text:
                                self._final_chunks.append(it_text)
                            self._interim_text = ""
                            got_new = True

                        # 3. Fallback model_turn text ONLY if server never sent input_transcription
                        mt = getattr(sc, "model_turn", None)
                        if mt and getattr(mt, "parts", None) and not self._seen_input_transcription:
                            for part in mt.parts:
                                txt = getattr(part, "text", None)
                                if txt:
                                    if not self._final_chunks or self._final_chunks[-1] != txt:
                                        self._final_chunks.append(txt)
                                    self._interim_text = ""
                                    got_new = True

                        if got_new:
                            last_rx_time[0] = time.monotonic()
                            if logged_sample < 3:
                                logged_sample += 1
                                logger.info(
                                    "Live RX #%d: interim=%r final_len=%d",
                                    logged_sample,
                                    self._interim_text[:30],
                                    sum(len(c) for c in self._final_chunks),
                                )
                            if self.on_text_update:
                                try:
                                    final_clean = clean_transcript_text("".join(self._final_chunks))
                                    interim_clean = clean_transcript_text(self._interim_text)
                                    self.on_text_update(final_clean, interim_clean)
                                except Exception:
                                    pass

                        if stream_ended.is_set() and getattr(sc, "turn_complete", False):
                            break

                send_task = asyncio.create_task(sender())
                recv_task = asyncio.create_task(receiver())

                await send_task
                # Fast idle flush: exit ~0.55s after last received text chunk (max 2.0s)
                deadline = time.monotonic() + 2.0
                while not recv_task.done() and time.monotonic() < deadline:
                    idle = time.monotonic() - last_rx_time[0]
                    if (self._final_chunks or self._interim_text) and idle >= 0.55:
                        break
                    await asyncio.sleep(0.05)
                if not recv_task.done():
                    recv_task.cancel()
        except Exception as e:
            self.error = e
            logger.warning("Live session error (%s): %s", self.model, type(e).__name__)


class VoiceTranscriber:
    """Manages 3-tier automatic fallback with 2-stage cooldown:
    1st 429 -> 2 min cooldown (handles RPM burst);
    2nd 429 -> skip until next Pacific midnight reset (handles daily RPD exhaustion).
    """

    def __init__(
        self,
        api_key: str,
        live_model: str = "gemini-transcribe-live-1",
        fallback_models: Optional[list[str]] = None,
        short_cooldown_seconds: int = 120,
    ):
        self.api_key = api_key
        self.live_model = live_model
        self.fallback_models = fallback_models or [
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
        ]
        self.short_cooldown_seconds = short_cooldown_seconds
        self._cooldown_until_ts: dict[str, float] = {}  # wall-clock unix timestamp
        self._hit_count: dict[str, int] = {}
        self.last_used_model: str = ""

    def _next_pacific_midnight_ts(self) -> float:
        try:
            tz = ZoneInfo("America/Los_Angeles")
        except Exception:
            tz = datetime.timezone(datetime.timedelta(hours=-8))
        now_pt = datetime.datetime.now(tz)
        next_mid = (now_pt + datetime.timedelta(days=1)).replace(
            hour=0, minute=2, second=0, microsecond=0
        )
        return next_mid.timestamp()

    def reset_cooldowns(self) -> None:
        self._cooldown_until_ts.clear()
        self._hit_count.clear()

    def is_in_cooldown(self, model: str) -> bool:
        until = self._cooldown_until_ts.get(model, 0.0)
        if until <= 0.0:
            return False
        if time.time() >= until:
            # Cooldown expired; if it was a daily lock, clear hit count too
            if self._hit_count.get(model, 0) >= 2:
                self._hit_count[model] = 0
            self._cooldown_until_ts.pop(model, None)
            return False
        return True

    def mark_success(self, model: str) -> None:
        self._hit_count[model] = 0
        self._cooldown_until_ts.pop(model, None)

    def mark_cooldown(self, model: str) -> None:
        hits = self._hit_count.get(model, 0) + 1
        self._hit_count[model] = hits
        if hits == 1:
            self._cooldown_until_ts[model] = time.time() + self.short_cooldown_seconds
            logger.warning(
                "Model %s hit 429 (#1): cooling down for %ds.",
                model,
                self.short_cooldown_seconds,
            )
        else:
            until_ts = self._next_pacific_midnight_ts()
            self._cooldown_until_ts[model] = until_ts
            local_str = datetime.datetime.fromtimestamp(until_ts).strftime("%Y-%m-%d %H:%M")
            logger.warning(
                "Model %s hit 429 (#%d): daily RPD likely exhausted, skipping until %s.",
                model,
                hits,
                local_str,
            )

    def transcribe_batch_fallback(self, pcm_bytes: bytes) -> tuple[str, str]:
        """Tries fallback Flash-Lite models in order on v1beta. Returns (text, model_used)."""
        wav_bytes = pcm16_to_wav_bytes(pcm_bytes, sample_rate=16000)
        client = genai.Client(
            api_key=self.api_key,
            http_options={"api_version": "v1beta"},
        )
        last_err: Optional[Exception] = None

        candidates = [m for m in self.fallback_models if not self.is_in_cooldown(m)]
        if not candidates:
            candidates = list(self.fallback_models)

        for model in candidates:
            try:
                t0 = time.monotonic()
                resp = client.models.generate_content(
                    model=model,
                    contents=[
                        types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
                        "请转写这段语音。",
                    ],
                    config=types.GenerateContentConfig(
                        system_instruction=BATCH_SYSTEM_PROMPT,
                        temperature=0.0,
                    ),
                )
                text = clean_transcript_text(resp.text or "")
                elapsed = time.monotonic() - t0
                logger.info(
                    "Batch transcribed via %s in %.2fs (%d chars)",
                    model,
                    elapsed,
                    len(text),
                )
                self.last_used_model = model
                self.mark_success(model)
                return text, model
            except Exception as e:
                last_err = e
                logger.warning("Batch model %s failed: %s", model, type(e).__name__)
                if is_rate_limit_error(e):
                    self.mark_cooldown(model)
                continue

        raise RuntimeError(f"所有模型均转写失败，最后错误: {last_err}")
