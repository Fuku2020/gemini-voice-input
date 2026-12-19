import asyncio
import logging
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog
from typing import Optional

import numpy as np
import pyperclip
import pystray
import sounddevice as sd
from PIL import Image, ImageDraw

from .config import (
    ENV_PATH,
    LOG_PATH,
    append_history,
    load_config,
    load_history,
    load_ui_settings,
    save_api_key,
    save_enable_sound,
    save_preferred_mode,
)
from .handoff import spawn_helper
from .local_asr import LocalASRManager
from .overlay import FloatingVoiceOverlay
from .paths import RESOURCE_DIR, get_icon_path
from .quota import get_quota_snapshot, record_model_call
from .recovery import (
    clear_failed_audio,
    get_failed_audio_info,
    load_failed_audio,
    save_failed_audio,
)
from .transcriber import (
    LiveTranscribeSession,
    VoiceTranscriber,
    is_rate_limit_error,
    is_timeout_error,
)
from .updater import UpdateManager
from .web_settings import WebSettingsServer
from .win_utils import (
    GlobalHotkeyListener,
    get_foreground_window,
    is_window_valid,
    paste_text_at_cursor,
    play_beep,
)

_restart_stage = None

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_PATH, encoding="utf-8"),
        *([logging.StreamHandler(sys.stdout)] if sys.stdout is not None else []),
    ],
)
logger = logging.getLogger("voice_input")
for _net_logger in ("httpx", "httpx2", "httpcore", "urllib3", "google_genai", "huggingface_hub"):
    logging.getLogger(_net_logger).setLevel(logging.CRITICAL)

SAMPLE_RATE = 16000
CHANNELS = 1
BLOCKSIZE = 640  # 40ms chunks at 16kHz for snappier real-time streaming
STOP_TAIL_DRAIN_SECONDS = 0.22  # Brief mic drain on Enter/stop to avoid clipping the final syllable


def make_tray_icon_image(color: str) -> Image.Image:
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((4, 4, size - 4, size - 4), fill=color, outline=(255, 255, 255, 230), width=3)
    draw.rounded_rectangle((24, 15, 40, 37), radius=8, fill="white")
    draw.arc((18, 24, 46, 46), start=0, end=180, fill="white", width=3)
    draw.line((32, 46, 32, 53), fill="white", width=3)
    draw.line((24, 53, 40, 53), fill="white", width=3)
    return img


ICON_COLORS = {
    "ready": "#22c55e",       # Green
    "recording": "#ef4444",   # Red
    "processing": "#f59e0b",  # Amber
    "no_key": "#6b7280",      # Gray
}


class GeminiVoiceInputApp:
    def __init__(self):
        self.cfg = load_config()
        self.ui_settings = load_ui_settings()
        self.state = self._idle_state()
        self._closing_for_update = False
        self.tray_icon = None
        self.lock = threading.Lock()

        # Tkinter root on main thread (hidden, hosts the floating overlay & dialogs)
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.iconbitmap(default=str(get_icon_path(RESOURCE_DIR)))
        self.overlay = FloatingVoiceOverlay(
            self.root,
            ui_settings=self.ui_settings,
            on_cancel=self.cancel_recording,
            on_confirm=self.confirm_recording,
            on_dismiss_processing=self.dismiss_processing_overlay,
            on_open_history=self.open_history_window,
            on_copy_notice=self.copy_text_to_clipboard,
            on_retry_failed=self.retry_last_failed_audio,
        )
        self.local_asr = LocalASRManager()
        self._apply_local_asr_support()
        self.state = self._idle_state()
        self.updates = UpdateManager(self._handoff_update)
        self.web_settings = WebSettingsServer(
            on_apply=self._on_apply_settings,
            on_desktop_preview=self.overlay.show_preview,
            on_hide_desktop_preview=self.overlay.hide_preview_if_active,
            on_reset_cooldown=self._reset_cooldown_direct,
            on_update_hotkey=self._on_update_hotkey,
            get_quota=self._get_quota_snapshot,
            local_asr=self.local_asr,
            updates=self.updates,
            on_update_copy_last_hotkey=self._on_update_copy_last_hotkey,
            get_failed_audio=self._get_failed_audio_info,
            on_retry_failed=self.retry_last_failed_audio,
        )
        self.web_settings.start()

        # Background asyncio loop for Live API WebSocket streaming
        self.async_loop = asyncio.new_event_loop()
        self.async_thread = threading.Thread(target=self._run_async_loop, daemon=True)
        self.async_thread.start()

        self.transcriber = self._build_transcriber()

        # Recording & anti-loss delivery state
        self._stream: Optional[sd.InputStream] = None
        self._pcm_chunks: list[bytes] = []
        self._live_session: Optional[LiveTranscribeSession] = None
        self._record_start_time: float = 0.0
        self._last_voice_time: float = 0.0
        self._voiced_seconds: float = 0.0
        self._target_hwnd: int = 0
        self._overlay_dismissed_during_processing: bool = False
        self._max_timer: Optional[threading.Timer] = None

        self.tray_icon: Optional[pystray.Icon] = None
        self.hotkey = GlobalHotkeyListener(
            self.on_hotkey_pressed,
            hotkey_spec=self.cfg["hotkey"],
            on_enter=self.confirm_recording,
            on_escape=self.cancel_recording,
            copy_last_hotkey_spec=self.cfg.get("copy_last_hotkey", ""),
            on_copy_last=self.copy_last_transcript,
        )
        self._last_status_note = f"按 {self.hotkey.hotkey_spec} 开始/结束说话"

    def _run_async_loop(self) -> None:
        asyncio.set_event_loop(self.async_loop)
        self.async_loop.run_forever()

    def _get_quota_snapshot(self) -> dict:
        models = [self.cfg["live_model"]] + list(self.cfg["fallback_models"])
        return get_quota_snapshot(models, transcriber=self.transcriber)

    def _build_transcriber(self) -> VoiceTranscriber:
        return VoiceTranscriber(
            api_key=self.cfg["api_key"],
            live_model=self.cfg["live_model"],
            fallback_models=self.cfg["fallback_models"],
        )

    def _idle_state(self) -> str:
        return "ready" if self.cfg["api_key"] or self.cfg["preferred_mode"] == "local" else "no_key"

    def _apply_local_asr_support(self) -> None:
        if not self.local_asr.is_supported():
            self.cfg["preferred_mode"] = "live"
            self.cfg["local_fallback_enabled"] = False

    def reload_config(self) -> None:
        self.cfg = load_config()
        self._apply_local_asr_support()
        self.transcriber = self._build_transcriber()
        if self.state not in {"recording", "processing"}:
            self._set_state(self._idle_state())

    def _set_state(self, new_state: str, note: Optional[str] = None) -> None:
        self.state = new_state
        if note is not None:
            self._last_status_note = note
        if self.tray_icon:
            self.tray_icon.icon = make_tray_icon_image(ICON_COLORS.get(new_state, "#6b7280"))
            hk = self.hotkey.hotkey_spec
            title_map = {
                "ready": f"Gemini 语音输入 (就绪) - {self._last_status_note}",
                "recording": f"Gemini 语音输入 (录音中... 再按 {hk} 结束)",
                "processing": "Gemini 语音输入 (转写上屏中...)",
                "no_key": "Gemini 语音输入 (未配置 API Key，右键设置中心配置)",
            }
            self.tray_icon.title = title_map.get(new_state, "Gemini 语音输入")[:127]

    def prompt_api_key_dialog(self) -> None:
        def _ask():
            key = simpledialog.askstring(
                "配置 Gemini API Key",
                "请粘贴你的 Google AI Studio API Key：\n"
                "(免费获取地址：https://aistudio.google.com/apikey)\n\n"
                "保存后将写入 .env 文件，随时可右键托盘图标修改。",
                parent=self.root,
            )
            if key and key.strip():
                save_api_key(key.strip())
                self.reload_config()

        self.root.after(0, _ask)

    def on_hotkey_pressed(self) -> None:
        with self.lock:
            if self._closing_for_update:
                return
            is_local_only = self.cfg["preferred_mode"] == "local"
            if self.state == "no_key" and not is_local_only:
                self.web_settings.open_window("advanced")
                return
            if self.state == "processing":
                logger.info("Ignoring Alt+E while previous transcription is still processing.")
                return
            if self.state == "ready":
                self._start_recording_locked()
            elif self.state == "recording":
                self._stop_and_transcribe_locked()

    def confirm_recording(self) -> None:
        with self.lock:
            if self.state == "recording":
                self._stop_and_transcribe_locked()

    def _audio_callback(self, indata, frames, time_info, status) -> None:
        if status:
            logger.debug("Audio status: %s", status)
        # Compute normalized RMS amplitude for floating waveform animation
        rms = float(np.sqrt(np.mean(indata.astype(np.float32) ** 2))) / 32768.0
        if rms > 0.012:
            self._last_voice_time = time.monotonic()
            self._voiced_seconds += BLOCKSIZE / SAMPLE_RATE
        # Boost quiet voice slightly for pleasant visual responsiveness
        norm_level = min(1.0, rms * 14.0)
        self.overlay.update_audio_level(norm_level)

        pcm_bytes = indata.tobytes()
        self._pcm_chunks.append(pcm_bytes)
        if self._live_session:
            self._live_session.push_pcm(pcm_bytes)

    def _start_recording_locked(self) -> None:
        self._pcm_chunks = []
        self._live_session = None
        self._record_start_time = time.monotonic()
        self._last_voice_time = self._record_start_time
        self._voiced_seconds = 0.0
        self._target_hwnd = get_foreground_window()
        self._overlay_dismissed_during_processing = False

        use_live = (
            self.cfg["preferred_mode"] == "live"
            and bool(self.cfg["api_key"])
            and not self.transcriber.is_in_cooldown(self.cfg["live_model"])
        )
        if use_live:
            self._live_session = LiveTranscribeSession(
                api_key=self.cfg["api_key"],
                model=self.cfg["live_model"],
                on_text_update=self.overlay.update_live_text,
            )
            self._live_session.start(self.async_loop)

        try:
            self._stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                blocksize=BLOCKSIZE,
                callback=self._audio_callback,
            )
            self._stream.start()
        except Exception as e:
            logger.error("Failed to open microphone: %s", e)
            play_beep("error", self.cfg["enable_sound"])
            self._live_session = None
            self.overlay.hide()
            self._set_state("ready", f"麦克风打开失败: {e}")
            return

        self._set_state("recording")
        self.overlay.show_recording()
        if self.cfg.get("enter_to_confirm", True):
            self.hotkey.set_recording_keys_active(True)
        play_beep("start", self.cfg["enable_sound"])
        logger.info("Recording started (mode=%s).", "live" if use_live else "batch")

        if self._max_timer:
            self._max_timer.cancel()
        self._max_timer = threading.Timer(
            self.cfg["max_record_seconds"], self._auto_stop_if_recording
        )
        self._max_timer.daemon = True
        self._max_timer.start()

    def _auto_stop_if_recording(self) -> None:
        with self.lock:
            if self.state == "recording":
                logger.info("Max record duration reached; auto-stopping.")
                self._stop_and_transcribe_locked()

    def _stop_stream_locked(self) -> bytes:
        self.hotkey.set_recording_keys_active(False)
        if self._max_timer:
            self._max_timer.cancel()
            self._max_timer = None
        if self._stream:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        return b"".join(self._pcm_chunks)

    def cancel_recording(self) -> None:
        with self.lock:
            if self.state != "recording":
                return
            self._stop_stream_locked()
            if self._live_session:
                try:
                    self._live_session.finish_and_get_text(timeout=0.5)
                except Exception:
                    pass
                self._live_session = None
            self.overlay.hide()
            self._set_state("ready", "已取消本次录音")
            play_beep("error", self.cfg["enable_sound"])
            logger.info("Recording cancelled by user.")

    def dismiss_processing_overlay(self) -> None:
        """Hides the floating capsule during processing without cancelling transcription."""
        with self.lock:
            if self.state != "processing":
                return
            self._overlay_dismissed_during_processing = True
            self.overlay.hide()
            self._set_state("processing", "后台转写中… 完成后自动存入剪贴板与历史")
            logger.info("Processing overlay dismissed to background; transcription continues.")

    def _stop_and_transcribe_locked(self) -> None:
        press_duration = time.monotonic() - self._record_start_time
        target_hwnd = self._target_hwnd
        stream = self._stream
        live_session = self._live_session
        pcm_chunks = self._pcm_chunks
        record_start_time = self._record_start_time

        self.hotkey.set_recording_keys_active(False)
        if self._max_timer:
            self._max_timer.cancel()
            self._max_timer = None
        self._overlay_dismissed_during_processing = False

        play_beep("stop", self.cfg["enable_sound"])

        if press_duration < 0.25:
            self._stop_stream_locked()
            if live_session:
                try:
                    live_session.finish_and_get_text(timeout=0.5)
                except Exception:
                    pass
            self._live_session = None
            logger.info("Recording too short (%.2fs), ignoring.", press_duration)
            self.overlay.hide()
            self._set_state("ready", "录音太短已忽略")
            return

        self._set_state("processing")
        self.overlay.show_processing()
        threading.Thread(
            target=self._drain_and_finalize_worker,
            args=(stream, pcm_chunks, live_session, record_start_time, target_hwnd),
            daemon=True,
        ).start()

    def _drain_and_finalize_worker(
        self,
        stream: Optional[sd.InputStream],
        pcm_chunks: list[bytes],
        live_session: Optional[LiveTranscribeSession],
        record_start_time: float,
        target_hwnd: int,
    ) -> None:
        # Keep the mic stream draining briefly after Enter/stop so the OS audio buffer
        # and the speaker's final syllable are captured cleanly before ending the stream.
        if stream is not None and STOP_TAIL_DRAIN_SECONDS > 0:
            time.sleep(STOP_TAIL_DRAIN_SECONDS)

        with self.lock:
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
            if self._stream is stream:
                self._stream = None
            if self._live_session is live_session:
                self._live_session = None
            last_voice_time = self._last_voice_time
            voiced_seconds = self._voiced_seconds
            pcm_bytes = b"".join(pcm_chunks)
            duration = time.monotonic() - record_start_time

        if len(pcm_bytes) < SAMPLE_RATE * 2 * 0.2:
            if live_session:
                try:
                    live_session.finish_and_get_text(timeout=0.5)
                except Exception:
                    pass
            logger.info("Recording audio too short (%d bytes), ignoring.", len(pcm_bytes))
            self.overlay.hide()
            self._set_state("ready", "录音太短已忽略")
            return

        self._finalize_worker(
            pcm_bytes,
            live_session,
            duration,
            target_hwnd=target_hwnd,
            last_voice_time=last_voice_time,
            voiced_seconds=voiced_seconds,
            is_retry=False,
        )

    def _refresh_tray_menu(self) -> None:
        tray = getattr(self, "tray_icon", None)
        if tray is not None:
            try:
                tray.update_menu()
            except Exception:
                pass

    def _get_failed_audio_info(self) -> Optional[dict]:
        return get_failed_audio_info()

    def has_failed_audio(self) -> bool:
        return get_failed_audio_info() is not None

    def open_history_window(self) -> None:
        ws = getattr(self, "web_settings", None)
        if ws is not None:
            ws.open_window("history")

    def copy_text_to_clipboard(self, text: str) -> None:
        if not text:
            return
        try:
            pyperclip.copy(text)
            self._set_state(self.state, f"已复制到剪贴板（{len(text)}字）")
        except Exception as exc:
            logger.warning("Failed to copy text to clipboard (%s).", type(exc).__name__)

    def copy_last_transcript(self) -> bool:
        try:
            items = load_history()
        except OSError:
            logger.warning("Could not read history.")
            return False
        if not items:
            self._set_state(self.state, "暂无历史转写记录")
            return False
        txt = items[0].get("text", "")
        if not txt:
            return False
        try:
            pyperclip.copy(txt)
        except Exception as exc:
            logger.warning("Failed to copy last transcript (%s).", type(exc).__name__)
            return False
        self._set_state(self.state, f"已复制上次转写（共 {len(txt)} 字）")
        overlay = getattr(self, "overlay", None)
        if overlay is not None and hasattr(overlay, "show_notice") and self.state not in {"recording", "processing"}:
            overlay.show_notice(
                title=f"已复制上次转写（共 {len(txt)} 字）",
                subtitle="直接 Ctrl+V 即可粘贴 · 更多记录见历史",
                text=txt,
                duration=4.0,
                kind="copied",
            )
        return True

    def retry_last_failed_audio(self) -> tuple[bool, str]:
        with self.lock:
            if getattr(self, "_closing_for_update", False):
                return False, "正在更新重启，暂无法重试"
            if self.state in {"recording", "processing"}:
                return False, "当前正在录音或转写中，请稍候"
            loaded = load_failed_audio()
            if not loaded:
                return False, "当前没有待重试的失败录音"
            pcm_bytes, meta = loaded
            duration = float(meta.get("duration", 0.0))
            self._overlay_dismissed_during_processing = False
            self._set_state("processing", "正在重新转写保留的录音…")
            if hasattr(self.overlay, "show_processing"):
                self.overlay.show_processing(status="正在重新转写保留的录音…")
            threading.Thread(
                target=self._finalize_worker,
                args=(pcm_bytes, None, duration),
                kwargs={"target_hwnd": 0, "is_retry": True},
                daemon=True,
            ).start()
            return True, "已开始重新转写上次保留的录音"

    def _safe_set_processing_status(self, message: str) -> None:
        if getattr(self, "_overlay_dismissed_during_processing", False):
            return
        overlay = getattr(self, "overlay", None)
        if overlay is not None and hasattr(overlay, "set_processing_status"):
            overlay.set_processing_status(message)

    def _deliver_anti_loss_notice(
        self,
        text: str,
        title: str,
        subtitle: str,
        used_model: str,
        elapsed: float,
    ) -> None:
        try:
            pyperclip.copy(text)
        except Exception as exc:
            logger.warning("Failed to copy transcript to clipboard (%s).", type(exc).__name__)
        overlay = getattr(self, "overlay", None)
        if overlay is not None and hasattr(overlay, "show_notice"):
            overlay.show_notice(title=title, subtitle=subtitle, text=text, duration=8.0, kind="saved")
        elif overlay is not None:
            overlay.hide()
        play_beep("done", self.cfg.get("enable_sound", False))
        self._set_state("ready", f"已存入剪贴板与历史 ({len(text)}字 · {used_model} {elapsed:.1f}s)")

    def _finalize_worker(
        self,
        pcm_bytes: bytes,
        live_session: Optional[LiveTranscribeSession],
        duration: float,
        target_hwnd: Optional[int] = None,
        last_voice_time: float = 0.0,
        voiced_seconds: float = 0.0,
        is_retry: bool = False,
    ) -> None:
        t0 = time.monotonic()
        text = ""
        used_model = ""
        partial_live_text = ""
        fail_reason = "网络异常或模型响应超时"
        staged_long_audio = False

        # For long recordings, stage raw audio immediately so even unexpected interruption never loses it.
        if duration >= 15.0 and len(pcm_bytes) >= SAMPLE_RATE * 2 and not is_retry:
            try:
                save_failed_audio(pcm_bytes, duration=duration, reason="转写进行中自动保护底稿")
                staged_long_audio = True
            except Exception:
                pass

        local_asr = getattr(self, "local_asr", None)
        local_fallback_fn = None
        if (
            local_asr is not None
            and self.cfg.get("local_fallback_enabled")
            and local_asr.is_model_downloaded(self.cfg.get("local_asr_model", "base"))
        ):
            local_m = self.cfg.get("local_asr_model", "base")

            def _run_local_chunk(chunk_pcm: bytes) -> tuple[str, str]:
                return local_asr.transcribe_pcm(chunk_pcm, model_name=local_m), f"local-whisper-{local_m}"

            local_fallback_fn = _run_local_chunk

        def _set_status(msg: str) -> None:
            GeminiVoiceInputApp._safe_set_processing_status(self, msg)

        def _refresh_menu() -> None:
            GeminiVoiceInputApp._refresh_tray_menu(self)

        def _deliver_notice(t: str, title: str, subtitle: str, model_name: str, el: float) -> None:
            GeminiVoiceInputApp._deliver_anti_loss_notice(self, t, title, subtitle, model_name, el)

        # 0. Pure local offline mode if user explicitly selected it
        if self.cfg["preferred_mode"] == "local":
            try:
                _set_status("正在使用本地离线模型转写…")
                text = local_asr.transcribe_pcm(
                    pcm_bytes, model_name=self.cfg["local_asr_model"]
                )
                used_model = f"local-whisper-{self.cfg['local_asr_model']}"
            except Exception as e:
                logger.error("Local offline ASR failed: %s", e)
                fail_reason = "本地离线模型未就绪"
                if pcm_bytes:
                    try:
                        save_failed_audio(pcm_bytes, duration=duration, reason=fail_reason)
                        _refresh_menu()
                    except Exception:
                        pass
                if hasattr(self.overlay, "show_retry_notice"):
                    self.overlay.show_retry_notice(
                        title="本地转写失败 · 录音已安全保留",
                        subtitle="本地模型未就绪，请在设置中心下载后点击重试",
                    )
                else:
                    self.overlay.hide()
                play_beep("error", self.cfg["enable_sound"])
                self._set_state("ready", "本地模型未就绪，录音已保留")
                return
        else:
            # 1. Try Live session result first
            if live_session is not None:
                try:
                    live_timeout = 8.0 if duration > 45.0 else 7.5
                    try:
                        live_text = live_session.finish_and_get_text(
                            timeout=live_timeout,
                            last_voice_monotonic=last_voice_time,
                        )
                    except TypeError:
                        live_text = live_session.finish_and_get_text(timeout=live_timeout)
                    partial_live_text = (live_text or "").strip()
                    stalled = (
                        hasattr(live_session, "is_silently_stalled")
                        and live_session.is_silently_stalled(
                            duration, last_voice_time, voiced_seconds
                        )
                    )
                    tail_incomplete = bool(getattr(live_session, "tail_incomplete", False))
                    if live_session.error:
                        if is_rate_limit_error(live_session.error):
                            self.transcriber.mark_cooldown(self.cfg["live_model"])
                        elif is_timeout_error(live_session.error):
                            fail_reason = "实时流响应超时"
                        logger.warning(
                            "Live transcribe failed (%s), falling back to Flash-Lite...",
                            type(live_session.error).__name__,
                        )
                        _set_status("实时流偏慢，正在切换备用模型…")
                    elif stalled:
                        logger.warning(
                            "Live session stalled silently before speech ended (audio=%.1fs); falling back to batch.",
                            duration,
                        )
                        _set_status("长语音实时流中断，正在完整重转…")
                    elif tail_incomplete:
                        logger.warning(
                            "Live session did not finalize tail after stop (audio=%.1fs); falling back to batch.",
                            duration,
                        )
                        _set_status("实时流尾音未收口，正在完整补转…")
                    elif live_text:
                        text = live_text
                        used_model = self.cfg["live_model"]
                        self.transcriber.mark_success(used_model)
                        record_model_call(used_model)
                        logger.info(
                            "Live transcribed via %s in %.2fs after stop (audio=%.1fs, %d chars)",
                            used_model,
                            time.monotonic() - t0,
                            duration,
                            len(text),
                        )
                    else:
                        logger.info("Live returned empty text, trying Flash-Lite fallback...")
                except Exception as e:
                    logger.warning("Live finalize error (%s), falling back to Flash-Lite.", type(e).__name__)
                    _set_status("实时流异常，正在切换备用模型…")

            # 2. Seamless fallback to 3.5 Flash-Lite -> 3.1 Flash-Lite (with strict timeouts & long-audio chunking)
            if not text and self.cfg.get("api_key"):
                try:
                    if duration > 45.0:
                        _set_status("正在分段整理长语音…")
                    text, used_model = self.transcriber.transcribe_batch_fallback(
                        pcm_bytes,
                        on_status=_set_status,
                        local_fallback=local_fallback_fn,
                    )
                    if used_model and not used_model.startswith("local-"):
                        record_model_call(used_model)
                except Exception as e:
                    if is_timeout_error(e):
                        fail_reason = "云端模型响应超时"
                    else:
                        fail_reason = "云端转写请求失败"
                    logger.error("Cloud transcription tiers failed (%s)", type(e).__name__)

            # 3. Optional Tier 4: Local offline ASR fallback (if enabled & downloaded and not yet used)
            if not text and local_fallback_fn is not None:
                try:
                    _set_status("云端不可用，正在切到本地离线模型…")
                    logger.info("Falling back to local offline ASR...")
                    text, used_model = local_fallback_fn(pcm_bytes)
                except Exception as e:
                    logger.error("Local offline fallback failed: %s", e)

            if not text and not used_model:
                # Preserve failed audio for one-click retry so long speech is NEVER wasted
                if pcm_bytes:
                    try:
                        save_failed_audio(
                            pcm_bytes,
                            duration=duration,
                            reason=fail_reason,
                            partial_text=partial_live_text,
                        )
                        _refresh_menu()
                    except Exception:
                        pass
                dur_label = f"{int(round(duration))} 秒" if duration >= 1 else "刚才"
                if hasattr(self.overlay, "show_retry_notice"):
                    self.overlay.show_retry_notice(
                        title="转写中断 · 录音已安全保留",
                        subtitle=f"刚录制的 {dur_label} 语音未丢失（{fail_reason}），点击立即重新转写。",
                    )
                else:
                    self.overlay.hide()
                play_beep("error", self.cfg["enable_sound"])
                self._set_state("ready", "转写失败，录音已保留 · 右键托盘可重试")
                return

        # 4. ALWAYS persist to history FIRST (100% anti-loss)
        if text:
            elapsed = time.monotonic() - t0
            try:
                append_history(text, used_model, elapsed)
            except Exception as exc:
                logger.warning("Could not append history (%s).", type(exc).__name__)
            if staged_long_audio or is_retry:
                clear_failed_audio()
                _refresh_menu()

            # 5. Focus-safe delivery: only auto-paste if target window still has focus & overlay wasn't dismissed
            eff_target = target_hwnd if target_hwnd is not None else getattr(self, "_target_hwnd", 0)
            overlay_dismissed = bool(getattr(self, "_overlay_dismissed_during_processing", False))
            focus_changed = False
            if eff_target:
                current_hwnd = get_foreground_window()
                focus_changed = (current_hwnd != eff_target) or (not is_window_valid(eff_target))

            if is_retry:
                _deliver_notice(
                    text,
                    title=f"重试转写成功（共 {len(text)} 字）",
                    subtitle="已自动存入剪贴板与历史 · 直接 Ctrl+V",
                    model_name=used_model,
                    el=elapsed,
                )
            elif focus_changed:
                logger.info(
                    "Foreground window changed during transcription; skipping blind paste and keeping clipboard."
                )
                _deliver_notice(
                    text,
                    title=f"已转写完成（共 {len(text)} 字）· 防丢已生效",
                    subtitle="已存剪贴板与历史，切回直接 Ctrl+V，不丢字",
                    model_name=used_model,
                    el=elapsed,
                )
            elif overlay_dismissed:
                _deliver_notice(
                    text,
                    title=f"后台转写完成（共 {len(text)} 字）",
                    subtitle="已自动存入剪贴板与历史 · 直接 Ctrl+V",
                    model_name=used_model,
                    el=elapsed,
                )
            else:
                self.overlay.hide()
                pasted = paste_text_at_cursor(text, restore_clipboard=self.cfg["restore_clipboard"])
                if pasted is False:
                    logger.warning("Auto-paste reported failure; falling back to clipboard + anti-loss notice.")
                    _deliver_notice(
                        text,
                        title=f"已转写完成（共 {len(text)} 字）· 未能自动上屏",
                        subtitle="已自动存入剪贴板与历史 · 直接 Ctrl+V",
                        model_name=used_model,
                        el=elapsed,
                    )
                else:
                    play_beep("done", self.cfg["enable_sound"])
                    self._set_state("ready", f"上次: {used_model} ({elapsed:.1f}s)")
        else:
            if staged_long_audio:
                clear_failed_audio()
                _refresh_menu()
            self.overlay.hide()
            self._set_state("ready", "未检测到有效语音")

    # --- Tray menu actions ---
    def _on_apply_settings(self, new_ui: dict) -> None:
        self.ui_settings = dict(new_ui)
        self.overlay.apply_settings(self.ui_settings)
        self.reload_config()

    def _on_update_hotkey(self, new_spec: str) -> tuple[bool, str]:
        ok, msg = self.hotkey.update_hotkey(new_spec)
        if ok:
            self.cfg["hotkey"] = msg
            self._set_state(self.state, f"按 {msg} 开始/结束说话")
            logger.info("Global hotkey updated to: %s", msg)
        return ok, msg

    def _on_update_copy_last_hotkey(self, new_spec: str) -> tuple[bool, str]:
        ok, msg = self.hotkey.update_copy_last_hotkey(new_spec)
        if ok:
            self.cfg["copy_last_hotkey"] = msg
            logger.info("Copy-last hotkey updated to: %s", msg or "(disabled)")
        return ok, msg

    def _reset_cooldown_direct(self) -> None:
        self.transcriber.reset_cooldowns()
        self._set_state(self.state, "已重置模型冷却状态")

    def _on_open_settings(self, icon, item) -> None:
        self.web_settings.open_window("appearance")

    def _on_open_history(self, icon, item) -> None:
        self.web_settings.open_window("history")

    def _on_copy_last(self, icon, item) -> None:
        self.copy_last_transcript()

    def _on_retry_failed(self, icon, item) -> None:
        self.retry_last_failed_audio()

    def _handoff_update(self, command, stage):
        with self.lock:
            if (self._closing_for_update or self.state in {"recording", "processing"}
                    or self.local_asr.get_status()["downloading"]):
                return False
            if not spawn_helper(command, stage):
                return False
            self._closing_for_update = True
        self.root.after(350, lambda: self._on_quit(self.tray_icon, None))
        return True

    def _on_quit(self, icon, item) -> None:
        self.hotkey.stop()
        self.web_settings.stop()
        self.async_loop.call_soon_threadsafe(self.async_loop.stop)
        if icon:
            icon.stop()
        self.root.after(0, self.root.quit)

    def run(self) -> None:
        self.hotkey.start()
        if self.hotkey.register_error:
            logger.error(self.hotkey.register_error)
            messagebox.showerror(
                "Gemini 语音输入",
                f"全局快捷键 {self.hotkey.hotkey_spec} 注册失败（可能已被其他程序占用）：\n{self.hotkey.register_error}",
                parent=self.root,
            )
            return

        if self.hotkey.copy_last_register_error:
            logger.warning("Optional copy-last hotkey unavailable: %s", self.hotkey.copy_last_register_error)

        logger.info("Windows global hotkey registration confirmed.")
        self.updates.start_once()
        if not self.cfg["api_key"] and not _restart_stage:
            logger.info("No API key found on startup; opening settings center.")
            self.web_settings.open_window("advanced")
        elif "--open-settings" in sys.argv:
            self.root.after(200, lambda: self.web_settings.open_window("appearance"))

        menu = pystray.Menu(
            pystray.MenuItem("复制上次转写结果", self._on_copy_last),
            pystray.MenuItem("查看全部转写历史", self._on_open_history),
            pystray.MenuItem(
                "重新转写上次失败录音",
                self._on_retry_failed,
                visible=lambda item: self.has_failed_audio(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("设置中心", self._on_open_settings, default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", self._on_quit),
        )

        self.tray_icon = pystray.Icon(
            "gemini_voice_input",
            make_tray_icon_image(ICON_COLORS.get(self.state, "#6b7280")),
            "Gemini 语音输入 (按 Alt+E 开始/结束)",
            menu,
        )
        self._set_state(self.state)
        self.tray_icon.run_detached()
        logger.info("Gemini Voice Input started! Press Alt+E to start/stop speaking.")
        if self.web_settings.verify_startup():
            logger.info("Settings startup self-check passed (HTML 200, authenticated version %s).",
                        self.updates.version()["version"])
            if _restart_stage:
                _restart_stage.joinpath("ready").write_text(f"{os.getpid()} {self.updates.version()['version']}", encoding="ascii")
        history_total = self.web_settings.verify_history_startup()
        if history_total is not None:
            logger.info("Settings history self-check passed (history/state 200, %d entries; PNG/JPEG 200).",
                        history_total)
        else:
            logger.warning("Settings history self-check failed.")
        self.root.mainloop()


def run_app(restart_stage=None) -> None:
    global _restart_stage
    _restart_stage = restart_stage
    app = GeminiVoiceInputApp()
    app.run()


def main() -> None:
    from . import main as _entry

    _entry()


if __name__ == "__main__":
    main()
