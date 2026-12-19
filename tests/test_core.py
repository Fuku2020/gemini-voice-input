import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4
from http.client import HTTPConnection

_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from gemini_voice_input.handoff import GATE, STAGE_ENV, pending_start
from gemini_voice_input.instance import Instance
from gemini_voice_input.launchers import launch_command
from gemini_voice_input.paths import DATA_DIR, ICON_PATH, RESOURCE_DIR, resolve_dirs
from gemini_voice_input.updater import (
    Release, SemVer, UpdateError, UpdateManager, _safe_notes, _url, load_release,
)
from gemini_voice_input.version import DEFAULT_GITHUB_REPO, VERSION, update_settings
from gemini_voice_input.web_settings import WebSettingsServer


class VerTests(unittest.TestCase):
    def test_update_settings_default_and_overrides(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(update_settings(), (DEFAULT_GITHUB_REPO, ""))
        with patch.dict(os.environ, {"UPDATE_REPO": "   ", "UPDATE_FEED_URL": " https://mirror.example/version.json "}, clear=True):
            self.assertEqual(update_settings(), (DEFAULT_GITHUB_REPO, "https://mirror.example/version.json"))
        with patch.dict(os.environ, {"UPDATE_REPO": "example/custom"}, clear=True):
            self.assertEqual(update_settings(), ("example/custom", ""))

    def test_semver_order(self):
        versions = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta",
                    "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0", "1.1.0", "11.0.0"]
        parsed = [SemVer.parse(v) for v in versions]
        self.assertEqual(sorted(reversed(parsed)), parsed)

    def test_semver_v_and_build(self):
        self.assertEqual(SemVer.parse("v1.0.0+123"), SemVer.parse("1.0.0+456"))

    def test_semver_invalid(self):
        for value in ("1.0", "01.0.0", "1.0.0-01", "1.0.0-", "1.0.0+",
                      " 1.0.0", "1.0.0-非", "v1.0.0-.."):
            with self.subTest(value=value), self.assertRaises(ValueError):
                SemVer.parse(value)

    def test_feed_and_prerelease_policy(self):
        meta = {"version": "v1.1.0-rc.1", "release_notes": "<i>纯文本</i>",
                "asset_url": "https://update.example/test.zip", "sha256": "A" * 64}
        with patch("gemini_voice_input.updater._json", return_value=meta):
            self.assertIsNone(load_release("", "https://update.example/version.json"))
            update = load_release("", "https://update.example/version.json", "1.1.0-alpha")
            self.assertTrue(update.public()["asset_verified"])
            self.assertEqual(update.notes, "<i>纯文本</i>")
            self.assertNotIn("url", update.public())
            meta.update(version="1.1.0", asset_url="", notes="更新说明")
            del meta["release_notes"]
            meta["download_url"] = "https://update.example/test.zip"
            self.assertEqual(load_release("", "https://update.example/version.json", "1.0.0").notes, "更新说明")

    def test_custom_origin_and_digest(self):
        with patch("gemini_voice_input.updater._json", return_value={"version": "2.0.0", "asset_url": "https://else.example/file.zip"}):
            with self.assertRaisesRegex(UpdateError, "untrusted_origin"):
                load_release("", "https://update.example/version.json")
        with patch("gemini_voice_input.updater._json", return_value={"version": "2.0.0", "sha256": "123"}):
            with self.assertRaisesRegex(UpdateError, "invalid_digest"):
                load_release("", "https://update.example/version.json")

    def test_github_release_asset(self):
        base = "https://github.com/sample/project/releases/download/v2.0.0/"
        asset = base + "GeminiVoiceInput-win64-v2.0.0.zip"
        with patch("gemini_voice_input.updater._json", return_value={"tag_name": "v2.0.0", "body": "Example", "assets": [
            {"name": "version.json", "browser_download_url": base + "version.json"},
            {"name": asset.rsplit("/", 1)[1], "browser_download_url": asset, "digest": "sha256:" + "0" * 64},
        ]}) as get, patch("gemini_voice_input.updater._transfer", return_value=json.dumps({
            "version": "2.0.0", "download_url": asset, "notes": "同版本", "sha256": "0" * 64,
        }).encode("utf-8")):
            release = load_release("sample/project", "")
            self.assertTrue(get.call_args[0][0].endswith("/releases/latest"))
            self.assertEqual(release.notes, "同版本")
            self.assertEqual(release.url, asset)

    def test_default_repository_release_lookup_and_update_decision(self):
        latest = {"tag_name": "v1.1.0", "body": "Release notes", "assets": []}
        with patch.dict(os.environ, {}, clear=True), patch("gemini_voice_input.updater._json", return_value=latest) as get:
            repo, feed = update_settings()
            release = load_release(repo, feed, "1.0.0")
            self.assertEqual(repo, "Fuku2020/gemini-voice-input")
            self.assertEqual(get.call_args.args[0], "https://api.github.com/repos/Fuku2020/gemini-voice-input/releases/latest")
            self.assertEqual(release.version, "1.1.0")
            self.assertIsNone(load_release(repo, feed, "1.1.0"))

    def test_url_and_note_redaction(self):
        for value in ("http://example.com", "https://u:p@example.com/a", "https://example.com/a?q=sensitive",
                      "https://example.com:8000/a", "https://example.com/a#frag"):
            with self.subTest(value=value), self.assertRaises(UpdateError):
                _url(value)
        notes = _safe_notes("Example https://user:synthetic@example.com/path\n"
                            "API_KEY=synthetic_secret\nX:\\Users\\Sample\\file\nHello")
        self.assertNotIn("synthetic", notes)
        self.assertNotIn("Sample", notes)
        self.assertIn("Hello", notes)


class RuntimeTests(unittest.TestCase):
    def test_paths_independent_of_cwd(self):
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as td:
            try:
                os.chdir(td)
                self.assertEqual(DATA_DIR, RESOURCE_DIR)
                self.assertNotEqual(DATA_DIR, Path(td))
                self.assertTrue(ICON_PATH.is_file())
            finally:
                os.chdir(cwd)

    def test_frozen_paths(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            exe = root / "exe" / "App.exe"
            bundle = root / "bundle"
            self.assertEqual(resolve_dirs(__file__, SimpleNamespace(frozen=True, executable=exe,
                                                                     _MEIPASS=bundle)), (bundle, exe.parent))
            self.assertEqual(resolve_dirs(__file__, SimpleNamespace(frozen=True, executable=exe)),
                             (exe.parent, exe.parent))
            with patch("gemini_voice_input.launchers.FROZEN", True), patch("gemini_voice_input.launchers.sys.executable", exe):
                self.assertEqual(launch_command(root), [str(exe)])

    def test_restart_gate(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.assertEqual(pending_start(root), (True, None))
            (root / GATE).write_text(".gvi-update-abc_12", "ascii")
            self.assertFalse(pending_start(root)[0])
            with patch.dict(os.environ, {STAGE_ENV: ".gvi-update-abc_12"}):
                self.assertEqual(pending_start(root), (True, root / ".gvi-update-abc_12"))

    @unittest.skipUnless(os.name == "nt", "Windows mutex")
    def test_mutex_two_processes(self):
        name = "Local\\GeminiVoiceInput-Test-" + uuid4().hex
        code = f"import sys; from gemini_voice_input.instance import Instance; h=Instance({name!r}); sys.exit(int(not h.first))"
        with tempfile.TemporaryDirectory() as cwd:
            env = dict(os.environ, PYTHONPATH=str(DATA_DIR / "src"))
            mutex = Instance(name)
            try:
                self.assertTrue(mutex.first)
                self.assertEqual(subprocess.run([sys.executable, "-c", code], cwd=cwd, env=env).returncode, 1)
            finally:
                mutex.close()
            self.assertEqual(subprocess.run([sys.executable, "-c", code], cwd=cwd, env=env).returncode, 0)


def make_server(manager=None):
    dummy = SimpleNamespace(get_status=lambda *a: {}, start_download_async=lambda *a: (False, "test"))
    return WebSettingsServer(lambda ui: None, lambda ui, exp: None, lambda: None, lambda: None,
                             lambda spec: (True, spec), lambda: {}, dummy, updates=manager)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.manager = UpdateManager(lambda command, stage: False)
        self.server = make_server(self.manager)
        self.server.start()
        self.addCleanup(self.server.stop)
        self.addCleanup(patch.stopall)
        patch("gemini_voice_input.updater.update_settings", return_value=("", "")).start()

    def request(self, path, method="GET", *, authorized=True, extra=None):
        headers = {"Content-Type": "application/json"}
        if authorized:
            headers["X-Auth-Token"] = self.server.token
        headers.update(extra or {})
        with_connection = HTTPConnection("127.0.0.1", self.server._port, timeout=3)
        try:
            with_connection.request(method, path, b"{}" if method == "POST" else None, headers)
            response = with_connection.getresponse()
            return response.status, response.read()
        finally:
            with_connection.close()

    def test_authenticated_version_and_html(self):
        self.assertEqual(self.request("/", authorized=False)[0], 403)
        self.assertEqual(self.request("/")[0], 200)
        self.assertTrue(self.server.verify_startup())
        self.assertEqual(self.request("/api/version", authorized=False)[0], 403)
        status, value = self.request("/api/version")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(value)["version"], VERSION)
        self.assertNotIn(self.server.token.encode(), value)

    def test_wechat_image_route_is_exact_and_read_only(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            image = root / "assets" / "wechat_yuanshan.jpg"
            image.parent.mkdir()
            image.write_bytes(b"synthetic-jpeg")
            with patch("gemini_voice_input.web_settings.RESOURCE_DIR", root):
                conn = HTTPConnection("127.0.0.1", self.server._port, timeout=3)
                try:
                    conn.request("GET", "/assets/wechat_yuanshan.jpg", headers={"X-Auth-Token": self.server.token})
                    response = conn.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.getheader("Content-Type"), "image/jpeg")
                    self.assertEqual(response.read(), b"synthetic-jpeg")
                finally:
                    conn.close()
                self.assertEqual(self.request("/assets/missing.jpg")[0], 404)
                self.assertEqual(self.request("/assets/../LICENSE")[0], 404)
                self.assertEqual(self.request("/assets/wechat_yuanshan.jpg?name=other")[0], 404)

    def test_cross_site_headers_and_host(self):
        self.assertEqual(self.request("/api/version", extra={"Host": "fake.invalid"})[0], 403)
        for extra in ({"Origin": "https://fake.invalid"}, {"Sec-Fetch-Site": "cross-site"},
                      {"Content-Type": "text/plain"}):
            self.assertEqual(self.request("/api/update/apply", "POST", extra=extra)[0], 403)

    def test_update_check_apply_and_status(self):
        self.assertEqual(self.request("/api/update/check", "POST", authorized=False)[0], 403)
        self.assertEqual(self.request("/api/update/check", "POST")[0], 202)
        self.assertEqual(json.loads(self.request("/api/version")[1])["check"]["state"], "unconfigured")
        self.assertEqual(self.request("/api/update/apply", "POST")[0], 409)
        self.assertEqual(self.request("/api/update/status", authorized=False)[0], 403)
        self.assertEqual(self.request("/api/update/status")[0], 200)

    def test_automatic_once_and_nonblocking(self):
        with patch("gemini_voice_input.updater.update_settings", return_value=("", "https://updates.example/version.json")):
            reached = threading.Event()
            resume = threading.Event()

            def slow(*args):
                reached.set()
                self.assertTrue(resume.wait(3))
                return Release("2.0.0", "测试", "", "", frozenset())

            with patch("gemini_voice_input.updater.load_release", side_effect=slow) as load:
                self.manager.start_once()
                self.assertTrue(reached.wait(2))
                self.manager.start_once()
                self.assertEqual(self.request("/api/update/check", "POST")[0], 409)
                resume.set()
                for _ in range(60):
                    if not self.manager.busy:
                        break
                    time.sleep(.02)
                self.assertEqual(load.call_count, 1)
                self.assertEqual(self.manager.version()["available"]["version"], "2.0.0")

    def test_silent_degradation(self):
        for state in ("rate_limited", "network_unavailable", "invalid_feed"):
            self.manager.checked_at = 0
            with patch("gemini_voice_input.updater.load_release", side_effect=UpdateError(state)):
                self.manager._check_worker()
            self.assertEqual(self.manager.version()["check"]["state"], state)
