import datetime
import json
import os
from pathlib import Path
from threading import RLock
from dotenv import load_dotenv, set_key

from .history_store import (
    BYTES_PER_MB, DEFAULT_RETENTION, atomic_write, encode_json, history_stats,
    new_item, prune, read_history, retention_values, stage_bytes,
)
from .paths import DATA_DIR, RESOURCE_DIR
from .launchers import startup_link, write_shortcut

ENV_PATH = DATA_DIR / ".env"
UI_SETTINGS_PATH = DATA_DIR / "ui_settings.json"
HISTORY_PATH = DATA_DIR / "history.json"
LOG_PATH = DATA_DIR / "voice_input.log"
_data_lock = RLock()
_retention_write_blocked = False

DEFAULT_ENV_TEMPLATE = """# 在 https://aistudio.google.com/apikey 免费获取 Gemini API Key
GEMINI_API_KEY=

# 全局快捷键（例如 Alt+E、F9、Ctrl+Shift+Space）
HOTKEY=Alt+E

# 一键复制上次转写结果的全局快捷键（留空可关闭，例如 Alt+Shift+E）
COPY_LAST_HOTKEY=Alt+Shift+E

# 首选模式: live (主力 Gemini Transcribe 1 实时流 + Flash-Lite 自动兜底) 或 batch (直接用 Flash-Lite 润色转写)
PREFERRED_MODE=live

# 三级模型配置（对应你 Google AI Studio 免费套餐的高额度模型）
LIVE_MODEL=gemini-transcribe-live-1
FALLBACK_MODELS=gemini-3.5-flash-lite,gemini-3.1-flash-lite

# 可选：如果本机代理没有被 Python 自动识别，可取消注释并填写，例如 http://127.0.0.1:7890
# HTTPS_PROXY=http://127.0.0.1:7890

# 粘贴完成后是否恢复原来的剪贴板内容 (true/false)
RESTORE_CLIPBOARD=true

# 录音过程中是否允许按回车键直接结束并上屏 / Esc 取消 (true/false)
ENTER_TO_CONFIRM=true

# 是否播放提示音 (已有桌面悬浮窗，默认关闭)
ENABLE_SOUND=false

# 可选本地离线兜底引擎（默认不下载、不启用；在设置中心按需下载）
LOCAL_FALLBACK_ENABLED=false
LOCAL_ASR_MODEL=base

# 单次最大录音时长（秒），防止忘关
MAX_RECORD_SECONDS=180

# Optional release source. A blank UPDATE_REPO uses the default repository.
# Set UPDATE_FEED_URL to use an HTTPS mirror feed instead.
UPDATE_REPO=
UPDATE_FEED_URL=
"""

THEME_PRESETS = {
    "A": {"width": 360, "height": 38, "expanded_height": 148, "font_size": 12},
    "B": {"width": 360, "height": 38, "expanded_height": 148, "font_size": 12},
    "C": {"width": 296, "height": 32, "expanded_height": 132, "font_size": 11},
    "D": {"width": 372, "height": 40, "expanded_height": 152, "font_size": 12},
}

DEFAULT_UI_SETTINGS = {
    "theme": "A",
    "width": 360,
    "height": 38,
    "expanded_height": 180,
    "font_size": 12,
    "default_expanded": False,
    "auto_grow": True,
    "anchor_cx": None,
    "anchor_bottom": None,
    **DEFAULT_RETENTION,
}


def ensure_env_file() -> Path:
    if not ENV_PATH.exists():
        ENV_PATH.write_text(DEFAULT_ENV_TEMPLATE, encoding="utf-8")
    return ENV_PATH


def load_config() -> dict:
    ensure_env_file()
    load_dotenv(ENV_PATH, override=True)

    proxy = os.getenv("HTTPS_PROXY", "").strip()
    if proxy:
        os.environ["HTTPS_PROXY"] = proxy
        os.environ["HTTP_PROXY"] = proxy

    fallback_raw = os.getenv(
        "FALLBACK_MODELS", "gemini-3.5-flash-lite,gemini-3.1-flash-lite"
    )
    fallback_models = [m.strip() for m in fallback_raw.split(",") if m.strip()]

    return {
        "api_key": os.getenv("GEMINI_API_KEY", "").strip(),
        "hotkey": os.getenv("HOTKEY", "Alt+E").strip() or "Alt+E",
        "copy_last_hotkey": os.getenv("COPY_LAST_HOTKEY", "Alt+Shift+E").strip(),
        "preferred_mode": os.getenv("PREFERRED_MODE", "live").strip().lower(),
        "live_model": os.getenv("LIVE_MODEL", "gemini-transcribe-live-1").strip(),
        "fallback_models": fallback_models,
        "restore_clipboard": os.getenv("RESTORE_CLIPBOARD", "true").strip().lower()
        == "true",
        "enable_sound": os.getenv("ENABLE_SOUND", "false").strip().lower() == "true",
        "enter_to_confirm": os.getenv("ENTER_TO_CONFIRM", "true").strip().lower() == "true",
        "local_fallback_enabled": os.getenv("LOCAL_FALLBACK_ENABLED", "false").strip().lower() == "true",
        "local_asr_model": os.getenv("LOCAL_ASR_MODEL", "base").strip().lower() or "base",
        "max_record_seconds": int(os.getenv("MAX_RECORD_SECONDS", "180")),
    }


def _read_ui():
    try:
        raw = UI_SETTINGS_PATH.read_bytes()
    except FileNotFoundError:
        return {}, None
    try:
        loaded = json.loads(raw)
        if not isinstance(loaded, dict):
            raise ValueError
        retention_values(loaded)
    except (UnicodeError, ValueError) as exc:
        raise OSError("invalid UI settings file") from exc
    return loaded, raw


def _clean_ui(loaded):
    data = dict(DEFAULT_UI_SETTINGS, **loaded)
    data["theme"] = str(data.get("theme", "A")).upper()
    if data["theme"] not in ("A", "B", "C", "D"):
        data["theme"] = "A"
    data["width"] = max(260, min(640, int(data.get("width", 360))))
    data["height"] = max(30, min(56, int(data.get("height", 38))))
    data["expanded_height"] = max(96, min(300, int(data.get("expanded_height", 148))))
    data["font_size"] = max(10, min(18, int(data.get("font_size", 12))))
    data["default_expanded"] = bool(data.get("default_expanded", False))
    data["auto_grow"] = bool(data.get("auto_grow", True))
    for k in ("anchor_cx", "anchor_bottom"):
        val = data.get(k)
        data[k] = int(val) if isinstance(val, (int, float)) else None
    return data


def load_ui_settings() -> dict:
    with _data_lock:
        try:
            return _clean_ui(_read_ui()[0])
        except (OSError, ValueError, TypeError, OverflowError):
            # Keep the overlay usable. Mutations use the strict reader.
            return dict(DEFAULT_UI_SETTINGS)


def save_ui_settings(settings: dict, retention=None):
    """Persist UI settings and optionally apply a validated retention patch."""
    global _retention_write_blocked
    with _data_lock:
        old, old_bytes = _read_ui()
        merged = dict(old)
        merged.update({key: settings[key] for key in DEFAULT_UI_SETTINGS
                       if key not in DEFAULT_RETENTION and key in settings})
        policy = retention_values(retention or {}, retention_values(old))
        merged.update(policy)
        clean = _clean_ui(merged)
        config_bytes = encode_json(clean)
        if retention is None:
            atomic_write(UI_SETTINGS_PATH, config_bytes)
            return clean, None

        items, old_size = read_history(HISTORY_PATH)
        kept, history_bytes = prune(items, policy, datetime.date.today())
        mb = policy["history_max_mb"]
        if len(kept) == len(items) and (not mb or old_size <= mb * BYTES_PER_MB):
            atomic_write(UI_SETTINGS_PATH, config_bytes)
            _retention_write_blocked = False
            return clean, history_stats(kept, old_size, policy)

        staged = stage_bytes(HISTORY_PATH, history_bytes)
        rollback = None
        try:
            if old_bytes is not None:
                rollback = stage_bytes(UI_SETTINGS_PATH, old_bytes)
            # Commit config first. A failed config write cannot delete history.
            atomic_write(UI_SETTINGS_PATH, config_bytes)
            try:
                os.replace(staged, HISTORY_PATH)
            except OSError:
                try:
                    if rollback is None:
                        UI_SETTINGS_PATH.unlink(missing_ok=True)
                    else:
                        os.replace(rollback, UI_SETTINGS_PATH)
                except OSError:
                    # Keep subsequent appends non-destructive until a successful policy save.
                    _retention_write_blocked = True
                raise
        finally:
            staged.unlink(missing_ok=True)
            if rollback is not None:
                rollback.unlink(missing_ok=True)
        _retention_write_blocked = False
        return clean, history_stats(kept, len(history_bytes), policy)


def save_overlay_position(anchor_cx: int, anchor_bottom: int) -> None:
    save_ui_settings({"anchor_cx": int(anchor_cx), "anchor_bottom": int(anchor_bottom)})


def load_history() -> list[dict]:
    with _data_lock:
        return read_history(HISTORY_PATH)[0]


def history_snapshot():
    with _data_lock:
        policy = retention_values(_read_ui()[0])
        items, size = read_history(HISTORY_PATH)
        return items, size, policy


def append_history(text: str, model: str, elapsed: float) -> None:
    with _data_lock:
        policy = retention_values(_read_ui()[0])
        items, _ = read_history(HISTORY_PATH)
        now = datetime.datetime.now()
        items.insert(0, new_item(text, model, elapsed, now))
        items.sort(key=lambda item: item["timestamp"], reverse=True)
        if _retention_write_blocked:
            raw = encode_json(items)
        else:
            _, raw = prune(items, policy, now.date())
        atomic_write(HISTORY_PATH, raw)


def get_today_usage_count() -> int:
    today = datetime.datetime.now().strftime("%Y-%m-%d")
    return sum(1 for item in load_history() if item.get("date") == today)


def is_autostart_enabled() -> bool:
    return startup_link().is_file()


def set_autostart(enabled: bool) -> None:
    link = startup_link()
    if enabled:
        write_shortcut(link)
    else:
        link.unlink(missing_ok=True)


def save_hotkey(hotkey: str) -> None:
    ensure_env_file()
    set_key(str(ENV_PATH), "HOTKEY", hotkey.strip(), quote_mode="never")


def save_copy_last_hotkey(hotkey: str) -> None:
    ensure_env_file()
    set_key(str(ENV_PATH), "COPY_LAST_HOTKEY", hotkey.strip(), quote_mode="never")


def save_api_key(api_key: str) -> None:
    ensure_env_file()
    set_key(str(ENV_PATH), "GEMINI_API_KEY", api_key.strip(), quote_mode="never")


def save_preferred_mode(mode: str) -> None:
    ensure_env_file()
    set_key(str(ENV_PATH), "PREFERRED_MODE", mode.strip().lower(), quote_mode="never")


def save_local_fallback(enabled: bool, model_name: str = "base") -> None:
    ensure_env_file()
    set_key(str(ENV_PATH), "LOCAL_FALLBACK_ENABLED", "true" if enabled else "false", quote_mode="never")
    set_key(str(ENV_PATH), "LOCAL_ASR_MODEL", model_name.strip().lower(), quote_mode="never")


def save_enter_to_confirm(enabled: bool) -> None:
    ensure_env_file()
    set_key(str(ENV_PATH), "ENTER_TO_CONFIRM", "true" if enabled else "false", quote_mode="never")


def save_enable_sound(enabled: bool) -> None:
    ensure_env_file()
    set_key(str(ENV_PATH), "ENABLE_SOUND", "true" if enabled else "false", quote_mode="never")


def save_restore_clipboard(enabled: bool) -> None:
    ensure_env_file()
    set_key(str(ENV_PATH), "RESTORE_CLIPBOARD", "true" if enabled else "false", quote_mode="never")
