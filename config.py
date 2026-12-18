import datetime
import json
import os
from pathlib import Path
from dotenv import load_dotenv, set_key

from paths import DATA_DIR, RESOURCE_DIR
from launchers import startup_link, write_shortcut

ENV_PATH = DATA_DIR / ".env"
UI_SETTINGS_PATH = DATA_DIR / "ui_settings.json"
HISTORY_PATH = DATA_DIR / "history.json"
LOG_PATH = DATA_DIR / "voice_input.log"

DEFAULT_ENV_TEMPLATE = """# 在 https://aistudio.google.com/apikey 免费获取 Gemini API Key
GEMINI_API_KEY=

# 全局快捷键（例如 Alt+E、F9、Ctrl+Shift+Space）
HOTKEY=Alt+E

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


def load_ui_settings() -> dict:
    data = dict(DEFAULT_UI_SETTINGS)
    if UI_SETTINGS_PATH.exists():
        try:
            loaded = json.loads(UI_SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data.update(loaded)
        except Exception:
            pass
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


def save_ui_settings(settings: dict) -> None:
    # Preserve saved drag coordinates unless explicitly passed or cleared
    existing = load_ui_settings()
    clean = {
        "theme": settings.get("theme", existing["theme"]),
        "width": int(settings.get("width", existing["width"])),
        "height": int(settings.get("height", existing["height"])),
        "expanded_height": int(settings.get("expanded_height", existing["expanded_height"])),
        "font_size": int(settings.get("font_size", existing["font_size"])),
        "default_expanded": bool(settings.get("default_expanded", existing["default_expanded"])),
        "auto_grow": bool(settings.get("auto_grow", existing.get("auto_grow", True))),
        "anchor_cx": settings["anchor_cx"] if "anchor_cx" in settings else existing.get("anchor_cx"),
        "anchor_bottom": settings["anchor_bottom"] if "anchor_bottom" in settings else existing.get("anchor_bottom"),
    }
    UI_SETTINGS_PATH.write_text(
        json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def save_overlay_position(anchor_cx: int, anchor_bottom: int) -> None:
    cur = load_ui_settings()
    cur["anchor_cx"] = int(anchor_cx)
    cur["anchor_bottom"] = int(anchor_bottom)
    save_ui_settings(cur)


def load_history() -> list[dict]:
    if not HISTORY_PATH.exists():
        return []
    try:
        data = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def append_history(text: str, model: str, elapsed: float) -> None:
    items = load_history()
    now = datetime.datetime.now()
    items.insert(
        0,
        {
            "time": now.strftime("%H:%M:%S"),
            "date": now.strftime("%Y-%m-%d"),
            "model": model,
            "elapsed": round(elapsed, 2),
            "text": text,
        },
    )
    items = items[:20]
    HISTORY_PATH.write_text(
        json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
    )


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
