"""Prepare a local immutable ZIP and feed for an explicitly named release."""
import argparse
from datetime import datetime, timezone
import importlib.metadata
import json
from pathlib import Path
import re
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from gemini_voice_input.portable import APP_DIR, MANIFEST, program_file, read_manifest, sha
from gemini_voice_input.version import VERSION

LICENSE_WORDS = re.compile(r"^(?:licen[cs]e|copying|notice|authors|copyright)(?:[._-].*)?$", re.I)
BUILD_ONLY = {"pyinstaller", "pyinstaller_hooks_contrib", "altgraph", "pefile",
              "pywin32_ctypes", "pip", "setuptools", "packaging", "playwright",
              "pyee", "greenlet"}


def write_notices(destination):
    with destination.open("w", encoding="utf-8") as output:
        output.write((ROOT / "docs" / "THIRD_PARTY_NOTICES.md").read_text("utf-8") + "\n\n")
        for dist in sorted(importlib.metadata.distributions(), key=lambda item: item.name.lower()):
            if dist.name.lower().replace("-", "_") in BUILD_ONLY:
                continue
            output.write(f"\n===== {dist.name} {dist.version} =====\n")
            for file in sorted(dist.files or ()):
                if ".dist-info" in str(file) and LICENSE_WORDS.match(file.name):
                    output.write(dist.locate_file(file).read_text("utf-8", errors="replace") + "\n")


def archive(dist, output, tag, repo=""):
    if tag != f"v{VERSION}":
        raise SystemExit("Release tag must match VERSION exactly.")
    if repo and not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise SystemExit("Invalid release repository.")
    output.mkdir(parents=True, exist_ok=True)
    root = dist / APP_DIR
    shutil.copyfile(ROOT / "LICENSE", root / "LICENSE")
    write_notices(root / "THIRD_PARTY_NOTICES.md")
    files = {}
    for file in sorted(root.rglob("*")):
        if file.is_symlink() or getattr(file.lstat(), "st_file_attributes", 0) & 0x400:
            raise SystemExit("Distribution contains a link.")
        if file.is_file():
            rel = file.relative_to(root).as_posix()
            if rel != MANIFEST:
                program_file(rel)
                files[rel] = sha(file)
    raw = json.dumps({"version": VERSION, "files": files}, indent=2).encode("utf-8")
    read_manifest(raw)
    (root / MANIFEST).write_bytes(raw)
    name = f"GeminiVoiceInput-win64-{tag}.zip"
    zip_path = output / name
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zipped:
        zipped.write(root / "LICENSE", "LICENSE")
        zipped.write(root / "THIRD_PARTY_NOTICES.md", "THIRD_PARTY_NOTICES.md")
        for rel in sorted([*files, MANIFEST]):
            zipped.write(root / rel, f"{APP_DIR}/{rel}")
    with zipfile.ZipFile(zip_path) as zipped:
        if zipped.testzip():
            raise SystemExit("ZIP failed integrity check.")
    digest = sha(zip_path)
    notes = (ROOT / "docs" / "RELEASE_NOTES.md").read_text("utf-8")
    version_json = {
        "version": VERSION, "published_at": datetime.now(timezone.utc).isoformat(),
        "notes": notes, "download_url": f"https://github.com/{repo}/releases/download/{tag}/{name}" if repo else "",
        "sha256": digest,
    }
    (output / "version.json").write_text(json.dumps(version_json, ensure_ascii=False, indent=2), "utf-8")
    (output / f"{name}.sha256").write_text(f"{digest}  {name}\n", encoding="ascii")
    print(f"{name} {zip_path.stat().st_size} bytes {digest} files={len(files)+1}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag", required=True)
    parser.add_argument("--repo", default="")
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    parser.add_argument("--output", type=Path, default=ROOT / "dist/release")
    args = parser.parse_args()
    archive(args.dist, args.output, args.tag, args.repo)
