"""Arrange graceful application shutdown and verify a replacement started."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess

from .launchers import launch_command
from .paths import DATA_DIR

GATE = ".gvi-update-active"
STAGE_ENV = "GVI_UPDATE_STAGE"


def process_creation():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    get = kernel.GetProcessTimes
    get.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(ctypes.c_ulonglong)] * 4
    get.restype = wintypes.BOOL
    times = [ctypes.c_ulonglong() for _ in range(4)]
    if not get(kernel.GetCurrentProcess(), *(ctypes.byref(i) for i in times)):
        raise ctypes.WinError(ctypes.get_last_error())
    return times[0].value


def pending_start(root=DATA_DIR):
    """Return permission to start, and the authorized stage for restart."""
    gate = root / GATE
    try:
        stage = gate.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return True, None
    except (OSError, UnicodeError):
        return False, None
    if (stage.startswith(".gvi-update-") and stage.isascii()
            and stage[len(".gvi-update-"):].replace("_", "").isalnum()
            and os.environ.get(STAGE_ENV) == stage):
        return True, root / stage
    return False, None


def spawn_helper(command, stage):
    root = stage.parent
    gate = root / GATE
    # The existence of this file blocks every ordinary entry point during replacement.
    try:
        with gate.open("x", encoding="ascii") as file:
            file.write(stage.name)
    except FileExistsError:
        return False
    try:
        metadata = {
            "pid": os.getpid(), "created": process_creation(), "command": launch_command(root),
        }
        (stage / "handoff.json").write_text(json.dumps(metadata), encoding="utf-8")
        subprocess.Popen(command, cwd=stage, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW)
        return True
    except (OSError, ValueError):
        gate.unlink(missing_ok=True)
        return False


def restart_result(root=DATA_DIR):
    path = root / ".gvi-update-result"
    try:
        value = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return None
    return value if value in {"updated", "restored", "recovery_required"} else None
