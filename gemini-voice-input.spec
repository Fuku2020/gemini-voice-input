# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import struct
import sys

from PyInstaller.utils.hooks import collect_submodules

if sys.platform != "win32" or struct.calcsize("P") != 8:
    raise SystemExit("Build with 64-bit Python on Windows.")

root = Path(SPECPATH)
a = Analysis(
    [str(root / "app.py")],
    pathex=[str(root)],
    binaries=[],
    datas=[(str(root / name), ".") for name in
           ("settings_ui.html", "voice_input.ico", "portable_replace.ps1")]
          + [(str(root / "assets" / name), "assets") for name in
             ("wechat_yuanshan.jpg", "shensuan_logo.png")],
    hiddenimports=["pystray._win32", "anyio._backends._asyncio"] +
                   collect_submodules("tzdata", filter=lambda name: ".tests" not in name),
    excludes=["pytest", "unittest", "IPython", "matplotlib", "scipy", "pandas",
              "torch", "tensorflow", "tkinter.test", "faster_whisper", "ctranslate2",
              "av", "onnxruntime", "huggingface_hub", "tokenizers", "av.libs", "hf_xet"],
    noarchive=False,
)
a.datas = [entry for entry in a.datas if
           not any(part in {"test", "tests", "__pycache__"} for part in entry[0].replace("\\", "/").split("/"))
           and not entry[0].lower().endswith((".onnx", ".bin"))]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="GeminiVoiceInput",
          console=False, icon=str(root / "voice_input.ico"), upx=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="GeminiVoiceInput")
