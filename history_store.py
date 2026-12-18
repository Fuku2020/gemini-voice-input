"""History normalization, retention and queries. Callers serialize mutations."""
import datetime as dt
import hashlib
import json
import math
import os
import re
import tempfile
import uuid
from collections import Counter
from pathlib import Path


DEFAULT_RETENTION = {
    "history_max_count": 1000,
    "history_max_days": 365,
    "history_max_mb": 20,
}
BYTES_PER_MB = 1_000_000


class HistoryError(OSError):
    """An existing history file could not be read safely."""


def retention_values(values, base=None):
    base = DEFAULT_RETENTION if base is None else base
    result = {key: values.get(key, base[key]) for key in DEFAULT_RETENTION}
    count, days, mb = result.values()
    if type(count) is not int or not (count == 0 or 20 <= count <= 100_000):
        raise ValueError("history_max_count")
    if type(days) is not int or days < 0:
        raise ValueError("history_max_days")
    if type(mb) not in (int, float) or not (mb == 0 or 1 <= mb <= 500):
        raise ValueError("history_max_mb")
    return result


def encode_json(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")


def stage_bytes(path: Path, data: bytes) -> Path:
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    staged = Path(name)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
    except BaseException:
        staged.unlink(missing_ok=True)
        raise
    return staged


def atomic_write(path, data):
    staged = stage_bytes(path, data)
    try:
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def _timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", value):
        raise ValueError("timestamp")
    return dt.datetime.fromisoformat(value)


def new_item(text, model, elapsed, now):
    stamp = now.isoformat(sep=" ", timespec="seconds")
    return {
        "id": uuid.uuid4().hex, "timestamp": stamp, "date": stamp[:10],
        "minute": stamp[11:16], "time": stamp[11:], "text": text,
        "model": model, "elapsed": round(elapsed, 2), "chars": len(text),
    }


def read_history(path):
    try:
        with path.open("rb") as file:
            raw = file.read()
            fallback_date = dt.datetime.fromtimestamp(os.fstat(file.fileno()).st_mtime).date().isoformat()
    except FileNotFoundError:
        return [], 0
    try:
        records = json.loads(raw)
        if not isinstance(records, list):
            raise ValueError("history must be an array")
        items = []
        used = set()
        reserved = {row["id"] for row in records if isinstance(row, dict)
                    and isinstance(row.get("id"), str) and row["id"]}
        occurrences = Counter()
        for row in records:
            if not isinstance(row, dict) or not isinstance(row.get("text"), str):
                raise ValueError("invalid history entry")
            stamp = row.get("timestamp")
            if stamp is None:
                clock = row.get("time", "00:00:00")
                if not isinstance(clock, str):
                    raise ValueError("time")
                if len(clock) == 5:
                    clock += ":00"
                stamp = clock if len(clock) == 19 else f"{row.get('date') or fallback_date} {clock}"
            _timestamp(stamp)
            entry_id = row.get("id")
            if not isinstance(entry_id, str) or not entry_id or entry_id in used:
                digest = hashlib.sha256(encode_json(row)).hexdigest()
                while True:
                    occurrences[digest] += 1
                    entry_id = uuid.uuid5(uuid.NAMESPACE_URL, f"gvi-history:{digest}:{occurrences[digest]}").hex
                    if entry_id not in used and entry_id not in reserved:
                        break
            used.add(entry_id)
            elapsed = row.get("elapsed", 0)
            if type(elapsed) not in (int, float) or not math.isfinite(elapsed):
                raise ValueError("elapsed")
            model = row.get("model", "")
            if not isinstance(model, str):
                raise ValueError("model")
            items.append(dict(row, id=entry_id, timestamp=stamp, date=stamp[:10],
                              minute=stamp[11:16], time=stamp[11:], model=model,
                              elapsed=elapsed, chars=len(row["text"])))
        return sorted(items, key=lambda item: item["timestamp"], reverse=True), len(raw)
    except (UnicodeError, ValueError, OverflowError, TypeError) as exc:
        raise HistoryError("invalid history file") from exc


def prune(items, retention, today):
    days = retention["history_max_days"]
    if days:
        # Include today as the first calendar day.
        cutoff = dt.date.fromordinal(max(1, today.toordinal() - days + 1)).isoformat()
        items = [item for item in items if item["date"] >= cutoff]
    count = retention["history_max_count"]
    if count:
        items = items[:count]
    mb = retention["history_max_mb"]
    if not mb:
        return items, encode_json(items)
    budget = int(mb * BYTES_PER_MB)
    # This is the exact indentation, separators and UTF-8 used by encode_json.
    entries = []
    size = 2
    for item in items:
        entry = b"\n".join(b"  " + line for line in encode_json(item).split(b"\n"))
        size += len(entry) + 2
        if size > budget:
            break
        entries.append(entry)
    return items[:len(entries)], (b"[\n" + b",\n".join(entries) + b"\n]" if entries else b"[]")


def history_stats(items, size, retention):
    return {"total": len(items), "file_size_bytes": size, "retention": retention}


def history_query(items, size, retention, params):
    def one(key, default=""):
        if key not in params:
            return default
        if len(params[key]) != 1:
            raise ValueError(key)
        return params[key][0]

    def bounded_int(key, default, minimum, maximum=None):
        value = one(key, str(default))
        if not re.fullmatch(r"[0-9]+", value):
            raise ValueError(key)
        try:
            number = int(value)
        except ValueError:
            raise ValueError(key) from None
        if number < minimum or (maximum is not None and number > maximum):
            raise ValueError(key)
        return number

    def date(key):
        value = one(key)
        if key in params:
            try:
                if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                    raise ValueError
                dt.date.fromisoformat(value)
            except ValueError:
                raise ValueError(key) from None
        return value

    def minute(key):
        value = one(key)
        if key in params and not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
            raise ValueError(key)
        return value

    q = one("q").strip().casefold()
    exact, first, last = date("date"), date("start_date"), date("end_date")
    if first and last and first > last:
        raise ValueError("date_range")
    start, end = minute("start_time"), minute("end_time")
    limit = bounded_int("limit", 50, 1, 500)
    offset = bounded_int("offset", 0, 0)

    def matches(item):
        day, mins = item["date"], item["minute"]
        if (exact and day != exact) or (first and day < first) or (last and day > last):
            return False
        if start and end and start > end:
            within_minutes = mins >= start or mins <= end
        else:
            within_minutes = (not start or mins >= start) and (not end or mins <= end)
        return within_minutes and (not q or q in item["text"].casefold())

    filtered = [item for item in items if matches(item)]
    dates = Counter(item["date"] for item in filtered)
    return dict(history_stats(items, size, retention),
                items=filtered[offset:offset + limit], filtered_total=len(filtered),
                dates=[{"date": day, "count": dates[day]} for day in sorted(dates, reverse=True)])
