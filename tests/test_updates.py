import hashlib
import json
from pathlib import Path
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from gemini_voice_input.handoff import GATE
from gemini_voice_input.portable import APP_DIR, MANIFEST, _extract, prepare_portable, program_file
from gemini_voice_input.source_update import prepare_source, run
from gemini_voice_input.updater import UpdateError


DATA = {
    ".env": b"GEMINI_API_KEY=synthetic",
    "ui_settings.json": b"{}",
    "history.json": b"[]",
    "quota_state.json": b"{}",
    "local_models/whisper-base/model.bin": b"synthetic-model",
    ".web_settings_profile/Preferences": b"{}",
    "user-note.txt": b"untouched",
}
PROGRAM = {
    "GeminiVoiceInput.exe": b"MZ synthetic",
    "LICENSE": b"Synthetic license",
    "THIRD_PARTY_NOTICES.md": b"Notices",
    "_internal/settings_ui.html": b"old",
    "_internal/voice_input.ico": b"fake ico",
    "_internal/portable_replace.ps1": b"fake script",
}


def install(root, program, version):
    for name, raw in program.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    (root / MANIFEST).write_text(json.dumps({"version": version, "files": {
        path: hashlib.sha256(raw).hexdigest() for path, raw in program.items()}}), encoding="utf-8")


def make_zip(zip_path, root, extra=None, include_root_notices=True):
    with zipfile.ZipFile(zip_path, "w") as zipped:
        if include_root_notices:
            for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
                zipped.write(root / name, name)
        for file in root.rglob("*"):
            if file.is_file():
                zipped.write(file, APP_DIR + "/" + file.relative_to(root).as_posix())
        if extra:
            zipped.writestr(extra, b"invalid")


class PortableTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.live = self.root / "live"
        self.next = self.root / "next"
        from gemini_voice_input.version import VERSION
        install(self.live, PROGRAM | {"_internal/obsolete.dll": b"obsolete"}, VERSION)
        for key, value in DATA.items():
            path = self.live / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value)
        (self.live / "_internal/private-note.txt").write_bytes(b"keep")
        self.stage = self.live / ".gvi-update-abcd"
        self.stage.mkdir()
        self.zip = self.stage / "test.zip"
        install(self.next, PROGRAM | {"_internal/settings_ui.html": b"v2", "_internal/module.dll": b"new"}, "2.0.0")

    def assert_unchanged(self):
        self.assertEqual({name: (self.live / name).read_bytes() for name in DATA}, DATA)
        self.assertEqual((self.live / "_internal/private-note.txt").read_bytes(), b"keep")

    def test_update_plan_keeps_unknown_and_data(self):
        make_zip(self.zip, self.next)
        script = prepare_portable(self.zip, self.stage, self.live, "2.0.0")
        self.assertTrue(script.is_file())
        plan = json.loads((self.stage / "portable-plan.json").read_text("utf-8"))["changes"]
        self.assertEqual({item["path"] for item in plan}, {"distribution.json", "_internal/obsolete.dll",
                         "_internal/module.dll", "_internal/settings_ui.html"})
        self.assert_unchanged()

    def test_legacy_notice_zip_still_extracts(self):
        legacy_root = self.root / "legacy"
        legacy_program = {name: raw for name, raw in PROGRAM.items()
                          if name != "THIRD_PARTY_NOTICES.md"}
        legacy_program["THIRD_PARTY_NOTICES.txt"] = b"Legacy notices"
        install(legacy_root, legacy_program, "2.0.0")
        legacy_zip = self.stage / "legacy.zip"
        make_zip(legacy_zip, legacy_root, include_root_notices=False)
        manifest = _extract(legacy_zip, self.stage / "legacy-payload", "2.0.0")
        self.assertIn("THIRD_PARTY_NOTICES.txt", manifest["files"])
        legacy_live = self.root / "legacy-live"
        from gemini_voice_input.version import VERSION
        install(legacy_live, legacy_program, VERSION)
        upgrade_stage = self.stage / "legacy-upgrade"
        upgrade_stage.mkdir()
        script = prepare_portable(legacy_zip, upgrade_stage, legacy_live, "2.0.0")
        self.assertTrue(script.is_file())

    def test_reject_unrelated_zip_root_file(self):
        make_zip(self.zip, self.next, extra="unrelated.txt")
        with self.assertRaisesRegex(UpdateError, "invalid_archive_path"):
            _extract(self.zip, self.stage / "invalid-root", "2.0.0")

    def test_reject_duplicate_zip_root_notice(self):
        with self.assertWarnsRegex(UserWarning, "Duplicate name"):
            make_zip(self.zip, self.next, extra="LICENSE")
        with self.assertRaisesRegex(UpdateError, "invalid_archive_path"):
            _extract(self.zip, self.stage / "duplicate-root", "2.0.0")

    def test_reject_unknown_program_file_collision(self):
        (self.live / "_internal/module.dll").write_bytes(b"user-owned")
        make_zip(self.zip, self.next)
        with self.assertRaisesRegex(UpdateError, "modified_program_files"):
            prepare_portable(self.zip, self.stage, self.live, "2.0.0")
        self.assert_unchanged()

    def test_reject_windows_paths_and_user_files(self):
        names = ("/absolute", "../outside", "_internal/../a", "_internal/a:ads", "_internal/LPT1.ini",
                 "_internal/name. ", "_internal/COM2", "_internal/token.json", "_internal/A\\x",
                 ".env", "local_models/model.bin", "_internal/ui_settings.json")
        for name in names:
            with self.subTest(name=name), self.assertRaises(UpdateError):
                program_file(name)

    def test_reject_zip_links(self):
        info = zipfile.ZipInfo(APP_DIR + "/_internal/foo.dll")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        make_zip(self.zip, self.next, info)
        with self.assertRaises(UpdateError):
            _extract(self.zip, self.stage / "payload", "2.0.0")

    def test_reject_unlisted_zip_file(self):
        make_zip(self.zip, self.next, APP_DIR + "/_internal/new.dat")
        with self.assertRaises(UpdateError):
            _extract(self.zip, self.stage / "payload", "2.0.0")

    def test_reject_archive_digest_mismatch(self):
        (self.next / "_internal/settings_ui.html").write_bytes(b"tampered")
        make_zip(self.zip, self.next)
        with self.assertRaisesRegex(UpdateError, "invalid_digest"):
            _extract(self.zip, self.stage / "payload", "2.0.0")


@unittest.skipUnless(os.name == "nt" and shutil.which("git"), "Windows and Git")
class GitUpdateTests(unittest.TestCase):
    def git(self, root, *args):
        return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                                        *args], cwd=root, stderr=subprocess.DEVNULL).strip()

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.remote = Path(td.name) / "remote"
        self.remote.mkdir()
        self.live = self.remote.parent / "live"
        self.git(self.remote, "init", "-b", "main")
        self.git(self.remote, "config", "core.autocrlf", "false")
        repo = Path(__file__).resolve().parents[1]
        shutil.copyfile(repo / ".gitignore", self.remote / ".gitignore")
        (self.remote / "version.py").write_text('VERSION = "1.0.0"\n', "ascii")
        (self.remote / "app.py").write_text("# old app", "ascii")
        self.git(self.remote, "add", ".")
        self.git(self.remote, "commit", "-m", "initial")
        self.git(self.remote.parent, "clone", "-c", "core.autocrlf=false", str(self.remote), str(self.live))
        self.git(self.live, "config", "core.autocrlf", "false")
        self.old = self.git(self.live, "rev-parse", "HEAD")
        for key, value in DATA.items():
            path = self.live / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value)
        # Fixture's unrelated file is ignored like a private local override.
        (self.live / ".git/info/exclude").write_text("user-note.txt\n*.local\n", "ascii")
        python = self.live / ".venv/Scripts/python.exe"
        python.parent.mkdir(parents=True)
        python.write_bytes(b"mock venv")
        self.stage = self.live / ".gvi-update-fixture"
        self.stage.mkdir()
        self.advance()

    def advance(self, *, collision=False):
        (self.remote / "version.py").write_text('VERSION = "2.0.0"\n', "ascii")
        if collision:
            (self.remote / "unlisted.local").write_bytes(b"would clobber")
        self.git(self.remote, "add", ".")
        self.git(self.remote, "commit", "-m", "offer v2")

    def prep(self):
        actual = subprocess.run

        def run_command(cmd, *args, **kwargs):
            if cmd[0].endswith("python.exe") and cmd[1:] == ["-m", "pip", "--version"]:
                return SimpleNamespace(returncode=0)
            return actual(cmd, *args, **kwargs)

        with patch("gemini_voice_input.source_update.subprocess.run", side_effect=run_command):
            prepare_source(self.live, self.stage, "2.0.0")
        (self.live / GATE).write_text(self.stage.name, "ascii")
        (self.stage / "handoff.json").write_text(json.dumps({"pid": 1, "created": 2, "command": []}), "utf-8")

    def test_source_fast_forward_and_data_preservation(self):
        self.prep()
        with patch("gemini_voice_input.source_update._wait_old"), patch("gemini_voice_input.source_update._restart") as restart:
            run(self.stage)
        self.assertEqual(self.git(self.live, "rev-parse", "HEAD"), self.git(self.remote, "rev-parse", "HEAD"))
        self.assertEqual(restart.call_count, 1)
        self.assertEqual((self.live / ".gvi-update-result").read_text("ascii"), "updated")
        self.assertEqual({name: (self.live / name).read_bytes() for name in DATA}, DATA)

    def test_source_restores_on_failed_restart(self):
        self.prep()
        with patch("gemini_voice_input.source_update._wait_old"), patch("gemini_voice_input.source_update._restart",
                 side_effect=[UpdateError("restart_failed"), None]) as restart:
            run(self.stage)
        self.assertEqual(self.git(self.live, "rev-parse", "HEAD"), self.old)
        self.assertEqual(restart.call_count, 2)
        self.assertEqual((self.live / ".gvi-update-result").read_text("ascii"), "restored")
        self.assertEqual({name: (self.live / name).read_bytes() for name in DATA}, DATA)

    def test_source_rejects_ignored_collision(self):
        self.advance(collision=True)
        (self.live / "unlisted.local").write_bytes(b"keep")
        with self.assertRaisesRegex(UpdateError, "ignored_collision"):
            self.prep()
        self.assertEqual((self.live / "unlisted.local").read_bytes(), b"keep")

    def test_source_rejects_dirty_tree(self):
        (self.live / "app.py").write_text("# edited", "ascii")
        with self.assertRaisesRegex(UpdateError, "dirty_tree"):
            self.prep()

    def test_source_rejects_missing_upstream(self):
        self.git(self.live, "branch", "--unset-upstream")
        with self.assertRaisesRegex(UpdateError, "no_upstream"):
            self.prep()

    def test_ignore_privacy(self):
        self.assertEqual(self.git(self.live, "status", "--porcelain"), b"")
        for path in (*DATA.keys(), ".env.work", ".env.bak", "secrets.json", "model.onnx",
                     "capture.png", "evidence/report.md", ".web_settings_profile/Cookies",
                     "voice_input.log", "dist/test.txt", ".venv/Scripts/python.exe"):
            self.assertEqual(self.git(self.live, "check-ignore", path).decode(), path)
        self.assertNotIn(b".env", self.git(self.live, "ls-files").splitlines())
