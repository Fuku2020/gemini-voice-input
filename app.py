# This guard runs before any heavy imports, logging, UI or network startup.
import sys

_instance = None
_restart_stage = None
if __name__ == "__main__":
    if "--verify-bundle" in sys.argv:
        from bundle_probe import verify_bundle
        sys.exit(verify_bundle())
    from instance import Instance
    _instance = Instance()
    if not _instance.first:
        sys.exit(0)
    if "--mutex-probe" in sys.argv:
        _instance.close()
        sys.exit(42)
    from handoff import pending_start
    _permitted, _restart_stage = pending_start()
    if not _permitted:
        _instance.close()
        sys.exit(0)

import asyncio
import logging
import os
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

from config import (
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
from local_asr import LocalASRManager
from overlay import FloatingVoiceOverlay
from quota import get_quota_snapshot, record_model_call
from web_settings import WebSettingsServer
from handoff import spawn_helper
from updater import UpdateManager
from paths import RESOURCE_DIR
from transcriber import LiveTranscribeSession, VoiceTranscriber, is_rate_limit_error
from win_utils import GlobalHotkeyListener, paste_text_at_cursor, play_beep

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
        self.root.iconbitmap(default=str(RESOURCE_DIR / "voice_input.ico"))
        self.overlay = FloatingVoiceOverlay(
            self.root,
            ui_settings=self.ui_settings,
            on_cancel=self.cancel_recording,
            on_confirm=self.confirm_recording,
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
        )
        self.web_settings.start()

        # Background asyncio loop for Live API WebSocket streaming
        self.async_loop = asyncio.new_event_loop()
        self.async_thread = threading.Thread(target=self._run_async_loop, daemon=True)
        self.async_thread.start()

        self.transcriber = self._build_transcriber()

        # Recording state
        self._stream: Optional[sd.InputStream] = None
        self._pcm_chunks: list[bytes] = []
        self._live_session: Optional[LiveTranscribeSession] = None
        self._record_start_time: float = 0.0
        self._max_timer: Optional[threading.Timer] = None

        self.tray_icon: Optional[pystray.Icon] = None
        self.hotkey = GlobalHotkeyListener(
            self.on_hotkey_pressed,
            hotkey_spec=self.cfg["hotkey"],
            on_enter=self.confirm_recording,
            on_escape=self.cancel_recording,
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

    def _stop_and_transcribe_locked(self) -> None:
        duration = time.monotonic() - self._record_start_time
        pcm_bytes = self._stop_stream_locked()
        live_session = self._live_session
        self._live_session = None

        play_beep("stop", self.cfg["enable_sound"])

        if duration < 0.25 or len(pcm_bytes) < SAMPLE_RATE * 2 * 0.2:
            logger.info("Recording too short (%.2fs), ignoring.", duration)
            self.overlay.hide()
            self._set_state("ready", "录音太短已忽略")
            return

        self._set_state("processing")
        self.overlay.show_processing()
        threading.Thread(
            target=self._finalize_worker,
            args=(pcm_bytes, live_session, duration),
            daemon=True,
        ).start()

    def _finalize_worker(
        self,
        pcm_bytes: bytes,
        live_session: Optional[LiveTranscribeSession],
        duration: float,
    ) -> None:
        t0 = time.monotonic()
        text = ""
        used_model = ""

        # 0. Pure local offline mode if user explicitly selected it
        if self.cfg["preferred_mode"] == "local":
            try:
                text = self.local_asr.transcribe_pcm(
                    pcm_bytes, model_name=self.cfg["local_asr_model"]
                )
                used_model = f"local-whisper-{self.cfg['local_asr_model']}"
            except Exception as e:
                logger.error("Local offline ASR failed: %s", e)
                self.overlay.hide()
                play_beep("error", self.cfg["enable_sound"])
                self._set_state("ready", "本地模型未就绪，请在设置中下载")
                return
        else:
            # 1. Try Live session result first
            if live_session is not None:
                try:
                    live_text = live_session.finish_and_get_text(timeout=4.5)
                    if live_session.error:
                        if is_rate_limit_error(live_session.error):
                            self.transcriber.mark_cooldown(self.cfg["live_model"])
                        logger.warning(
                            "Live transcribe failed (%s), falling back to Flash-Lite...",
                            type(live_session.error).__name__,
                        )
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

            # 2. Seamless fallback to 3.5 Flash-Lite -> 3.1 Flash-Lite
            if not text and self.cfg["api_key"]:
                try:
                    text, used_model = self.transcriber.transcribe_batch_fallback(pcm_bytes)
                    record_model_call(used_model)
                except Exception as e:
                    logger.error("Cloud transcription tiers failed (%s)", type(e).__name__)

            # 3. Optional Tier 4: Local offline ASR fallback (if enabled & downloaded)
            if not text and self.cfg.get("local_fallback_enabled"):
                local_m = self.cfg.get("local_asr_model", "base")
                if self.local_asr.is_model_downloaded(local_m):
                    try:
                        logger.info("Falling back to local offline ASR (%s)...", local_m)
                        text = self.local_asr.transcribe_pcm(pcm_bytes, model_name=local_m)
                        used_model = f"local-whisper-{local_m}"
                    except Exception as e:
                        logger.error("Local offline fallback failed: %s", e)

            if not text and not used_model:
                self.overlay.hide()
                play_beep("error", self.cfg["enable_sound"])
                self._set_state("ready", "转写失败，请查看日志")
                return

        # 3. Hide overlay, record history (anti-loss), and paste text into active window
        self.overlay.hide()
        if text:
            elapsed = time.monotonic() - t0
            try:
                append_history(text, used_model, elapsed)
            except Exception as exc:
                logger.warning("Could not append history (%s).", type(exc).__name__)
            paste_text_at_cursor(text, restore_clipboard=self.cfg["restore_clipboard"])
            play_beep("done", self.cfg["enable_sound"])
            self._set_state("ready", f"上次: {used_model} ({elapsed:.1f}s)")
        else:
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

    def _reset_cooldown_direct(self) -> None:
        self.transcriber.reset_cooldowns()
        self._set_state(self.state, "已重置模型冷却状态")

    def _on_open_settings(self, icon, item) -> None:
        self.web_settings.open_window("appearance")

    def _on_copy_last(self, icon, item) -> None:
        try:
            items = load_history()
        except OSError:
            logger.warning("Could not read history.")
            return
        if items:
            pyperclip.copy(items[0].get("text", ""))
            self._set_state(self.state, "已复制上次转写结果")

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

        logger.info("Windows global hotkey registration confirmed.")
        self.updates.start_once()
        if not self.cfg["api_key"] and not _restart_stage:
            logger.info("No API key found on startup; opening settings center.")
            self.web_settings.open_window("advanced")
        elif "--open-settings" in sys.argv:
            self.root.after(200, lambda: self.web_settings.open_window("appearance"))

        menu = pystray.Menu(
            pystray.MenuItem("设置中心", self._on_open_settings, default=True),
            pystray.MenuItem("复制上次转写", self._on_copy_last),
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


if __name__ == "__main__":
    try:
        app = GeminiVoiceInputApp()
        app.run()
    finally:
        _instance.close()
