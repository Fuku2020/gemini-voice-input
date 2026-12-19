import asyncio
from contextlib import asynccontextmanager
import logging
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from google.genai import types

_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from gemini_voice_input.transcriber import LiveTranscribeSession, _LiveText, _suffix_overlap


def transcription(text=None, finished=None, span=None):
    words = None
    if span:
        words = [types.WordInfo(start_offset=f"{span[0]}s", end_offset=f"{span[1]}s")]
    return types.Transcription(text=text, finished=finished, words=words)


def content(text=None, *, finished=None, span=None, interim=None, close=None, model=None):
    return types.LiveServerContent(
        input_transcription=transcription(text, finished, span) if text is not None or finished else None,
        interim_input_transcription=transcription(interim) if interim is not None else None,
        turn_complete=close,
        model_turn=types.Content(parts=[types.Part(text=model)]) if model is not None else None,
    )


def merged(state):
    return "".join(state.snapshot())


class MergeTests(unittest.TestCase):
    def test_cumulative_prefix_under_single_turn_and_across_turns(self):
        segments = ("今天核对了模型状态。", "接着验证分页查询。", "随后执行本地打包。", "最后记录验收结果。")
        result = "".join(segments)
        for close, finished in ((None, None), (True, None), (True, True)):
            with self.subTest(close=close, finished=finished):
                transcript = _LiveText()
                for i in range(1, len(segments) + 1):
                    hypothesis = "".join(segments[:i])
                    transcript.update(content(hypothesis, close=close, finished=finished))
                    self.assertEqual(merged(transcript), hypothesis)
                self.assertEqual(merged(transcript), result)

    def test_local_revision_and_stale_partial(self):
        out = _LiveText()
        out.update(content("先把合成测试保存为草稿"))
        out.update(content("先把合成测试保存为"))
        self.assertEqual(merged(out), "先把合成测试保存为草稿")
        out.update(content("先把合成测试保存为报告。"))
        self.assertEqual(merged(out), "先把合成测试保存为报告。")
        out.update(content("再验证本地打包。"))
        out.update(content("先把合成测试保存为报告。再验证本地发布包。"))
        self.assertEqual(merged(out), "先把合成测试保存为报告。再验证本地发布包。")

    def test_timed_replacement_can_change_opening_and_shorten(self):
        out = _LiveText()
        out.update(content("需要清理合成样例数据", span=(0, 2), finished=True))
        out.update(content("保留样例数据", span=(0, 2), finished=True))
        out.update(content("保留样例数据", span=(2.1, 3), finished=True))
        self.assertEqual(merged(out), "保留样例数据保留样例数据")

    def test_max_suffix_overlap_and_token_boundaries(self):
        out = _LiveText()
        out.update(content("The test starts with quick brown fox"))
        out.update(content("quick brown fox jumps over a log"))
        self.assertEqual(merged(out), "The test starts with quick brown fox jumps over a log")
        self.assertEqual(_suffix_overlap("repeat repeat repeat", "repeat repeat again"), len("repeat repeat"))
        self.assertEqual(_suffix_overlap("a greenish brown", "ish brown toy"), 0)
        self.assertEqual(_suffix_overlap("say no", "no thanks"), 0)
        self.assertEqual(_suffix_overlap("第一段收尾需要核对", "需要核对后继续"), len("需要核对"))

    def test_repetition_and_paragraph_boundaries(self):
        out = _LiveText()
        out.update(content("等一下"))
        out.update(content("等一下"))
        out.update(content("确认是否继续。", finished=True))
        out.update(content("\n\n确认是否继续。", finished=True))
        self.assertEqual(merged(out), "等一下等一下确认是否继续。\n\n确认是否继续。")
        english = _LiveText()
        english.update(content("please close the door", close=True, finished=True))
        english.update(content("please close the door", close=True, finished=True))
        self.assertEqual(merged(english), "please close the door please close the door")
        out = _LiveText()
        out.update(content("Repeat these exact words", span=(1, 3)))
        out.update(content("these exact words now", span=(3.2, 4)))
        self.assertEqual(merged(out), "Repeat these exact words these exact words now")

    def test_interim_snapshot_and_model_fallback_do_not_double_count(self):
        out = _LiveText()
        out.update(content(model="Synthetic "))
        out.update(content(model="fallback."))
        self.assertEqual(merged(out), "Synthetic fallback.")
        out.update(content(interim="今天检查了一个草稿"))
        self.assertEqual(merged(out), "今天检查了一个草稿")
        out.update(content("今天检查了一个报告", interim="今天检查了一个草稿", model="irrelevant"))
        out.update(content(interim="今天检查了一个报告和一份清单"))
        self.assertEqual(merged(out), "今天检查了一个报告和一份清单")
        out.update(content("今天检查了一个报告和一份清单", finished=True))
        self.assertEqual(merged(out), "今天检查了一个报告和一份清单")


class ReceiverAndPasteTests(unittest.IsolatedAsyncioTestCase):
    async def test_multi_turn_receiver_callback_then_real_finalize_once(self):
        lock_step = asyncio.Event()
        turns = [
            [content(interim="首先验证记录"), content("首先验证记录。", close=True)],
            [content("首先验证记录。随后检查回调。", close=True)],
            [content("首先验证记录。随后检查回调。最后确认单次粘贴。", finished=True, close=True)],
        ]
        expected = turns[-1][0].input_transcription.text

        class Server:
            reads = 0

            async def receive(self):
                index = self.reads
                self.reads += 1
                if index == 2:
                    await lock_step.wait()
                if index >= len(turns):
                    await asyncio.Future()
                for message in turns[index]:
                    yield SimpleNamespace(server_content=message)

            async def send_realtime_input(self, **kwargs):
                if kwargs.get("audio_stream_end"):
                    lock_step.set()

        server = Server()

        @asynccontextmanager
        async def connect(**kwargs):
            yield server

        callbacks = []
        live = LiveTranscribeSession("synthetic", on_text_update=lambda a, b: callbacks.append(a + b))
        with patch("gemini_voice_input.transcriber.genai.Client", return_value=SimpleNamespace(
                aio=SimpleNamespace(live=SimpleNamespace(connect=connect)))):
            live.start(asyncio.get_running_loop())
            live.push_pcm(b"\0\0")
            final = await asyncio.to_thread(live.finish_and_get_text)
        self.assertIsNone(live.error)
        self.assertEqual(final, expected)
        self.assertEqual(callbacks[-1], expected)
        self.assertEqual(callbacks.count(expected), 1)
        self.assertGreaterEqual(server.reads, 3)

        # Import the real desktop finalize path without opening the production log.
        with patch("logging.FileHandler", return_value=logging.NullHandler()), patch("logging.basicConfig"):
            from gemini_voice_input.app import GeminiVoiceInputApp
        app = SimpleNamespace(cfg={"preferred_mode": "live", "live_model": "mock",
                                   "restore_clipboard": True, "enable_sound": False},
                              transcriber=Mock(), overlay=Mock(), _set_state=Mock())
        with patch("gemini_voice_input.app.append_history") as history, patch("gemini_voice_input.app.paste_text_at_cursor") as paste, \
                patch("gemini_voice_input.app.record_model_call"), patch("gemini_voice_input.app.play_beep"):
            await asyncio.to_thread(GeminiVoiceInputApp._finalize_worker, app, b"\0\0", live, 55.0)
        paste.assert_called_once_with(expected, restore_clipboard=True)
        self.assertEqual(history.call_count, 1)
        self.assertEqual(history.call_args.args[0], expected)
