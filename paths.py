"""Separate immutable bundled assets from portable user data."""
from pathlib import Path
import sys


def resolve_dirs(module_file, runtime=sys):
    if getattr(runtime, "frozen", False):
        data = Path(runtime.executable).resolve().parent
        return Path(getattr(runtime, "_MEIPASS", data)).resolve(), data
    data = Path(module_file).resolve().parent
    return data, data


RESOURCE_DIR, DATA_DIR = resolve_dirs(__file__)
FROZEN = bool(getattr(sys, "frozen", False))
