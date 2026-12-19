"""Separate immutable bundled assets from portable user data."""
from pathlib import Path
import sys


def _source_root(module_file) -> Path:
    pkg_dir = Path(module_file).resolve().parent
    if pkg_dir.name == "gemini_voice_input" and pkg_dir.parent.name == "src":
        return pkg_dir.parents[1]
    return pkg_dir


def resolve_dirs(module_file, runtime=sys):
    if getattr(runtime, "frozen", False):
        data = Path(runtime.executable).resolve().parent
        return Path(getattr(runtime, "_MEIPASS", data)).resolve(), data
    root = _source_root(module_file)
    return root, root


def _first_existing(*candidates: Path) -> Path:
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def get_icon_path(resource_dir: Path | None = None) -> Path:
    base = RESOURCE_DIR if resource_dir is None else Path(resource_dir)
    return _first_existing(
        base / "assets" / "voice_input.ico",
        base / "voice_input.ico",
    )


def get_settings_html_path(
    package_dir: Path | None = None,
    resource_dir: Path | None = None,
) -> Path:
    pkg = PACKAGE_DIR if package_dir is None else Path(package_dir)
    res = RESOURCE_DIR if resource_dir is None else Path(resource_dir)
    return _first_existing(
        pkg / "settings_ui.html",
        res / "settings_ui.html",
        res / "src" / "gemini_voice_input" / "settings_ui.html",
    )


def get_portable_replace_script(resource_dir: Path | None = None) -> Path:
    base = RESOURCE_DIR if resource_dir is None else Path(resource_dir)
    return _first_existing(
        base / "packaging" / "portable_replace.ps1",
        base / "portable_replace.ps1",
    )


RESOURCE_DIR, DATA_DIR = resolve_dirs(__file__)
FROZEN = bool(getattr(sys, "frozen", False))
PACKAGE_DIR = RESOURCE_DIR if FROZEN else Path(__file__).resolve().parent
ICON_PATH = get_icon_path()
SETTINGS_HTML_PATH = get_settings_html_path()
PORTABLE_REPLACE_SCRIPT = get_portable_replace_script()
