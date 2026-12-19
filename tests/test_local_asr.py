from pathlib import Path
import sys
import unittest
from unittest.mock import patch

_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from gemini_voice_input.local_asr import LocalASRManager


class LocalASRCapabilityTests(unittest.TestCase):
    def setUp(self):
        self.manager = LocalASRManager()

    def test_frozen_build_reports_offline_engine_unsupported(self):
        with patch("gemini_voice_input.local_asr.FROZEN", True), patch.object(self.manager, "_is_pkg_installed", return_value=False):
            status = self.manager.get_status()

        self.assertFalse(status["supported"])
        self.assertIn("绿色版", status["message"])
        self.assertIn("源码版", status["message"])
        self.assertFalse(status["model_ready"])
        self.assertEqual(status["ready_models"], [])

    def test_frozen_build_rejects_download_and_recognition_before_import(self):
        with patch("gemini_voice_input.local_asr.FROZEN", True), patch.object(self.manager, "_is_pkg_installed", side_effect=AssertionError):
            ok, message = self.manager.start_download_async()
            self.assertFalse(ok)
            self.assertIn("云端实时识别", message)
            with self.assertRaisesRegex(RuntimeError, "源码版"):
                self.manager.transcribe_pcm(b"")

    def test_source_mode_retains_optional_offline_support(self):
        with patch("gemini_voice_input.local_asr.FROZEN", False), patch.object(self.manager, "_is_pkg_installed", return_value=True):
            status = self.manager.get_status()

        self.assertTrue(status["supported"])
        self.assertTrue(status["pkg_installed"])


class BuildAuditConfigurationTests(unittest.TestCase):
    def test_build_requirements_only_install_core_and_pyinstaller(self):
        root = Path(__file__).resolve().parents[1]
        requirements = (root / "packaging" / "requirements-build.txt").read_text("utf-8").splitlines()
        self.assertEqual(requirements, ["-r ../requirements.txt", "pyinstaller>=6.12,<7"])

    def test_spec_excludes_optional_offline_components_and_native_collection(self):
        root = Path(__file__).resolve().parents[1]
        spec = (root / "packaging" / "gemini-voice-input.spec").read_text("utf-8")
        for component in (
            "faster_whisper", "ctranslate2", "av", "onnxruntime",
            "huggingface_hub", "tokenizers", "av.libs", "hf_xet",
        ):
            with self.subTest(component=component):
                self.assertIn(f'"{component}"', spec)
        self.assertNotIn("collect_dynamic_libs", spec)
        self.assertNotIn('"faster_whisper", "av", "onnxruntime"', spec)


if __name__ == "__main__":
    unittest.main()
