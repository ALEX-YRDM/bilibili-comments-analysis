from __future__ import annotations

import hashlib
import time


def now_ts() -> int:
    return int(time.time())


def sha1_short(text: str, length: int = 16) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:length]


def normalize_location(raw: str | None) -> str | None:
    """'IP属地：浙江' -> '浙江'; keep unknown formats as-is."""
    if not raw:
        return None
    value = raw.strip()
    for prefix in ("IP属地：", "IP属地:"):
        if value.startswith(prefix):
            return value[len(prefix) :].strip() or None
    return value or None


def first_line(text: str, limit: int = 80) -> str:
    line = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    return line[:limit]


def safe_int(value: object, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
