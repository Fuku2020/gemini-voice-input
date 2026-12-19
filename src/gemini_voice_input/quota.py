import datetime
import json
import time
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

from .paths import DATA_DIR

QUOTA_PATH = DATA_DIR / "quota_state.json"

DEFAULT_DAILY_LIMITS = {
    "gemini-transcribe-live-1": 300,
    "gemini-3.5-flash-lite": 500,
    "gemini-3.1-flash-lite": 500,
}

MODEL_DISPLAY_NAMES = {
    "gemini-transcribe-live-1": "Gemini Transcribe 1 (实时流主力)",
    "gemini-3.5-flash-lite": "Gemini 3.5 Flash-Lite (兜底 1)",
    "gemini-3.1-flash-lite": "Gemini 3.1 Flash-Lite (兜底 2)",
    "local-offline": "本地离线模型 (无限次)",
}


def _pacific_tz():
    try:
        return ZoneInfo("America/Los_Angeles")
    except Exception:
        return datetime.timezone(datetime.timedelta(hours=-8))


def current_pt_date_str() -> str:
    return datetime.datetime.now(_pacific_tz()).strftime("%Y-%m-%d")


def next_reset_info() -> dict:
    tz = _pacific_tz()
    now_pt = datetime.datetime.now(tz)
    next_mid_pt = (now_pt + datetime.timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    delta_sec = max(0, int((next_mid_pt - now_pt).total_seconds()))
    hours, rem = divmod(delta_sec, 3600)
    mins = rem // 60

    local_reset = next_mid_pt.astimezone()
    now_local = datetime.datetime.now().astimezone()
    day_word = "今天" if local_reset.date() == now_local.date() else "明天"
    return {
        "pt_date": now_pt.strftime("%Y-%m-%d"),
        "next_reset_label": f"{day_word} {local_reset.strftime('%H:%M')}",
        "countdown_label": f"{hours} 小时 {mins} 分钟",
        "seconds_remaining": delta_sec,
    }


def _load_raw() -> dict:
    today_pt = current_pt_date_str()
    if QUOTA_PATH.exists():
        try:
            data = json.loads(QUOTA_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("pt_date") == today_pt:
                return data
        except Exception:
            pass
    return {"pt_date": today_pt, "counts": {}}


def _save_raw(data: dict) -> None:
    QUOTA_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def record_model_call(model: str) -> None:
    if not model:
        return
    data = _load_raw()
    counts = data.setdefault("counts", {})
    counts[model] = int(counts.get(model, 0)) + 1
    _save_raw(data)


def get_quota_snapshot(
    models: list[str],
    transcriber=None,
) -> dict:
    data = _load_raw()
    counts = data.get("counts", {})
    reset = next_reset_info()
    rows = []

    total_used = 0
    total_limit = 0
    for m in models:
        used = int(counts.get(m, 0))
        limit = DEFAULT_DAILY_LIMITS.get(m, 500)
        remaining = max(0, limit - used)
        pct = min(100, round(used / limit * 100, 1)) if limit > 0 else 0

        status = "ready"
        status_label = "正常可用"
        if transcriber is not None:
            until_ts = transcriber._cooldown_until_ts.get(m, 0.0)
            hits = transcriber._hit_count.get(m, 0)
            if until_ts > time.time():
                if hits >= 2:
                    status = "exhausted"
                    status_label = "今日额度已耗尽（等待重置）"
                else:
                    rem_s = max(1, int(until_ts - time.time()))
                    status = "cooldown"
                    status_label = f"短冷却中（约 {rem_s} 秒后恢复）"

        total_used += used
        total_limit += limit
        rows.append(
            {
                "model": m,
                "name": MODEL_DISPLAY_NAMES.get(m, m),
                "used": used,
                "limit": limit,
                "remaining": remaining,
                "pct": pct,
                "status": status,
                "status_label": status_label,
            }
        )

    return {
        "pt_date": reset["pt_date"],
        "next_reset_label": reset["next_reset_label"],
        "countdown_label": reset["countdown_label"],
        "total_used": total_used,
        "total_limit": total_limit,
        "total_remaining": max(0, total_limit - total_used),
        "models": rows,
    }
