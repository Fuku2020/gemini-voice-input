"""Local emergency recovery cache for the most recent failed or in-flight audio recording."""
import datetime
import json
import os
import wave
from pathlib import Path
from threading import RLock
from typing import Optional

from .history_store import atomic_write, encode_json
from .paths import DATA_DIR

RECOVERY_DIR = DATA_DIR / ".recovery"
FAILED_AUDIO_PATH = RECOVERY_DIR / "last_failed.wav"
FAILED_META_PATH = RECOVERY_DIR / "last_failed.json"

_recovery_lock = RLock()


def _paths(base_dir: Optional[Path] = None) -> tuple[Path, Path, Path]:
    root = RECOVERY_DIR if base_dir is None else base_dir
    return root, root / "last_failed.wav", root / "last_failed.json"


def _pcm_to_wav(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
    import io

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def save_failed_audio(
    pcm_bytes: bytes,
    duration: float,
    reason: str = "",
    partial_text: str = "",
    sample_rate: int = 16000,
    base_dir: Optional[Path] = None,
) -> dict:
    """Persist the latest failed recording so the user can retry without re-speaking."""
    if not pcm_bytes:
        raise ValueError("pcm_bytes cannot be empty")
    root, wav_path, meta_path = _paths(base_dir)
    now = datetime.datetime.now().isoformat(sep=" ", timespec="seconds")
    meta = {
        "timestamp": now,
        "duration": round(max(0.0, float(duration)), 1),
        "sample_rate": int(sample_rate),
        "reason": (reason or "").strip()[:160],
        "has_partial": bool((partial_text or "").strip()),
        "partial_chars": len((partial_text or "").strip()),
        "partial_text": (partial_text or "").strip(),
        "bytes": len(pcm_bytes),
    }
    wav_data = _pcm_to_wav(pcm_bytes, sample_rate=sample_rate)
    with _recovery_lock:
        root.mkdir(parents=True, exist_ok=True)
        atomic_write(wav_path, wav_data)
        atomic_write(meta_path, encode_json(meta))
    return meta


def get_failed_audio_info(base_dir: Optional[Path] = None) -> Optional[dict]:
    """Return safe public metadata for the cached failed recording, or None if absent."""
    _, wav_path, meta_path = _paths(base_dir)
    with _recovery_lock:
        if not wav_path.is_file() or not meta_path.is_file():
            return None
        try:
            data = json.loads(meta_path.read_bytes().decode("utf-8"))
            if not isinstance(data, dict):
                return None
            return {
                "timestamp": str(data.get("timestamp", "")),
                "duration": float(data.get("duration", 0.0)),
                "sample_rate": int(data.get("sample_rate", 16000)),
                "reason": str(data.get("reason", "")),
                "has_partial": bool(data.get("has_partial", False)),
                "partial_chars": int(data.get("partial_chars", 0)),
            }
        except (OSError, ValueError, TypeError):
            return None


def load_failed_audio(base_dir: Optional[Path] = None) -> Optional[tuple[bytes, dict]]:
    """Load the saved failed audio PCM bytes and full metadata, or None if unavailable."""
    _, wav_path, meta_path = _paths(base_dir)
    with _recovery_lock:
        if not wav_path.is_file() or not meta_path.is_file():
            return None
        try:
            meta = json.loads(meta_path.read_bytes().decode("utf-8"))
            if not isinstance(meta, dict):
                return None
            with wave.open(str(wav_path), "rb") as wf:
                pcm_bytes = wf.readframes(wf.getnframes())
            if not pcm_bytes:
                return None
            return pcm_bytes, meta
        except (OSError, ValueError, wave.Error):
            return None


def clear_failed_audio(base_dir: Optional[Path] = None) -> None:
    """Remove the cached failed recording after a successful transcription."""
    _, wav_path, meta_path = _paths(base_dir)
    with _recovery_lock:
        for path in (wav_path, meta_path):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
