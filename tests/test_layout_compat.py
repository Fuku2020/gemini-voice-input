import ast
import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
_SRC = str(ROOT / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from gemini_voice_input import paths
from gemini_voice_input.launchers import launch_command
from gemini_voice_input.source_update import _version_at
from gemini_voice_input.updater import SemVer
from gemini_voice_input.version import VERSION


class LayoutAndCompatibilityTests(unittest.TestCase):
    def test_root_directory_is_clean_and_at_most_13_entries(self):
        tracked_roots = set()
        for entry in ROOT.iterdir():
            if entry.name == ".git":
                continue
            # Ignore local untracked runtime artifacts if any exist on a developer machine
            if entry.name in {".venv", "venv", "build", "dist", "__pycache__", ".pytest_cache",
                              ".env", "ui_settings.json", "history.json", "quota_state.json",
                              "voice_input.log", ".recovery", "local_models", ".web_settings_profile",
                              "evidence"}:
                continue
            tracked_roots.add(entry.name)

        self.assertLessEqual(len(tracked_roots), 13, f"Too many root entries: {sorted(tracked_roots)}")
        expected = {
            ".github", "assets", "docs", "packaging", "scripts", "src", "tests",
            ".env.example", ".gitignore", "app.py", "LICENSE", "README.md", "requirements.txt",
        }
        self.assertEqual(tracked_roots, expected)

        for entry in ROOT.iterdir():
            if entry.is_file() and entry.name != "app.py":
                self.assertNotIn(
                    entry.suffix.lower(),
                    {".py", ".ps1", ".spec", ".ico", ".html", ".bat", ".vbs"},
                    f"Stray top-level file found: {entry.name}",
                )

    def test_paths_source_mode_keeps_user_data_at_repo_root(self):
        self.assertEqual(paths.DATA_DIR, ROOT)
        self.assertEqual(paths.RESOURCE_DIR, ROOT)
        self.assertEqual(paths.PACKAGE_DIR, ROOT / "src" / "gemini_voice_input")
        self.assertEqual(paths.ICON_PATH, ROOT / "assets" / "voice_input.ico")
        self.assertEqual(paths.SETTINGS_HTML_PATH, ROOT / "src" / "gemini_voice_input" / "settings_ui.html")
        self.assertEqual(paths.PORTABLE_REPLACE_SCRIPT, ROOT / "packaging" / "portable_replace.ps1")
        for asset in (
            paths.ICON_PATH,
            paths.SETTINGS_HTML_PATH,
            paths.PORTABLE_REPLACE_SCRIPT,
            paths.RESOURCE_DIR / "assets" / "wechat_yuanshan.jpg",
            paths.RESOURCE_DIR / "assets" / "shensuan_logo.png",
        ):
            self.assertTrue(asset.is_file(), f"Missing expected asset: {asset}")

    def test_paths_frozen_mode_and_legacy_fallbacks(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            meipass = base / "_internal"
            exe = base / "GeminiVoiceInput.exe"
            (meipass / "assets").mkdir(parents=True)
            (meipass / "assets" / "voice_input.ico").write_bytes(b"ico-new")
            (meipass / "settings_ui.html").write_text("<html></html>", encoding="utf-8")
            (meipass / "portable_replace.ps1").write_text("# ps1", encoding="utf-8")

            res_dir, data_dir = paths.resolve_dirs(
                paths.__file__,
                SimpleNamespace(frozen=True, executable=exe, _MEIPASS=meipass),
            )
            self.assertEqual(res_dir, meipass)
            self.assertEqual(data_dir, base)
            self.assertEqual(paths.get_icon_path(res_dir), meipass / "assets" / "voice_input.ico")
            self.assertEqual(paths.get_settings_html_path(res_dir, res_dir), meipass / "settings_ui.html")
            self.assertEqual(paths.get_portable_replace_script(res_dir), meipass / "portable_replace.ps1")

            # Legacy frozen layout fallback (voice_input.ico directly in _MEIPASS)
            (meipass / "assets" / "voice_input.ico").unlink()
            (meipass / "voice_input.ico").write_bytes(b"ico-legacy")
            self.assertEqual(paths.get_icon_path(res_dir), meipass / "voice_input.ico")

    def test_root_app_shim_import_and_launch_command(self):
        spec = importlib.util.spec_from_file_location("root_app_shim", ROOT / "app.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertTrue(callable(module.main))

        cmd = launch_command(ROOT)
        self.assertEqual(Path(cmd[1]).resolve(), (ROOT / "app.py").resolve())

        proc = subprocess.run(
            [sys.executable, str(ROOT / "app.py"), "--mutex-probe"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=15,
        )
        # 42 when first instance acquires mutex; 0 if a live instance is already running on this host.
        self.assertIn(proc.returncode, (0, 42), f"stderr={proc.stderr}")
        self.assertEqual(proc.stderr.strip(), "")

    @unittest.skipUnless(shutil.which("git"), "Git required")
    def test_version_and_source_update_version_at_both_layouts(self):
        self.assertGreaterEqual(SemVer.parse(VERSION), SemVer.parse("1.2.0"))
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            git = lambda *args: subprocess.check_output(
                ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args],
                cwd=repo,
                stderr=subprocess.DEVNULL,
            ).decode("utf-8").strip()
            git("init", "-b", "main")
            # Legacy root version.py commit
            (repo / "version.py").write_text('VERSION = "1.2.0"\n', encoding="utf-8")
            git("add", ".")
            git("commit", "-m", "legacy layout")
            c_legacy = git("rev-parse", "HEAD")

            # New src/gemini_voice_input/version.py commit
            (repo / "version.py").unlink()
            (repo / "src" / "gemini_voice_input").mkdir(parents=True)
            (repo / "src" / "gemini_voice_input" / "version.py").write_text('VERSION = "1.3.0"\n', encoding="utf-8")
            git("add", "-A")
            git("commit", "-m", "src layout")
            c_new = git("rev-parse", "HEAD")

            self.assertEqual(_version_at(repo, c_legacy), SemVer.parse("1.2.0"))
            self.assertEqual(_version_at(repo, c_new), SemVer.parse("1.3.0"))

    def test_pyinstaller_spec_ast_and_all_referenced_files_exist(self):
        spec_path = ROOT / "packaging" / "gemini-voice-input.spec"
        source = spec_path.read_text(encoding="utf-8")
        ast.parse(source, filename=str(spec_path))

        captured = {}

        class FakeAnalysis:
            def __init__(self, scripts, pathex=(), binaries=(), datas=(), hiddenimports=(), excludes=(), **kw):
                captured["scripts"] = list(scripts)
                captured["pathex"] = list(pathex)
                captured["datas"] = list(datas)
                captured["hiddenimports"] = list(hiddenimports)
                captured["excludes"] = list(excludes)
                self.pure = []
                self.scripts = []
                self.binaries = []
                self.datas = list(datas)

        def fake_exe(*args, **kwargs):
            captured["exe_kwargs"] = kwargs
            return SimpleNamespace()

        def fake_collect_submodules(name, filter=None):
            if name == "gemini_voice_input":
                pkg_dir = ROOT / "src" / "gemini_voice_input"
                return [f"gemini_voice_input.{p.stem}" for p in pkg_dir.glob("*.py") if p.stem != "__init__"]
            return [name]

        fake_hooks = SimpleNamespace(collect_submodules=fake_collect_submodules)
        fake_pyi = SimpleNamespace(utils=SimpleNamespace(hooks=fake_hooks))
        ns = {
            "SPECPATH": str(spec_path.parent),
            "Analysis": FakeAnalysis,
            "PYZ": lambda pure: SimpleNamespace(),
            "EXE": fake_exe,
            "COLLECT": lambda *a, **kw: SimpleNamespace(),
        }
        old_modules = {k: sys.modules.get(k) for k in ("PyInstaller", "PyInstaller.utils", "PyInstaller.utils.hooks")}
        sys.modules["PyInstaller"] = fake_pyi
        sys.modules["PyInstaller.utils"] = fake_pyi.utils
        sys.modules["PyInstaller.utils.hooks"] = fake_hooks
        try:
            exec(compile(source, str(spec_path), "exec"), ns)
        finally:
            for k, v in old_modules.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v

        self.assertEqual([Path(p).resolve() for p in captured["scripts"]], [(ROOT / "app.py").resolve()])
        self.assertIn((ROOT / "src").resolve(), [Path(p).resolve() for p in captured["pathex"]])
        self.assertTrue(Path(captured["exe_kwargs"]["icon"]).is_file())
        self.assertEqual(Path(captured["exe_kwargs"]["icon"]).resolve(), (ROOT / "assets" / "voice_input.ico").resolve())

        bundled_dests = set()
        for src_file, dest_dir in captured["datas"]:
            p = Path(src_file)
            self.assertTrue(p.is_file(), f"Spec data file missing: {p}")
            rel = p.name if dest_dir == "." else f"{dest_dir.rstrip('/')}/{p.name}"
            bundled_dests.add(rel)

        # Ensure both legacy portable updater paths and new asset paths exist in the frozen bundle
        for required in (
            "settings_ui.html",
            "voice_input.ico",
            "assets/voice_input.ico",
            "portable_replace.ps1",
            "assets/wechat_yuanshan.jpg",
            "assets/shensuan_logo.png",
        ):
            self.assertIn(required, bundled_dests)
        self.assertIn("gemini_voice_input.app", captured["hiddenimports"])

    def test_github_workflows_paths_exist_and_no_stale_root_refs(self):
        wf_dir = ROOT / ".github" / "workflows"
        workflows = sorted(wf_dir.glob("*.yml"))
        self.assertTrue(workflows, "Expected workflow YAML files in .github/workflows/")

        path_pattern = re.compile(
            r"(?<![A-Za-z0-9_./-])((?:packaging|scripts|src|docs|assets|tests)/[A-Za-z0-9_./-]+\.(?:py|txt|spec|ps1|md|yml))"
        )
        for wf in workflows:
            text = wf.read_text(encoding="utf-8")
            self.assertNotIn("from version import", text, f"Stale root import in {wf.name}")
            self.assertNotRegex(text, r"(?<!packaging/)requirements-build\.txt", f"Stale requirements-build path in {wf.name}")
            self.assertNotRegex(text, r"(?<!packaging/)gemini-voice-input\.spec", f"Stale spec path in {wf.name}")
            for match in path_pattern.finditer(text):
                rel = match.group(1)
                self.assertTrue((ROOT / rel).exists(), f"Workflow {wf.name} references missing path: {rel}")

    def test_readme_relative_links_and_images_exist(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        # Markdown links/images and HTML src/href attributes
        refs = re.findall(r"(?:\]\(([^)#]+)\)|(?:src|href)=\"([^\"#]+)\")", readme)
        for md_ref, html_ref in refs:
            target = (md_ref or html_ref).strip()
            if not target or target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            resolved = (ROOT / target).resolve()
            self.assertTrue(resolved.exists(), f"Broken README relative link: {target}")

    def test_local_scripts_point_to_repo_root_entry_points(self):
        install_bat = (ROOT / "scripts" / "install.bat").read_text(encoding="utf-8")
        self.assertIn("%~dp0..", install_bat)
        self.assertIn("requirements.txt", install_bat)
        self.assertIn("gemini_voice_input.launchers", install_bat)
        self.assertIn("app.py", install_bat)

        start_bat = (ROOT / "scripts" / "启动语音输入.bat").read_text(encoding="utf-8")
        self.assertIn("%~dp0..", start_bat)
        self.assertIn("app.py", start_bat)

        vbs = (ROOT / "scripts" / "静默启动语音输入.vbs").read_text(encoding="utf-8")
        self.assertEqual(vbs.count("GetParentFolderName"), 2)
        self.assertIn("app.py", vbs)


if __name__ == "__main__":
    unittest.main()
