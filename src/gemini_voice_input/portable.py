"""Validate a PyInstaller onedir distribution before allowing replacement."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import zipfile

from .paths import RESOURCE_DIR, get_portable_replace_script
from .updater import HEX_SHA, UpdateError

APP_DIR = "GeminiVoiceInput"
APP_EXE = "GeminiVoiceInput.exe"
MANIFEST = "distribution.json"
ROOT_PROGRAM_FILES = {APP_EXE, "LICENSE", "THIRD_PARTY_NOTICES.txt", "THIRD_PARTY_NOTICES.md"}
MAX_UNPACKED = 1100 * 1024 * 1024
MAX_FILES = 17000
SORT_KEY = lambda value: value.casefold()

# Some bundled Python packages have spaces, hyphens or + in their package data.
SAFE_SEGMENT = re.compile(r"[A-Za-z0-9_+@(). -]{1,160}")
WINDOWS_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])(?:\.|$)", re.I)
PROTECTED = {"models", "local_models", ".web_settings_profile", ".recovery", ".venv", ".git",
             "ui_settings.json", "history.json", "quota_state.json", "voice_input.log"}


def sha(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def safe_path(path):
    if not isinstance(path, str) or len(path) > 230:
        raise UpdateError("invalid_archive_path")
    parts = path.split("/")
    if any(not SAFE_SEGMENT.fullmatch(p) or p in {".", ".."} or p[-1] in ". "
           or WINDOWS_DEVICE.match(p) or p.casefold() in PROTECTED
           or p.casefold().startswith((".env", "credentials", "secrets", "cookies", "token."))
           or p.casefold().endswith((".pem", ".pfx", ".p12", ".key", ".env", ".log"))
           and path != "_internal/certifi/cacert.pem"
           for p in parts):
        raise UpdateError("invalid_archive_path")
    return parts


def program_file(path):
    parts = safe_path(path)
    if len(parts) == 1:
        if path not in ROOT_PROGRAM_FILES:
            raise UpdateError("unlisted_archive_file")
    elif parts[0] != "_internal":
        raise UpdateError("unlisted_archive_file")
    return parts


def read_manifest(raw):
    try:
        data = json.loads(raw, object_pairs_hook=_unique_items)
    except (ValueError, UnicodeError, RecursionError):
        raise UpdateError("invalid_distribution") from None
    if not isinstance(data, dict) or set(data) != {"version", "files"}:
        raise UpdateError("invalid_distribution")
    files = data["files"]
    if (not isinstance(files, dict) or len(files) > MAX_FILES
            or not {APP_EXE, "LICENSE"} <= files.keys()
            or len({"THIRD_PARTY_NOTICES.txt", "THIRD_PARTY_NOTICES.md"} & files.keys()) != 1):
        raise UpdateError("invalid_distribution")
    names = set()
    for path, digest in files.items():
        program_file(path)
        if path.casefold() in names or not isinstance(digest, str) or not HEX_SHA.fullmatch(digest):
            raise UpdateError("invalid_distribution")
        names.add(path.casefold())
    if not {"_internal/settings_ui.html", "_internal/voice_input.ico",
            "_internal/portable_replace.ps1"} <= files.keys():
        raise UpdateError("invalid_distribution")
    return data


def _unique_items(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate")
        result[key] = value
    return result


def _reparse(path):
    try:
        s = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(s.st_mode) or bool(getattr(s, "st_file_attributes", 0) & 0x400)


def safe_disk(root, relative):
    path = root
    for part in relative.split("/"):
        path = path / part
        if _reparse(path):
            raise UpdateError("linked_program_path")
    return path


def _extract(archive, output, version):
    with zipfile.ZipFile(archive) as z:
        infos = z.infolist()
        if not infos or len(infos) > MAX_FILES + 1:
            raise UpdateError("invalid_archive")
        if sum(i.file_size for i in infos) > MAX_UNPACKED:
            raise UpdateError("download_size")
        by_name = {}
        root_notices = {}
        seen = set()
        for i in infos:
            path = i.orig_filename
            bits = i.external_attr >> 16
            kind = stat.S_IFMT(bits)
            if (i.is_dir() or i.flag_bits & 1 or kind not in (0, stat.S_IFREG)
                    or i.external_attr & 0x410 or i.filename != path
                    or i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise UpdateError("invalid_archive")
            prefix = APP_DIR + "/"
            if path in {"LICENSE", "THIRD_PARTY_NOTICES.md"}:
                if path.casefold() in root_notices:
                    raise UpdateError("invalid_archive_path")
                root_notices[path.casefold()] = i
                continue
            if not path.startswith(prefix):
                raise UpdateError("invalid_archive_path")
            rel = path.removeprefix(prefix)
            if rel != MANIFEST:
                program_file(rel)
            if rel.casefold() in seen:
                raise UpdateError("invalid_archive_path")
            seen.add(rel.casefold())
            by_name[rel] = i
        info = by_name.get(MANIFEST)
        if not info or info.file_size > 3 * 1024 * 1024:
            raise UpdateError("invalid_distribution")
        raw = z.read(info)
        manifest = read_manifest(raw)
        files = manifest["files"]
        if manifest["version"] != version or set(files) | {MANIFEST} != set(by_name):
            raise UpdateError("invalid_distribution")
        if root_notices and set(root_notices) != {"license", "third_party_notices.md"}:
            raise UpdateError("invalid_distribution")
        for name in root_notices:
            app_name = next(path for path in by_name if path.casefold() == name)
            if z.read(root_notices[name]) != z.read(by_name[app_name]):
                raise UpdateError("invalid_distribution")
        output.mkdir()
        for rel, digest in files.items():
            path = safe_disk(output, rel)
            path.parent.mkdir(parents=True, exist_ok=True)
            with z.open(by_name[rel]) as source, path.open("xb") as target:
                shutil.copyfileobj(source, target, 256 * 1024)
            if sha(path) != digest.lower():
                raise UpdateError("invalid_digest")
        (output / MANIFEST).write_bytes(raw)
    return manifest


def prepare_portable(archive, stage, root, version):
    from .version import VERSION
    try:
        new_root = stage / "payload"
        new = _extract(archive, new_root, version)
        old_manifest = safe_disk(root, MANIFEST)
        if old_manifest.stat().st_size > 3 * 1024 * 1024:
            raise UpdateError("invalid_distribution")
        old = read_manifest(old_manifest.read_bytes())
        if old["version"] != VERSION:
            raise UpdateError("invalid_distribution")
        old_paths, new_paths = old["files"], new["files"]
        changes = []
        names = sorted(old_paths.keys() | new_paths.keys(), key=SORT_KEY)
        if len(set(map(SORT_KEY, names))) != len(names):
            raise UpdateError("invalid_archive_path")
        for rel in names + [MANIFEST]:
            local = safe_disk(root, rel)
            before = sha(old_manifest) if rel == MANIFEST else old_paths.get(rel, "")
            after = sha(new_root / MANIFEST) if rel == MANIFEST else new_paths.get(rel, "")
            if local.exists():
                if not local.is_file() or not before or sha(local) != before.lower():
                    raise UpdateError("modified_program_files")
            elif before:
                raise UpdateError("modified_program_files")
            if any(p.exists() and not p.is_dir() for p in local.parents if p != root and root in p.parents):
                raise UpdateError("modified_program_files")
            if before.lower() != after.lower():
                changes.append({"path": rel, "before": before.lower(), "after": after.lower()})
        (stage / "portable-plan.json").write_text(json.dumps({"from": VERSION, "to": version, "changes": changes}), encoding="utf-8")
        script = stage / "portable_replace.ps1"
        shutil.copyfile(get_portable_replace_script(RESOURCE_DIR), script)
        return script
    except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError):
        raise UpdateError("invalid_distribution") from None
