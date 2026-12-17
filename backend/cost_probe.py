"""Measure what a slot costs straight from the feed, without waiting for a candidate.

The candidate ledger is the slowest possible window on a question the feed answers in
minutes: the spread is observable whether or not a candidate ever appears, and the stop is
derivable from data we already fetch. So the primary measurement is taken here, per instrument
and frame, and the ledger becomes the cross-check rather than the source.

Two things keep a sample honest. The spread is a sample of several ticks, not one, so an
illiquid moment cannot become the verdict. And a pass is one hour's opinion, not a decision:
an instrument is only cut once it has been measured across several distinct session hours,
because a spread at 3am Cairo is not a spread at the London open.
"""
from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable

from auto_live import atr

# The stop the strategy actually places: auto_live.compute_levels sets it at 1.5 x ATR.
STOP_ATR_MULTIPLE = 1.5
DEFAULT_SAMPLES = 3
DEFAULT_SPACING_SECONDS = 1.0
MIN_SESSION_HOURS = 3


def _path() -> Path:
    root = os.getenv("TSL_DATA_DIR", "").strip()
    base = Path(root) if root else Path(__file__).resolve().parent / "data"
    return base / "feed_cost.sqlite3"


def _connect(path: Path | None = None) -> sqlite3.Connection:
    target = path or _path()
    target.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(target, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("""CREATE TABLE IF NOT EXISTS feed_cost_samples (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        instrument TEXT NOT NULL,
        timeframe TEXT NOT NULL,
        sampled_at INTEGER NOT NULL,
        utc_hour INTEGER NOT NULL,
        spread_pct REAL NOT NULL,
        samples INTEGER NOT NULL,
        stop_pct REAL NOT NULL,
        cost_per_r REAL NOT NULL
    )""")
    return db


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    return (ordered[middle] if len(ordered) % 2
            else (ordered[middle - 1] + ordered[middle]) / 2.0)


def sample_spread(client, instrument: str, *, samples: int = DEFAULT_SAMPLES,
                  spacing: float = DEFAULT_SPACING_SECONDS,
                  sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """The median spread over several ticks, so one illiquid quote is not the answer."""
    if getattr(client, "read_tick", None) is None:
        # A client that cannot quote cannot be probed; do not spend the spacing sleeps on it.
        return {"spread_pct": None, "samples": 0, "values": []}
    values: list[float] = []
    for index in range(max(1, int(samples))):
        try:
            tick = client.read_tick(instrument)
            bid, ask = _number(tick.get("bid")), _number(tick.get("ask"))
            if bid and ask is not None and bid > 0 and ask >= bid:
                values.append((ask - bid) / bid * 100.0)
        except Exception:
            pass
        if index + 1 < samples:
            sleep(spacing)
    return {"spread_pct": _median(values), "samples": len(values),
            "values": [round(value, 6) for value in values]}


def stop_pct_from_candles(candles: list[Any], *,
                          multiple: float = STOP_ATR_MULTIPLE) -> float | None:
    """The stop the strategy would place, as a percentage of price: 1.5 x ATR over entry."""
    rows = [{"open": float(row.open), "high": float(row.high),
             "low": float(row.low), "close": float(row.close)} for row in candles]
    if len(rows) < 15:
        return None
    entry = rows[-1]["close"]
    distance = atr(rows) * multiple
    if not entry or entry <= 0 or distance <= 0:
        return None
    return distance / entry * 100.0


def cost_per_r(spread_pct: Any, stop_pct: Any) -> float | None:
    spread, stop = _number(spread_pct), _number(stop_pct)
    if spread is None or stop is None or stop <= 0:
        return None
    return round(spread / stop, 4)


def record(instrument: str, timeframe: str, *, spread_pct: Any, stop_pct: Any,
           samples: int, sampled_at: int | None = None,
           path: Path | None = None) -> dict[str, Any] | None:
    """Store one slot measurement. An unmeasured spread is not stored as a cheap one."""
    value = cost_per_r(spread_pct, stop_pct)
    if value is None:
        return None
    stamp = int(sampled_at if sampled_at is not None else time.time())
    db = _connect(path)
    try:
        db.execute("INSERT INTO feed_cost_samples (instrument, timeframe, sampled_at, utc_hour, "
                   "spread_pct, samples, stop_pct, cost_per_r) VALUES (?,?,?,?,?,?,?,?)",
                   (str(instrument).upper(), str(timeframe), stamp,
                    int((stamp // 3600) % 24), float(spread_pct), int(samples),
                    float(stop_pct), value))
    finally:
        db.close()
    return {"instrument": str(instrument).upper(), "timeframe": str(timeframe),
            "cost_per_r": value, "spread_pct": float(spread_pct),
            "stop_pct": float(stop_pct), "utc_hour": int((stamp // 3600) % 24)}


def feed_profile(*, path: Path | None = None,
                 min_hours: int = MIN_SESSION_HOURS) -> dict[str, dict[str, Any]]:
    """Per instrument: the measured cost per R, and whether enough hours back it."""
    db = _connect(path)
    try:
        rows = [dict(row) for row in db.execute(
            "SELECT instrument, timeframe, utc_hour, cost_per_r, spread_pct FROM feed_cost_samples")]
    finally:
        db.close()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(row["instrument"], []).append(row)
    out: dict[str, dict[str, Any]] = {}
    for instrument, samples in grouped.items():
        values = [row["cost_per_r"] for row in samples]
        hours = sorted({row["utc_hour"] for row in samples})
        by_frame: dict[str, list[float]] = {}
        for row in samples:
            by_frame.setdefault(row["timeframe"], []).append(row["cost_per_r"])
        out[instrument] = {
            "samples": len(values),
            "session_hours": len(hours),
            "median_cost_per_r": round(_median(values), 4),
            "min_cost_per_r": round(min(values), 4),
            "max_cost_per_r": round(max(values), 4),
            "by_frame": {frame: round(_median(frame_values), 4)
                         for frame, frame_values in sorted(by_frame.items())},
            "enough_hours": len(hours) >= min_hours,
        }
    return out


def sampled_this_hour(instrument: str, timeframe: str, *, now: int | None = None,
                      path: Path | None = None) -> bool:
    """Whether this slot already has a reading in the current UTC hour.

    The rule counts distinct session hours, so a second sample inside the same hour buys
    nothing and costs the broker three requests. One reading per slot per hour is enough to
    feed the rule; more is the probe competing with the sweep for the same rate limit.
    """
    stamp = int(now if now is not None else time.time())
    hour_start = stamp - (stamp % 3600)
    db = _connect(path)
    try:
        row = db.execute(
            "SELECT 1 FROM feed_cost_samples WHERE instrument = ? AND timeframe = ? "
            "AND sampled_at >= ? AND sampled_at < ? LIMIT 1",
            (str(instrument).upper(), str(timeframe), hour_start, hour_start + 3600)).fetchone()
    finally:
        db.close()
    return row is not None


def measure_slot(client, instrument: str, timeframe: str, candles: list[Any], *,
                 samples: int = DEFAULT_SAMPLES, path: Path | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 now: int | None = None, force: bool = False) -> dict[str, Any] | None:
    """Sample the spread and derive the stop for one slot, then store the result.

    At most once per slot per session hour unless `force` is set: a second reading in the same
    hour cannot change a rule that counts distinct hours, and it costs three requests.
    """
    if not force and sampled_this_hour(instrument, timeframe, now=now, path=path):
        return None
    stop_pct = stop_pct_from_candles(candles)
    if stop_pct is None:
        return None
    reading = sample_spread(client, instrument, samples=samples, sleep=sleep)
    return record(instrument, timeframe, spread_pct=reading["spread_pct"],
                  stop_pct=stop_pct, samples=reading["samples"],
                  sampled_at=now, path=path)


def feed_slot_profile(*, path: Path | None = None,
                      min_hours: int = MIN_SESSION_HOURS) -> dict[str, dict[str, Any]]:
    """Per slot - instrument and frame - the measured cost per R and its session hours.

    A slot is the unit that can pay or not: the same instrument is cheap on the hour and
    expensive on the five-minute frame, because the stop shrinks and the spread does not.
    """
    db = _connect(path)
    try:
        rows = [dict(row) for row in db.execute(
            "SELECT instrument, timeframe, utc_hour, cost_per_r FROM feed_cost_samples")]
    finally:
        db.close()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(f"{row['instrument']}|{row['timeframe']}", []).append(row)
    out: dict[str, dict[str, Any]] = {}
    for key, samples in grouped.items():
        values = [row["cost_per_r"] for row in samples]
        hours = sorted({row["utc_hour"] for row in samples})
        out[key] = {
            "instrument": samples[0]["instrument"],
            "timeframe": samples[0]["timeframe"],
            "samples": len(values),
            "session_hours": len(hours),
            "median_cost_per_r": round(_median(values), 4),
            "min_cost_per_r": round(min(values), 4),
            "max_cost_per_r": round(max(values), 4),
            "enough_hours": len(hours) >= min_hours,
        }
    return out


def seed(rows: list[dict[str, Any]], *, path: Path | None = None) -> dict[str, int]:
    """Load measurements taken outside the sweep, so a completed pass counts as a session hour.

    A pass over every slot is real measurement, not an estimate: discarding it so the rule can
    rediscover the same numbers over the next few hours would only spend hours scanning slots
    already known not to pay. Rows carry their own sampling time, so a seeded pass lands in the
    session hour it was actually taken in and the three-hour rule still means three hours.
    """
    stored = skipped = 0
    for row in rows:
        instrument = str(row.get("instrument") or "").strip().upper()
        timeframe = str(row.get("timeframe") or "").strip()
        if not instrument or not timeframe:
            skipped += 1
            continue
        result = record(instrument, timeframe, spread_pct=row.get("spread_pct"),
                        stop_pct=row.get("stop_pct"), samples=int(row.get("samples") or 0),
                        sampled_at=row.get("sampled_at"), path=path)
        if result is None:
            skipped += 1
        else:
            stored += 1
    return {"stored": stored, "skipped": skipped}
