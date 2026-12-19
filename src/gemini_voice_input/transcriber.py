import asyncio
import concurrent.futures
import datetime
import io
import logging
import math
import re
import time
import wave
from typing import Callable, Optional
from zoneinfo import ZoneInfo

import numpy as np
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


LONG_AUDIO_CHUNK_THRESHOLD_SEC = 45.0
LONG_AUDIO_TARGET_CHUNK_SEC = 38.0
LONG_AUDIO_SEARCH_WINDOW_SEC = 6.0
DEFAULT_BATCH_TIMEOUT_SEC = 25.0
DEFAULT_CONNECT_TIMEOUT_SEC = 10.0
DEFAULT_LIVE_CONNECT_TIMEOUT_SEC = 8.0


def pcm16_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)  # int16
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def split_pcm_for_batch(
    pcm_bytes: bytes,
    sample_rate: int = 16000,
    threshold_sec: float = LONG_AUDIO_CHUNK_THRESHOLD_SEC,
    target_chunk_sec: float = LONG_AUDIO_TARGET_CHUNK_SEC,
    search_window_sec: float = LONG_AUDIO_SEARCH_WINDOW_SEC,
) -> list[bytes]:
    """Splits long 16kHz int16 mono PCM audio at low-energy pause valleys so batch requests stay fast."""
    if not pcm_bytes:
        return []
    sample_bytes = 2
    usable_len = (len(pcm_bytes) // sample_bytes) * sample_bytes
    if usable_len == 0:
        return []
    total_samples = usable_len // sample_bytes
    threshold_samples = int(threshold_sec * sample_rate)
    if total_samples <= threshold_samples:
        return [pcm_bytes[:usable_len]]

    samples = np.frombuffer(pcm_bytes[:usable_len], dtype=np.int16)
    frame_samples = max(1, int(sample_rate * 0.05))  # 50ms energy window
    target_samples = max(frame_samples * 2, int(target_chunk_sec * sample_rate))
    search_samples = int(search_window_sec * sample_rate)
    min_tail_samples = int(4.0 * sample_rate)

    chunks: list[bytes] = []
    start = 0
    while start < total_samples:
        remaining = total_samples - start
        if remaining <= threshold_samples:
            chunks.append(pcm_bytes[start * sample_bytes : total_samples * sample_bytes])
            break

        ideal_cut = start + target_samples
        lo = max(start + int(15.0 * sample_rate), ideal_cut - search_samples)
        hi = min(total_samples - min_tail_samples, ideal_cut + int(2.0 * sample_rate))
        if hi <= lo + frame_samples:
            cut = min(total_samples, ideal_cut)
        else:
            region = samples[lo:hi].astype(np.float32)
            n_frames = len(region) // frame_samples
            if n_frames > 0:
                framed = region[: n_frames * frame_samples].reshape(n_frames, frame_samples)
                energies = np.mean(framed * framed, axis=1)
                best_frame = int(np.argmin(energies))
                cut = lo + best_frame * frame_samples + frame_samples // 2
            else:
                cut = ideal_cut

        chunks.append(pcm_bytes[start * sample_bytes : cut * sample_bytes])
        start = cut

    return [c for c in chunks if c]


def is_rate_limit_error(exc: Exception) -> bool:
    msg = str(exc).upper()
    return "429" in msg or "RESOURCE_EXHAUSTED" in msg or "QUOTA" in msg


def is_timeout_error(exc: Exception) -> bool:
    if isinstance(
        exc,
        (TimeoutError, asyncio.TimeoutError, concurrent.futures.TimeoutError),
    ):
        return True
    name = type(exc).__name__.upper()
    msg = str(exc).upper()
    return "TIMEOUT" in name or "TIMED OUT" in msg or "DEADLINE_EXCEEDED" in msg


_CJK_CHAR = re.compile(_CJK)


def _word_char(char: str) -> bool:
    return (char.isalnum() or char == "_") and not _CJK_CHAR.fullmatch(char)


def _join_segment(previous: str, incoming: str) -> str:
    if previous and incoming and not previous[-1].isspace() and not incoming[0].isspace():
        if (_word_char(previous[-1]) or previous[-1] in ".?!,;:") and _word_char(incoming[0]):
            return previous + " " + incoming
    return previous + incoming


def _shared_prefix(left: str, right: str) -> int:
    for i, (a, b) in enumerate(zip(left, right)):
        if a != b:
            return i
    return min(len(left), len(right))


def _meaningful(text: str) -> bool:
    return len(_CJK_CHAR.findall(text)) >= 4 or len(re.findall(r"\w+", text)) >= 2


def _suffix_overlap(left: str, right: str) -> int:
    """Find the longest usable suffix/prefix overlap in linear time."""
    if not left or not right:
        return 0
    failure = [0] * len(right)
    j = 0
    for i in range(1, len(right)):
        while j and right[j] != right[i]:
            j = failure[j - 1]
        if right[j] == right[i]:
            j += 1
        failure[i] = j
    j = 0
    for char in left[-len(right):]:
        while j and (j == len(right) or right[j] != char):
            j = failure[j - 1]
        if right[j] == char:
            j += 1
    # A complete short word or a partial word is weak evidence of a replay.
    while j:
        start = len(left) - j
        if ((not start or not (_word_char(left[start - 1]) and _word_char(left[start])))
                and (j == len(right) or not (_word_char(right[j - 1]) and _word_char(right[j])))
                and _meaningful(right[:j])):
            return j
        j = failure[j - 1]
    return 0


def _transcript_span(frame):
    words = getattr(frame, "words", None)
    if not words:
        return None
    try:
        start = float(words[0].start_offset.removesuffix("s"))
        end = float(words[-1].end_offset.removesuffix("s"))
    except (AttributeError, TypeError, ValueError):
        return None
    return (start, end) if math.isfinite(start) and math.isfinite(end) and 0 <= start < end else None


class _LiveText:
    """Merge input hypotheses within a recording using available frame boundaries."""

    def __init__(self):
        self.committed = ""
        self.active = ""
        self.interim = None
        self.span = None
        self.completed_span = None
        self._before_completed = ""
        self.new_turn = False
        self.seen_input = False
        self.model_text = ""

    @property
    def input_text(self):
        return _join_segment(self.committed, self.active)

    def _merge(self, frame):
        incoming = frame.text
        span = _transcript_span(frame)
        previous = self.input_text
        current_span = self.span or self.completed_span
        disjoint = bool(span and current_span and span[0] >= current_span[1])
        same_active = bool(span and self.span and abs(span[0] - self.span[0]) <= 0.03)
        same_completed = bool(span and self.completed_span and
                              abs(span[0] - self.completed_span[0]) <= 0.03)
        if disjoint or (incoming.startswith(("\n", "\r")) and not same_active and not same_completed):
            return previous, incoming, span
        if same_completed and not self.span:
            # An explicitly identified replay of the latest finalized segment.
            return self._before_completed, incoming, span
        if previous and incoming.startswith(previous) and incoming != previous:
            if not (self.new_turn or not self.active) or _meaningful(previous):
                return "", incoming, span or self.span
        if self.committed and self.active and incoming.startswith(self.committed):
            # A recording-wide revision may alter the current segment's suffix.
            remainder = incoming[len(self.committed):]
            if same_completed or (remainder and _meaningful(self.committed)
                                  and _shared_prefix(remainder.lstrip(), self.active.lstrip()) >= 4):
                return "", incoming, span or self.span
        if not self.active:
            return self.committed, incoming, span
        if same_active:
            return self.committed, incoming, span
        if incoming == self.active:
            if (self.new_turn or not _meaningful(incoming)) and not (span and current_span):
                return previous, incoming, span
            return self.committed, self.active, self.span
        if not self.new_turn or (span and current_span):
            if incoming.startswith(self.active):
                return self.committed, incoming, span or self.span
            if self.active.startswith(incoming):
                return self.committed, self.active, self.span
            prefix = _shared_prefix(self.active, incoming)
            if prefix >= min(len(self.active), len(incoming)) * 0.4 and _meaningful(incoming[:prefix]):
                return self.committed, incoming, span or self.span
            overlap = _suffix_overlap(self.active, incoming)
            if overlap and overlap < len(incoming):
                return self.committed, self.active + incoming[overlap:], span or self.span
        return previous, incoming, span

    def snapshot(self):
        base = self.input_text if self.seen_input else self.model_text
        if not self.interim or not self.interim.text:
            return clean_transcript_text(base), ""
        committed, active, _ = self._merge(self.interim)
        preview = clean_transcript_text(_join_segment(committed, active))
        final = clean_transcript_text(self.input_text)
        if preview.startswith(final):
            return final, preview[len(final):]
        # Render a revision as a replacement preview.
        return "", preview

    def update(self, content):
        changed = False
        transcript = getattr(content, "input_transcription", None)
        if transcript and (transcript.text or getattr(transcript, "finished", None)):
            if transcript.text:
                self.seen_input = True
                self.committed, self.active, self.span = self._merge(transcript)
                self.new_turn = False
            if getattr(transcript, "finished", None) and self.active:
                self._before_completed = self.committed
                self.committed = self.input_text
                self.completed_span = self.span
                self.active = ""
                self.span = None
            self.interim = None
            changed = True
        else:
            interim = getattr(content, "interim_input_transcription", None)
            if interim and interim.text is not None:
                self.interim = interim
                changed = True

        model = getattr(content, "model_turn", None)
        if model and not self.seen_input and not getattr(content, "interrupted", False):
            for part in model.parts or ():
                text = getattr(part, "text", None)
                if text and not getattr(part, "thought", False):
                    # The SDK defines model parts as incremental output.
                    self.model_text += text
                    changed = True
        if getattr(content, "interrupted", False) and not self.seen_input:
            changed = changed or bool(self.model_text)
            self.model_text = ""
        if getattr(content, "turn_complete", False):
            # Input transcription is independent of model turns. Use this
            # only to avoid guessing that a new utterance is overlap.
            self.new_turn = True
        return changed


class LiveTranscribeSession:
    """Streams 16kHz PCM audio to gemini-transcribe-live-1 (v1beta) in real time."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-transcribe-live-1",
        on_text_update: Optional[Callable[[str, str], None]] = None,
        connect_timeout: float = DEFAULT_LIVE_CONNECT_TIMEOUT_SEC,
    ):
        self.api_key = api_key
        self.model = model
        self.on_text_update = on_text_update
        self.connect_timeout = connect_timeout
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._audio_queue: Optional[asyncio.Queue] = None
        self._task = None
        self._text = _LiveText()
        self.error: Optional[Exception] = None
        self.connected = False
        self.started_monotonic: float = 0.0
        self.last_rx_monotonic: float = 0.0
        self.rx_count: int = 0
        self.tail_incomplete: bool = False
        self._stop_last_voice_monotonic: float = 0.0

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._audio_queue = asyncio.Queue()
        self.started_monotonic = time.monotonic()
        self._task = asyncio.run_coroutine_threadsafe(self._run(), loop)

    def push_pcm(self, pcm_chunk: bytes) -> None:
        if self._loop and self._audio_queue and not self.error:
            try:
                self._loop.call_soon_threadsafe(self._audio_queue.put_nowait, pcm_chunk)
            except RuntimeError:
                pass

    def is_silently_stalled(
        self,
        duration: float,
        last_voice_monotonic: float,
        voiced_seconds: float,
        stale_gap_sec: float = 15.0,
    ) -> bool:
        """Detects when Live WebSocket stopped emitting updates while user kept speaking."""
        if duration < 20.0 or voiced_seconds < 8.0 or self.last_rx_monotonic <= 0.0:
            return False
        return (last_voice_monotonic - self.last_rx_monotonic) >= stale_gap_sec

    def finish_and_get_text(
        self,
        timeout: float = 7.5,
        last_voice_monotonic: float = 0.0,
    ) -> str:
        self._stop_last_voice_monotonic = float(last_voice_monotonic or 0.0)
        if self._loop and self._audio_queue:
            try:
                self._loop.call_soon_threadsafe(self._audio_queue.put_nowait, None)
            except RuntimeError:
                pass
        if self._task:
            try:
                self._task.result(timeout=timeout)
            except Exception as e:
                if not self.error:
                    self.error = e
                if not self._task.done() and self._loop:
                    try:
                        self._loop.call_soon_threadsafe(self._task.cancel)
                    except RuntimeError:
                        pass
        final, interim = self._text.snapshot()
        return final + interim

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
        cm = client.aio.live.connect(model=self.model, config=config)
        session = None
        try:
            session = await asyncio.wait_for(cm.__aenter__(), timeout=self.connect_timeout)
            self.connected = True
            logger.info("Live session connected: %s (v1beta SMART + interim)", self.model)

            stream_ended = asyncio.Event()
            stream_end_time = [0.0]
            last_rx_time = [0.0]
            last_final_rx_time = [0.0]
            last_complete_rx_time = [0.0]
            post_end_got_any_rx = [False]
            post_end_got_final = [False]
            post_end_got_complete = [False]

            async def sender():
                while True:
                    chunk = await self._audio_queue.get()
                    if chunk is None:
                        stream_end_time[0] = time.monotonic()
                        stream_ended.set()
                        try:
                            await asyncio.wait_for(
                                session.send_realtime_input(audio_stream_end=True),
                                timeout=2.0,
                            )
                        except Exception:
                            pass
                        now_end = time.monotonic()
                        stream_end_time[0] = now_end
                        last_rx_time[0] = max(last_rx_time[0], now_end)
                        break
                    await asyncio.wait_for(
                        session.send_realtime_input(
                            audio=types.Blob(
                                data=chunk,
                                mime_type="audio/pcm;rate=16000",
                            )
                        ),
                        timeout=4.0,
                    )

            async def receiver():
                logged_sample = 0
                while True:
                    received = False
                    # google-genai receive() ends at an interaction boundary,
                    # even while the same microphone recording continues.
                    async for response in session.receive():
                        received = True
                        sc = getattr(response, "server_content", None)
                        if not sc:
                            continue
                        it = getattr(sc, "input_transcription", None)
                        iit = getattr(sc, "interim_input_transcription", None)
                        got_final = bool(it and (it.text or getattr(it, "finished", None)))
                        got_interim = bool(iit and iit.text is not None)
                        got_complete = bool(
                            getattr(sc, "generation_complete", False)
                            or getattr(sc, "turn_complete", False)
                            or (it and getattr(it, "finished", False))
                        )
                        changed = self._text.update(sc)
                        now_rx = time.monotonic()
                        if got_final:
                            last_final_rx_time[0] = now_rx
                            if stream_ended.is_set():
                                post_end_got_final[0] = True
                                post_end_got_any_rx[0] = True
                            last_rx_time[0] = now_rx
                        elif got_interim:
                            if stream_ended.is_set():
                                post_end_got_any_rx[0] = True
                            last_rx_time[0] = now_rx
                        if got_complete:
                            last_complete_rx_time[0] = now_rx
                            if stream_ended.is_set():
                                post_end_got_complete[0] = True
                            last_rx_time[0] = now_rx
                        if not changed:
                            continue
                        self.last_rx_monotonic = now_rx
                        self.rx_count += 1
                        final, interim = self._text.snapshot()
                        if logged_sample < 3:
                            logged_sample += 1
                            logger.info("Live RX #%d: interim_len=%d final_len=%d",
                                        logged_sample, len(interim), len(final))
                        if self.on_text_update:
                            try:
                                self.on_text_update(final, interim)
                            except Exception:
                                pass
                    if not received:
                        return
                    # Also covers SDK interaction_status=IDLE boundaries.
                    self._text.new_turn = True

            send_task = asyncio.create_task(sender())
            recv_task = asyncio.create_task(receiver())

            try:
                done, _ = await asyncio.wait((send_task, recv_task),
                                             return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
                if not send_task.done():
                    raise ConnectionError("live receive ended before audio stream")

                # Wait for Gemini Live SMART finalization after audio_stream_end=True.
                # Previously exiting after 0.55s whenever any earlier text existed truncated
                # tail words whenever the server took 0.6s-1.5s to emit the final segment.
                end_ts = stream_end_time[0] or time.monotonic()
                last_voice = self._stop_last_voice_monotonic
                has_interim_at_end = bool(self._text.interim and self._text.interim.text)
                already_settled_before_end = (
                    self._text.seen_input
                    and not has_interim_at_end
                    and last_final_rx_time[0] > 0.0
                    and last_complete_rx_time[0] > 0.0
                    and last_voice > 0.0
                    and last_final_rx_time[0] >= last_voice + 0.8
                    and end_ts >= last_voice + 1.2
                )

                base_deadline = end_ts + 4.5
                hard_deadline = end_ts + 6.0
                exited_by_timeout = False
                while not recv_task.done():
                    now = time.monotonic()
                    effective_deadline = min(hard_deadline, max(base_deadline, last_rx_time[0] + 1.5))
                    if now >= effective_deadline:
                        exited_by_timeout = True
                        break

                    has_text = any(self._text.snapshot())
                    has_interim = bool(self._text.interim and self._text.interim.text)

                    if already_settled_before_end and not post_end_got_any_rx[0] and has_text and not has_interim:
                        if now - end_ts >= 0.35:
                            break
                    elif post_end_got_final[0] and post_end_got_complete[0] and not has_interim:
                        if now - last_rx_time[0] >= 0.12:
                            break
                    elif post_end_got_final[0] and not has_interim:
                        if now - last_rx_time[0] >= 0.50:
                            break
                    elif post_end_got_complete[0] and has_text and not has_interim and self._text.seen_input:
                        if now - last_rx_time[0] >= 0.20:
                            break

                    await asyncio.sleep(0.04)

                if exited_by_timeout:
                    has_interim_now = bool(self._text.interim and self._text.interim.text)
                    if has_interim_now or (
                        not post_end_got_final[0]
                        and not already_settled_before_end
                        and last_voice > 0.0
                    ):
                        self.tail_incomplete = True

                if recv_task.done():
                    recv_task.result()
            finally:
                for task in (send_task, recv_task):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(send_task, recv_task, return_exceptions=True)
        except asyncio.CancelledError:
            if not self.error:
                self.error = TimeoutError("live session cancelled")
            raise
        except Exception as e:
            self.error = e
            logger.warning("Live session error (%s): %s", self.model, type(e).__name__)
        finally:
            if session is not None:
                try:
                    await asyncio.wait_for(cm.__aexit__(None, None, None), timeout=1.5)
                except Exception:
                    pass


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
        request_timeout_seconds: float = DEFAULT_BATCH_TIMEOUT_SEC,
        connect_timeout_seconds: float = DEFAULT_CONNECT_TIMEOUT_SEC,
    ):
        self.api_key = api_key
        self.live_model = live_model
        self.fallback_models = fallback_models or [
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
        ]
        self.short_cooldown_seconds = short_cooldown_seconds
        self.request_timeout_seconds = float(request_timeout_seconds)
        self.connect_timeout_seconds = float(connect_timeout_seconds)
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

    def _build_batch_client(self, timeout_sec: float):
        timeout_ms = max(1000, int(round(timeout_sec * 1000)))
        return genai.Client(
            api_key=self.api_key,
            http_options={
                "api_version": "v1beta",
                "timeout": timeout_ms,
                "retry_options": {"attempts": 1},
            },
        )

    def _transcribe_single_chunk(
        self,
        pcm_chunk: bytes,
        client,
        *,
        on_status: Optional[Callable[[str], None]] = None,
        chunk_label: str = "",
        local_fallback: Optional[Callable[[bytes], tuple[str, str]]] = None,
    ) -> tuple[str, str]:
        wav_bytes = pcm16_to_wav_bytes(pcm_chunk, sample_rate=16000)
        last_err: Optional[Exception] = None

        candidates = [m for m in self.fallback_models if not self.is_in_cooldown(m)]
        if not candidates:
            candidates = list(self.fallback_models)

        for idx, model in enumerate(candidates):
            if idx > 0 and on_status:
                suffix = f" {chunk_label}" if chunk_label else ""
                on_status(f"正在切换备用模型{suffix}…")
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
                    "Batch transcribed via %s in %.2fs (%d chars%s)",
                    model,
                    elapsed,
                    len(text),
                    f", {chunk_label}" if chunk_label else "",
                )
                self.last_used_model = model
                self.mark_success(model)
                return text, model
            except Exception as e:
                last_err = e
                if is_timeout_error(e):
                    logger.warning(
                        "Batch model %s timed out (%s)%s",
                        model,
                        type(e).__name__,
                        f" on {chunk_label}" if chunk_label else "",
                    )
                else:
                    logger.warning("Batch model %s failed: %s", model, type(e).__name__)
                if is_rate_limit_error(e):
                    self.mark_cooldown(model)
                continue

        if local_fallback is not None:
            if on_status:
                suffix = f" {chunk_label}" if chunk_label else ""
                on_status(f"云端超时，正在切到本地离线模型{suffix}…")
            try:
                return local_fallback(pcm_chunk)
            except Exception as e:
                last_err = e
                logger.warning("Local fallback failed on chunk: %s", type(e).__name__)

        raise RuntimeError(f"所有模型均转写失败，最后错误: {last_err}")

    def transcribe_batch_fallback(
        self,
        pcm_bytes: bytes,
        *,
        on_status: Optional[Callable[[str], None]] = None,
        local_fallback: Optional[Callable[[bytes], tuple[str, str]]] = None,
        request_timeout: Optional[float] = None,
    ) -> tuple[str, str]:
        """Tries fallback Flash-Lite models in order on v1beta with strict timeouts and long-audio chunking.
        Returns (text, model_used).
        """
        timeout_sec = self.request_timeout_seconds if request_timeout is None else float(request_timeout)
        chunks = split_pcm_for_batch(pcm_bytes, sample_rate=16000)
        if not chunks:
            return "", ""

        client = self._build_batch_client(timeout_sec)
        if len(chunks) == 1:
            return self._transcribe_single_chunk(
                chunks[0],
                client,
                on_status=on_status,
                local_fallback=local_fallback,
            )

        logger.info(
            "Long audio detected (%.1fs); splitting into %d pause-aligned chunks for fast batch transcription.",
            len(pcm_bytes) / (16000 * 2),
            len(chunks),
        )
        merged = ""
        used_model = ""
        total = len(chunks)
        for idx, chunk in enumerate(chunks, 1):
            label = f"({idx}/{total})"
            if on_status:
                on_status(f"正在分段整理长语音 {label}…")
            part_text, model_used = self._transcribe_single_chunk(
                chunk,
                client,
                on_status=on_status,
                chunk_label=label,
                local_fallback=local_fallback,
            )
            if model_used and not used_model:
                used_model = model_used
            if part_text:
                merged = _join_segment(merged, part_text)

        return clean_transcript_text(merged), used_model
