import asyncio
from contextlib import asynccontextmanager
from http.client import HTTPConnection
import json
import logging
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from gemini_voice_input import config, recovery
from gemini_voice_input.portable import safe_path
from gemini_voice_input.transcriber import (
    LiveTranscribeSession,
    VoiceTranscriber,
    is_timeout_error,
    split_pcm_for_batch,
)
from gemini_voice_input.updater import UpdateError
from gemini_voice_input.web_settings import WebSettingsServer
from gemini_voice_input.win_utils import GlobalHotkeyListener


def _make_pcm_with_pauses(total_sec: int, pause_at_secs: tuple[int, ...], sr: int = 16000) -> bytes:
    """Create synthetic 16kHz int16 speech-like tone with silent pauses at given timestamps."""
    samples = np.full(total_sec * sr, 4000, dtype=np.int16)
    for sec in pause_at_secs:
        lo = max(0, int((sec - 0.3) * sr))
        hi = min(len(samples), int((sec + 0.3) * sr))
        samples[lo:hi] = 0
    return samples.tobytes()


class LongSpeechResilienceTests(unittest.TestCase):
    def test_split_pcm_short_audio_stays_single_chunk(self):
        pcm = _make_pcm_with_pauses(35, (15,))
        chunks = split_pcm_for_batch(pcm, sample_rate=16000)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0], pcm)

    def test_split_pcm_long_audio_cuts_at_silence_valleys_losslessly(self):
        # 115s audio with explicit quiet pauses at 36s and 74s
        pcm = _make_pcm_with_pauses(115, (36, 74))
        chunks = split_pcm_for_batch(pcm, sample_rate=16000)
        self.assertEqual(len(chunks), 3)
        self.assertEqual(b"".join(chunks), pcm)
        first_cut_sec = len(chunks[0]) / (16000 * 2)
        second_cut_sec = (len(chunks[0]) + len(chunks[1])) / (16000 * 2)
        self.assertAlmostEqual(first_cut_sec, 36.0, delta=0.5)
        self.assertAlmostEqual(second_cut_sec, 74.0, delta=0.5)

    def test_batch_client_sets_strict_timeout_and_single_attempt(self):
        vt = VoiceTranscriber(api_key="synthetic", request_timeout_seconds=22.0)
        client = vt._build_batch_client(22.0)
        req = client._api_client._build_request("post", "models/x:generateContent", {})
        self.assertEqual(req.timeout, 22.0)
        self.assertEqual(client._api_client._retry.stop.max_attempt_number, 1)

    def test_batch_timeout_triggers_immediate_fallback_to_next_tier(self):
        vt = VoiceTranscriber(
            api_key="synthetic",
            fallback_models=["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"],
            request_timeout_seconds=15.0,
        )
        calls = []
        statuses = []

        def fake_generate_content(*, model, contents, config):
            calls.append(model)
            if model == "gemini-3.5-flash-lite":
                raise TimeoutError("ReadTimeout on primary batch tier")
            return SimpleNamespace(text="降级模型成功转写。")

        fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=fake_generate_content))
        with patch.object(vt, "_build_batch_client", return_value=fake_client):
            text, used = vt.transcribe_batch_fallback(b"\x01\x00" * 16000 * 5, on_status=statuses.append)

        self.assertEqual(calls, ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"])
        self.assertEqual(used, "gemini-3.1-flash-lite")
        self.assertEqual(text, "降级模型成功转写。")
        self.assertTrue(any("备用模型" in s for s in statuses))
        self.assertTrue(is_timeout_error(TimeoutError("timed out")))

    def test_long_audio_chunking_with_partial_cloud_failure_and_local_fallback(self):
        vt = VoiceTranscriber(
            api_key="synthetic",
            fallback_models=["gemini-3.5-flash-lite"],
        )
        pcm = _make_pcm_with_pauses(95, (37, 74))
        chunk_index = {"n": 0}
        statuses = []

        def fake_generate_content(*, model, contents, config):
            chunk_index["n"] += 1
            if chunk_index["n"] == 2:
                raise TimeoutError("chunk 2 stalled")
            return SimpleNamespace(text=f"第{chunk_index['n']}段内容。")

        fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=fake_generate_content))
        with patch.object(vt, "_build_batch_client", return_value=fake_client):
            text, used = vt.transcribe_batch_fallback(
                pcm,
                on_status=statuses.append,
                local_fallback=lambda chunk: ("本地补齐的第二段。", "local-whisper-base"),
            )

        self.assertEqual(text, "第1段内容。本地补齐的第二段。第3段内容。")
        self.assertEqual(used, "gemini-3.5-flash-lite")
        self.assertTrue(any("(1/3)" in s for s in statuses))
        self.assertTrue(any("(2/3)" in s for s in statuses))
        self.assertTrue(any("本地离线模型" in s for s in statuses))

    def test_live_silent_stall_detection(self):
        live = LiveTranscribeSession("synthetic")
        live.last_rx_monotonic = 100.0
        # User kept speaking actively until t=120s (20s gap after last RX)
        self.assertTrue(live.is_silently_stalled(duration=65.0, last_voice_monotonic=120.0, voiced_seconds=25.0))
        # Normal live session still receiving updates near end of speech
        self.assertFalse(live.is_silently_stalled(duration=65.0, last_voice_monotonic=104.0, voiced_seconds=25.0))
        # Short recording never triggers stall detection
        self.assertFalse(live.is_silently_stalled(duration=10.0, last_voice_monotonic=120.0, voiced_seconds=5.0))


class LiveConnectTimeoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_hung_live_connect_times_out_cleanly(self):
        @asynccontextmanager
        async def stalled_connect(**kwargs):
            await asyncio.sleep(5.0)
            yield SimpleNamespace()

        live = LiveTranscribeSession("synthetic", connect_timeout=0.15)
        with patch(
            "gemini_voice_input.transcriber.genai.Client",
            return_value=SimpleNamespace(aio=SimpleNamespace(live=SimpleNamespace(connect=stalled_connect))),
        ):
            live.start(asyncio.get_running_loop())
            text = await asyncio.to_thread(live.finish_and_get_text, 1.0)
        self.assertEqual(text, "")
        self.assertIsNotNone(live.error)
        self.assertTrue(is_timeout_error(live.error))


class FocusAntiLossAndRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.rec_dir = self.root / ".recovery"
        self.history = self.root / "history.json"
        self.ui = self.root / "ui_settings.json"
        for target, name, value in (
            (recovery, "RECOVERY_DIR", self.rec_dir),
            (config, "HISTORY_PATH", self.history),
            (config, "UI_SETTINGS_PATH", self.ui),
            (config, "ENV_PATH", self.root / ".env"),
        ):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

        with patch("logging.FileHandler", return_value=logging.NullHandler()), patch("logging.basicConfig"):
            from gemini_voice_input.app import GeminiVoiceInputApp
            self.app_cls = GeminiVoiceInputApp

    def _make_stub_app(self, mode="batch", target_hwnd=1001, dismissed=False):
        return SimpleNamespace(
            cfg={
                "preferred_mode": mode,
                "live_model": "gemini-transcribe-live-1",
                "fallback_models": ["gemini-3.5-flash-lite"],
                "api_key": "synthetic",
                "restore_clipboard": True,
                "enable_sound": False,
                "local_fallback_enabled": False,
                "local_asr_model": "base",
            },
            transcriber=Mock(),
            overlay=Mock(),
            local_asr=None,
            lock=threading.Lock(),
            state="processing",
            _target_hwnd=target_hwnd,
            _overlay_dismissed_during_processing=dismissed,
            _closing_for_update=False,
            _set_state=Mock(),
            tray_icon=None,
        )

    def test_focus_changed_never_blinds_pastes_saves_history_copies_clipboard_and_notifies(self):
        app = self._make_stub_app(target_hwnd=1001)
        app.transcriber.transcribe_batch_fallback.return_value = (
            "这是一段两分钟长语音的完整转写内容。",
            "gemini-3.5-flash-lite",
        )
        with patch("gemini_voice_input.app.get_foreground_window", return_value=2002), \
                patch("gemini_voice_input.app.is_window_valid", return_value=True), \
                patch("gemini_voice_input.app.paste_text_at_cursor") as paste, \
                patch("gemini_voice_input.app.pyperclip.copy") as clip_copy, \
                patch("gemini_voice_input.app.record_model_call"), \
                patch("gemini_voice_input.app.play_beep"):
            self.app_cls._finalize_worker(
                app,
                b"\x01\x00" * 16000 * 2,
                None,
                92.0,
                target_hwnd=1001,
            )

        # History MUST be saved first
        saved = config.load_history()
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["text"], "这是一段两分钟长语音的完整转写内容。")
        # Blind paste MUST NOT happen when user switched window
        paste.assert_not_called()
        # Clipboard MUST hold the full text for Ctrl+V
        clip_copy.assert_called_once_with("这是一段两分钟长语音的完整转写内容。")
        # Non-focus-stealing anti-loss notice MUST be shown
        app.overlay.show_notice.assert_called_once()
        kwargs = app.overlay.show_notice.call_args.kwargs
        self.assertIn("防丢", kwargs["title"])
        self.assertIn("Ctrl+V", kwargs["subtitle"])
        self.assertEqual(kwargs["text"], "这是一段两分钟长语音的完整转写内容。")

    def test_dismissed_overlay_completes_in_background_with_antiloss_notice(self):
        app = self._make_stub_app(target_hwnd=1001, dismissed=True)
        app.transcriber.transcribe_batch_fallback.return_value = (
            "后台收起后完成的转写。",
            "gemini-3.5-flash-lite",
        )
        with patch("gemini_voice_input.app.get_foreground_window", return_value=1001), \
                patch("gemini_voice_input.app.is_window_valid", return_value=True), \
                patch("gemini_voice_input.app.paste_text_at_cursor") as paste, \
                patch("gemini_voice_input.app.pyperclip.copy") as clip_copy, \
                patch("gemini_voice_input.app.record_model_call"), \
                patch("gemini_voice_input.app.play_beep"):
            self.app_cls._finalize_worker(
                app,
                b"\x01\x00" * 16000 * 2,
                None,
                30.0,
                target_hwnd=1001,
            )

        self.assertEqual(config.load_history()[0]["text"], "后台收起后完成的转写。")
        paste.assert_not_called()
        clip_copy.assert_called_once_with("后台收起后完成的转写。")
        app.overlay.show_notice.assert_called_once()
        self.assertIn("后台转写完成", app.overlay.show_notice.call_args.kwargs["title"])

    def test_failed_paste_falls_back_to_clipboard_and_antiloss_notice(self):
        app = self._make_stub_app(target_hwnd=1001, dismissed=False)
        app.transcriber.transcribe_batch_fallback.return_value = ("上屏异常兜底测试。", "gemini-3.5-flash-lite")
        with patch("gemini_voice_input.app.get_foreground_window", return_value=1001), \
                patch("gemini_voice_input.app.is_window_valid", return_value=True), \
                patch("gemini_voice_input.app.paste_text_at_cursor", return_value=False) as paste, \
                patch("gemini_voice_input.app.pyperclip.copy") as clip_copy, \
                patch("gemini_voice_input.app.record_model_call"), \
                patch("gemini_voice_input.app.play_beep"):
            self.app_cls._finalize_worker(app, b"\x01\x00" * 16000, None, 5.0, target_hwnd=1001)

        paste.assert_called_once()
        clip_copy.assert_called_once_with("上屏异常兜底测试。")
        app.overlay.show_notice.assert_called_once()

    def test_all_models_fail_preserves_audio_and_retry_recovers_full_text(self):
        pcm = _make_pcm_with_pauses(2, ())
        app = self._make_stub_app(target_hwnd=1001)
        app.transcriber.transcribe_batch_fallback.side_effect = RuntimeError("timeout")

        with patch("gemini_voice_input.app.play_beep"):
            self.app_cls._finalize_worker(app, pcm, None, 62.0, target_hwnd=1001)

        # Audio MUST be preserved on disk and retry banner MUST appear
        info = recovery.get_failed_audio_info()
        self.assertIsNotNone(info)
        self.assertEqual(info["duration"], 62.0)
        self.assertNotIn("partial_text", info)  # safe metadata only
        app.overlay.show_retry_notice.assert_called_once()

        # Now simulate network recovery and retry!
        app.state = "ready"
        app.overlay.reset_mock()
        app.transcriber.transcribe_batch_fallback.side_effect = None
        app.transcriber.transcribe_batch_fallback.return_value = ("重试恢复出来的两分钟长段内容！", "gemini-3.5-flash-lite")

        with patch("gemini_voice_input.app.pyperclip.copy") as clip_copy, \
                patch("gemini_voice_input.app.record_model_call"), \
                patch("gemini_voice_input.app.play_beep"):
            loaded = recovery.load_failed_audio()
            self.assertIsNotNone(loaded)
            loaded_pcm, meta = loaded
            self.assertEqual(loaded_pcm, pcm)
            self.app_cls._finalize_worker(app, loaded_pcm, None, meta["duration"], target_hwnd=0, is_retry=True)

        self.assertEqual(config.load_history()[0]["text"], "重试恢复出来的两分钟长段内容！")
        clip_copy.assert_called_once_with("重试恢复出来的两分钟长段内容！")
        app.overlay.show_notice.assert_called_once()
        self.assertIn("重试转写成功", app.overlay.show_notice.call_args.kwargs["title"])
        # Recovery audio cache is cleaned up after successful retry
        self.assertIsNone(recovery.get_failed_audio_info())

    def test_copy_last_transcript_and_web_api_endpoints(self):
        config.append_history("最新一条历史转写结果", "gemini-transcribe-live-1", 1.2)
        app = self._make_stub_app()
        app.state = "ready"
        with patch("gemini_voice_input.app.pyperclip.copy") as clip_copy:
            ok = self.app_cls.copy_last_transcript(app)
        self.assertTrue(ok)
        clip_copy.assert_called_once_with("最新一条历史转写结果")
        app.overlay.show_notice.assert_called_once()

        # Test WebSettingsServer /api/copy_last and /api/retry_failed and /api/state
        retried = []
        server = WebSettingsServer(
            lambda ui: None,
            lambda *a: None,
            lambda: None,
            lambda: None,
            lambda spec: (True, spec),
            lambda: {},
            SimpleNamespace(get_status=lambda *a: {"supported": False}, is_supported=lambda: False),
            on_update_copy_last_hotkey=lambda spec: (True, spec),
            get_failed_audio=lambda: {"duration": 55.0, "timestamp": "2026-12-19 01:00:00", "reason": "超时"},
            on_retry_failed=lambda: (retried.append(True) or True, "已开始重新转写"),
        )
        server.start()
        self.addCleanup(server.stop)
        conn = HTTPConnection("127.0.0.1", server._port, timeout=3)
        self.addCleanup(conn.close)

        def call(method, path, body=None, extra=None):
            hdrs = {"X-Auth-Token": server.token, "Content-Type": "application/json"}
            hdrs.update(extra or {})
            conn.request(method, path, json.dumps(body) if body is not None else None, hdrs)
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read())

        st, data = call("GET", "/api/state")
        self.assertEqual(st, 200)
        self.assertEqual(data["failed_audio"]["duration"], 55.0)
        self.assertIn("copy_last_hotkey", data)

        with patch("gemini_voice_input.web_settings.pyperclip.copy") as web_copy:
            st, res = call("POST", "/api/copy_last", {})
        self.assertEqual((st, res["ok"], res["chars"]), (200, True, len("最新一条历史转写结果")))
        web_copy.assert_called_once_with("最新一条历史转写结果")

        # Cross-site retry must be rejected
        st, _ = call("POST", "/api/retry_failed", {}, extra={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(st, 403)
        st, res = call("POST", "/api/retry_failed", {})
        self.assertEqual((st, res["ok"]), (202, True))
        self.assertEqual(len(retried), 1)

    def test_recovery_dir_protected_by_portable_validator(self):
        with self.assertRaises(UpdateError):
            safe_path(".recovery/last_failed.wav")

    def test_copy_last_hotkey_conflict_rejected(self):
        listener = GlobalHotkeyListener(lambda: None, hotkey_spec="Alt+E", copy_last_hotkey_spec="Alt+Shift+E")
        ok, msg = listener.update_copy_last_hotkey("Alt+E")
        self.assertFalse(ok)
        self.assertIn("冲突", msg)

    def test_overlay_renders_long_processing_notice_and_retry_cards(self):
        import tkinter as tk
        from gemini_voice_input.overlay import FloatingVoiceOverlay

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        dismissed = []
        ov = FloatingVoiceOverlay(
            root,
            dict(config.DEFAULT_UI_SETTINGS),
            lambda: None,
            lambda: None,
            on_dismiss_processing=lambda: dismissed.append(True),
        )
        for theme in ("A", "B", "C", "D"):
            ov.settings["theme"] = theme
            ov._bg_cache.clear()
            ov._rebuild_fonts_and_geometry()

            ov._mode = "processing"
            ov._expanded = False
            ov._processing_start_time = time.monotonic() - 7.0
            ov._processing_status = "正在分段整理长语音 (2/3)…"
            frame_p = ov._render_frame()
            self.assertGreaterEqual(frame_p.size[0], 440)
            self.assertIn("cancel", ov._btn_rects)

            ov._mode = "notice"
            ov._notice_title = "已转写完成（共 120 字）· 防丢已生效"
            ov._notice_subtitle = "已存剪贴板与历史，切回直接 Ctrl+V，不丢字"
            ov._notice_text = "这是一段用于测试防丢提醒卡片排版的模拟中文转写文本。"
            ov._notice_duration = 8.0
            ov._notice_remaining = 6.0
            frame_n = ov._render_frame()
            self.assertGreaterEqual(frame_n.size[0], 468)
            self.assertTrue({"notice_close", "notice_copy", "notice_history"} <= set(ov._btn_rects))

            ov._mode = "retry"
            ov._notice_title = "转写中断 · 录音已安全保留"
            ov._notice_subtitle = "刚录制的 80 秒语音未丢失，点击立即重试。"
            ov._notice_text = ""
            frame_r = ov._render_frame()
            self.assertGreaterEqual(frame_r.size[0], 468)
            self.assertTrue({"notice_close", "notice_retry", "notice_history"} <= set(ov._btn_rects))


if __name__ == "__main__":
    unittest.main()
