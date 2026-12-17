"""The broker's own trading calendar, so a session break is not read as missing data.

Metals break once a day: XAUUSD and XAGUSD are shut from 21:58 to 23:00 UTC, which is a
two-hour hole in a one-hour candle series. The candle validator read that hole as a gap and
refused the instrument, and after the break the newest closed candle looked stale, so every
metals slot in the sweep was skipped for a reason that was ours rather than the market's.

The calendar comes from the broker, not from a table here: `trade_sessions` on the
instrument's own conditions says exactly when it trades. When that is unavailable the
allowance is zero and the old strict check applies, so a missing calendar can only ever be
stricter, never looser. Continuously traded instruments have no closed seconds in their
calendar, so nothing about them changes.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

DAY_INDEX = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
SECONDS_PER_DAY = 86400
DEFAULT_TTL_SECONDS = 6 * 3600
DEFAULT_STEP_SECONDS = 300
MAX_SAMPLES = 4000

_CACHE: dict[str, tuple[float, list[dict[str, Any]] | None]] = {}


def _clock_day_seconds(value: Any) -> tuple[int, int] | None:
    """'Thu, 21:58:00' -> (3, 79080). The broker states its calendar as day plus clock."""
    text = str(value or "").strip()
    if not text or "," not in text:
        return None
    day_part, clock_part = text.split(",", 1)
    day = DAY_INDEX.get(day_part.strip()[:3].title())
    if day is None:
        return None
    pieces = clock_part.strip().split(":")
    try:
        hour, minute = int(pieces[0]), int(pieces[1])
        second = int(float(pieces[2])) if len(pieces) > 2 else 0
    except (IndexError, ValueError):
        return None
    if not (0 <= hour < 24 and 0 <= minute < 60 and 0 <= second < 60):
        return None
    return day, hour * 3600 + minute * 60 + second


def normalise(rows: Iterable[Any] | None) -> list[dict[str, Any]]:
    """The sessions that actually trade, as absolute week-second spans."""
    spans: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        start = _clock_day_seconds(row.get("week_start_time"))
        end = _clock_day_seconds(row.get("week_end_time"))
        if start is None or end is None:
            continue
        start_abs = start[0] * SECONDS_PER_DAY + start[1]
        end_abs = end[0] * SECONDS_PER_DAY + end[1]
        if end_abs < start_abs:               # a session that wraps past Sunday
            end_abs += 7 * SECONDS_PER_DAY
        spans.append({"enabled": str(row.get("trade_mode", "")).strip().lower() == "enabled",
                      "start": start_abs, "end": end_abs})
    return spans


def is_open(spans: list[dict[str, Any]], moment_ts: float) -> bool:
    """True when an enabled session covers this instant."""
    moment = datetime.fromtimestamp(float(moment_ts), timezone.utc)
    moment_abs = moment.weekday() * SECONDS_PER_DAY + moment.hour * 3600 + moment.minute * 60 + moment.second
    for span in spans:
        if not span["enabled"]:
            continue
        # Compare against the same week, and against the previous week for a span that wrapped.
        for offset in (0, 7 * SECONDS_PER_DAY):
            if span["start"] <= moment_abs + offset <= span["end"]:
                return True
    return False


def closed_seconds(spans: list[dict[str, Any]] | None, start_ts: float, end_ts: float, *,
                   step_seconds: int = DEFAULT_STEP_SECONDS,
                   max_samples: int = MAX_SAMPLES) -> float:
    """How many seconds of [start_ts, end_ts] fall outside the instrument's sessions.

    Sampled rather than solved, because a broker's calendar is a list of spans, not a
    function. No spans means no allowance: the caller keeps its strict check.
    """
    if not spans:
        return 0.0
    start, end = float(start_ts), float(end_ts)
    if end <= start:
        return 0.0
    span = end - start
    step = max(1.0, float(step_seconds))
    if span / step > max_samples:
        step = span / max_samples
    closed = 0.0
    moment = start
    while moment < end:
        if not is_open(spans, moment):
            closed += min(step, end - moment)
        moment += step
    return closed


def sessions_from_conditions(conditions: Any) -> list[dict[str, Any]] | None:
    if not isinstance(conditions, dict):
        return None
    spans = normalise(conditions.get("trade_sessions"))
    return spans or None


def sessions_for(client: Any, instrument: str, *, ttl_seconds: float = DEFAULT_TTL_SECONDS,
                 clock: Callable[[], float] = time.time) -> list[dict[str, Any]] | None:
    """The instrument's own trading calendar, cached. None when it cannot be read."""
    key = str(instrument or "").strip().upper()
    if not key:
        return None
    now = clock()
    cached = _CACHE.get(key)
    if cached and now - cached[0] < ttl_seconds:
        return cached[1]
    reader = getattr(client, "read_instrument_conditions", None)
    if reader is None:
        return None
    try:
        spans = sessions_from_conditions(reader(key))
    except Exception:
        return None
    _CACHE[key] = (now, spans)
    return spans


def clear_cache() -> None:
    _CACHE.clear()
