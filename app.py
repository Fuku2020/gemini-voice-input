"""Compatibility entry point for `python app.py`, shortcuts, auto-start, and PyInstaller."""
from pathlib import Path
import sys

_SRC = str(Path(__file__).resolve().parent / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from gemini_voice_input import main  # noqa: E402

if __name__ == "__main__":
    main()
