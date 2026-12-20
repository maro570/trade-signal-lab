"""Measure what a slot costs straight from the feed, without waiting for a candidate.

The candidate ledger is the slowest possible window on a question the feed answers in
minutes: the spread is observable whether or not a candidate ever appears, and the stop is
derivable from data we already fetch. So the primary measurement is taken here, per instrument
and frame, and the ledger becomes the cross-check rather than the source.

Two things keep a sample honest. The spread is a sample of several ticks, not one, so an
illiquid moment cannot become the verdict. And a pass is one hour's opinion, not a decision:
an instrument is only cut once it has been measured across several distinct session hours,
because a spread at 3am Cairo is not a spread at the London open.

The same store now also carries the bar the spread was measured against: open, high, low,
close, volume, the bar's own timestamp, the bid and the ask, the moment of the observation
and the account it came from. A cost per R computed from a published spread is an estimate;
the same number computed from the broker's own quote history is a measurement, and it is the
only way the number that decides everything gets measured instead of assumed. The row's
identity is the bar and the account, so a poll that sees the same bar again writes nothing
and a restart cannot duplicate or lose the sequence - it re-reads the window and the rows
that already exist are left alone.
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


# The stored observation: the bar, the quote beside it, and who it came from. The measurement
# columns are nullable because an unreadable quote or a window too short for a stop is a
# missing measurement, not a cheap one.
_CREATE_TABLE = """CREATE TABLE feed_cost_samples (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        instrument TEXT NOT NULL,
        timeframe TEXT NOT NULL,
        sampled_at INTEGER NOT NULL,
        utc_hour INTEGER NOT NULL,
        spread_pct REAL,
        samples INTEGER NOT NULL DEFAULT 0,
        stop_pct REAL,
        cost_per_r REAL,
        bar_ts INTEGER,
        bar_open REAL,
        bar_high REAL,
        bar_low REAL,
        bar_close REAL,
        bar_volume REAL,
        bid REAL,
        ask REAL,
        account_mode TEXT NOT NULL DEFAULT 'unknown',
        source TEXT NOT NULL DEFAULT 'live'
    )"""

# Paths already carrying the current shape, so a write does not re-run the migration.
_MIGRATED: set[str] = set()


def _migrate(db: sqlite3.Connection, target: Path) -> None:
    """Bring the store up to the shape that holds a bar, once per file.

    v1 held only the hourly cost sample: no bar, no bid or ask, no account, and a NOT NULL on
    every measurement column. The recorder needs all of that, and a spread that could not be
    read has to be storable as missing rather than as zero, so the constraint has to go.
    SQLite cannot drop one in place, so the table is rebuilt once and the rows it already held
    are carried over unchanged. An empty store is simply created.
    """
    key = str(target)
    if key in _MIGRATED:
        return
    columns = {row[1] for row in db.execute("PRAGMA table_info(feed_cost_samples)")}
    if not columns:
        db.execute(_CREATE_TABLE)
    elif "bar_ts" not in columns:
        db.execute("BEGIN IMMEDIATE")
        try:
            db.execute("ALTER TABLE feed_cost_samples RENAME TO feed_cost_samples_v1")
            db.execute(_CREATE_TABLE)
            db.execute("""INSERT INTO feed_cost_samples
                (id, instrument, timeframe, sampled_at, utc_hour, spread_pct, samples,
                 stop_pct, cost_per_r)
                SELECT id, instrument, timeframe, sampled_at, utc_hour, spread_pct, samples,
                       stop_pct, cost_per_r
                FROM feed_cost_samples_v1""")
            db.execute("DROP TABLE feed_cost_samples_v1")
            db.execute("COMMIT")
        except Exception:
            db.execute("ROLLBACK")
            raise
    # The bar and the account are the identity of a recorded observation. The partial index
    # leaves the older hourly samples alone, which have no bar to be unique on.
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_feed_bar ON feed_cost_samples"
               " (instrument, timeframe, bar_ts, account_mode) WHERE bar_ts IS NOT NULL")
    db.execute("CREATE INDEX IF NOT EXISTS idx_feed_slot ON feed_cost_samples"
               " (instrument, timeframe, sampled_at)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_feed_bar_ts ON feed_cost_samples (bar_ts)")
    _MIGRATED.add(key)


def _connect(path: Path | str | None = None) -> sqlite3.Connection:
    target = Path(path) if path is not None else _path()
    target.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(target, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    _migrate(db, target)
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
        return {"spread_pct": None, "samples": 0, "values": [], "bid": None, "ask": None}
    values: list[float] = []
    last_bid = last_ask = None
    for index in range(max(1, int(samples))):
        try:
            tick = client.read_tick(instrument)
            bid, ask = _number(tick.get("bid")), _number(tick.get("ask"))
            if bid and ask is not None and bid > 0 and ask >= bid:
                values.append((ask - bid) / bid * 100.0)
                # The quote the last usable reading came from, kept beside the median so the
                # stored row carries the price level the spread was measured at.
                last_bid, last_ask = bid, ask
        except Exception:
            pass
        if index + 1 < samples:
            sleep(spacing)
    return {"spread_pct": _median(values), "samples": len(values),
            "values": [round(value, 6) for value in values],
            "bid": last_bid, "ask": last_ask}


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


def record_bar(instrument: str, timeframe: str, *, bar_ts: int, bar_open: Any = None,
               bar_high: Any = None, bar_low: Any = None, bar_close: Any = None,
               bar_volume: Any = None, bid: Any = None, ask: Any = None,
               spread_pct: Any = None, stop_pct: Any = None, samples: int = 0,
               account_mode: str = "unknown", source: str = "live",
               sampled_at: int | None = None,
               path: Path | None = None) -> dict[str, Any] | None:
    """Store one observation of one bar, once, whoever polls it and however often.

    The bar's own timestamp and the account are the identity: a poll that sees the bar again
    writes nothing, and a restart that re-reads the window writes nothing either, so the
    sequence cannot be duplicated by asking twice or lost by starting over. A quote that
    could not be read is stored as missing, which is why the measurement columns are nullable:
    an unmeasured bar is not a cheap one.
    """
    if bar_ts is None:
        return None
    name = str(instrument).strip().upper()
    frame = str(timeframe).strip()
    if not name or not frame:
        return None
    stamp = int(sampled_at if sampled_at is not None else time.time())
    spread, stop = _number(spread_pct), _number(stop_pct)
    value = cost_per_r(spread, stop)
    mode = str(account_mode or "unknown").strip().lower() or "unknown"
    db = _connect(path)
    try:
        cursor = db.execute(
            "INSERT OR IGNORE INTO feed_cost_samples (instrument, timeframe, sampled_at,"
            " utc_hour, spread_pct, samples, stop_pct, cost_per_r, bar_ts, bar_open, bar_high,"
            " bar_low, bar_close, bar_volume, bid, ask, account_mode, source)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (name, frame, stamp, int((stamp // 3600) % 24), spread, int(samples or 0),
             stop, value, int(bar_ts), _number(bar_open), _number(bar_high), _number(bar_low),
             _number(bar_close), _number(bar_volume), _number(bid), _number(ask),
             mode, str(source or "live")))
        inserted = cursor.rowcount == 1
    finally:
        db.close()
    return {"instrument": name, "timeframe": frame, "bar_ts": int(bar_ts),
            "inserted": inserted, "spread_pct": spread, "stop_pct": stop,
            "cost_per_r": value, "account_mode": mode, "source": str(source or "live")}


def newest_bar_by_slot(*, path: Path | None = None) -> dict[str, int]:
    """The newest bar recorded per slot, so a poll can skip a bar it already holds."""
    db = _connect(path)
    try:
        rows = db.execute(
            "SELECT instrument, timeframe, MAX(bar_ts) AS newest FROM feed_cost_samples"
            " WHERE bar_ts IS NOT NULL GROUP BY instrument, timeframe").fetchall()
    finally:
        db.close()
    return {f"{row['instrument']}|{row['timeframe']}": int(row["newest"] or 0) for row in rows}


def slot_depths(*, path: Path | None = None) -> list[dict[str, Any]]:
    """Per slot: how many bars are held, and how far back the oldest one reaches."""
    db = _connect(path)
    try:
        rows = db.execute(
            "SELECT instrument, timeframe, COUNT(*) AS bars, MIN(bar_ts) AS oldest,"
            " MAX(bar_ts) AS newest, SUM(CASE WHEN cost_per_r IS NOT NULL THEN 1 ELSE 0 END)"
            " AS measured FROM feed_cost_samples WHERE bar_ts IS NOT NULL"
            " GROUP BY instrument, timeframe ORDER BY instrument, timeframe").fetchall()
    finally:
        db.close()
    return [{"instrument": row["instrument"], "timeframe": row["timeframe"],
             "bars": int(row["bars"]), "measured": int(row["measured"] or 0),
             "oldest_bar_ts": int(row["oldest"] or 0),
             "newest_bar_ts": int(row["newest"] or 0)} for row in rows]


def feed_status(*, path: Path | None = None) -> dict[str, Any]:
    """What the store actually holds: rows, newest bar, and where they came from.

    A recorder nobody has seen write a row is not a recorder, so this is the read side of
    the write: the counts and the newest timestamp are the evidence, not the intention.
    """
    target = path or _path()
    db = _connect(path)
    try:
        totals = db.execute(
            "SELECT COUNT(*) AS rows,"
            " SUM(CASE WHEN bar_ts IS NOT NULL THEN 1 ELSE 0 END) AS bars,"
            " SUM(CASE WHEN cost_per_r IS NOT NULL THEN 1 ELSE 0 END) AS measured,"
            " MIN(bar_ts) AS oldest_bar, MAX(bar_ts) AS newest_bar,"
            " MAX(sampled_at) AS newest_sample,"
            " MAX(CASE WHEN spread_pct IS NOT NULL THEN sampled_at END) AS newest_measurement"
            " FROM feed_cost_samples").fetchone()
        by_frame = db.execute(
            "SELECT timeframe, COUNT(*) AS rows, COUNT(DISTINCT instrument) AS instruments,"
            " MIN(bar_ts) AS oldest_bar, MAX(bar_ts) AS newest_bar FROM feed_cost_samples"
            " GROUP BY timeframe ORDER BY timeframe").fetchall()
        by_account = db.execute(
            "SELECT account_mode, COUNT(*) AS rows, MAX(bar_ts) AS newest_bar"
            " FROM feed_cost_samples GROUP BY account_mode ORDER BY account_mode").fetchall()
        by_source = db.execute(
            "SELECT source, COUNT(*) AS rows FROM feed_cost_samples GROUP BY source"
            " ORDER BY source").fetchall()
    finally:
        db.close()
    try:
        size = int(target.stat().st_size)
    except OSError:
        size = 0
    return {
        "path": str(target),
        "bytes": size,
        "rows": int(totals["rows"] or 0),
        "bars": int(totals["bars"] or 0),
        "measured": int(totals["measured"] or 0),
        "oldest_bar_ts": int(totals["oldest_bar"] or 0),
        "newest_bar_ts": int(totals["newest_bar"] or 0),
        "newest_observed_at": int(totals["newest_sample"] or 0),
        # The last row that actually carried a quote, which is the recording's real pulse:
        # a backfill writes rows without one, so the write time alone would flatter it.
        "newest_measured_at": int(totals["newest_measurement"] or 0),
        "by_frame": {row["timeframe"]: {"rows": int(row["rows"]),
                                         "instruments": int(row["instruments"] or 0),
                                         "oldest_bar_ts": int(row["oldest_bar"] or 0),
                                         "newest_bar_ts": int(row["newest_bar"] or 0)}
                     for row in by_frame},
        "by_account": {row["account_mode"]: {"rows": int(row["rows"]),
                                            "newest_bar_ts": int(row["newest_bar"] or 0)}
                       for row in by_account},
        "by_source": {row["source"]: int(row["rows"]) for row in by_source},
    }


def prune(*, keep_days_by_frame: dict[str, int] | None = None,
          keep_days_for_backfill: int | None = 90,
          now: int | None = None, path: Path | None = None) -> dict[str, int]:
    """Drop what has stopped earning its space, and say how many rows went.

    Two different things age differently. A row the recorder took live carries the only
    measured spread history this project has and is kept. A backfilled bar is context that
    the broker will hand out again on request, so it is the first thing to let go, and a
    frame with an explicit keep-days is let go after that.
    """
    stamp = int(now if now is not None else time.time())
    removed = {"backfill": 0, "by_frame": 0}
    db = _connect(path)
    try:
        if keep_days_for_backfill is not None and keep_days_for_backfill >= 0:
            cutoff = stamp - int(keep_days_for_backfill) * 86400
            cursor = db.execute(
                "DELETE FROM feed_cost_samples WHERE source = 'backfill' AND bar_ts IS NOT NULL"
                " AND bar_ts < ?", (cutoff,))
            removed["backfill"] = int(cursor.rowcount or 0)
        for frame, days in (keep_days_by_frame or {}).items():
            if days is None or int(days) < 0:
                continue
            cutoff = stamp - int(days) * 86400
            cursor = db.execute(
                "DELETE FROM feed_cost_samples WHERE timeframe = ? AND bar_ts IS NOT NULL"
                " AND bar_ts < ?", (str(frame), cutoff))
            removed["by_frame"] += int(cursor.rowcount or 0)
    finally:
        db.close()
    return removed


def feed_profile(*, path: Path | None = None,
                 min_hours: int = MIN_SESSION_HOURS) -> dict[str, dict[str, Any]]:
    """Per instrument: the measured cost per R, and whether enough hours back it."""
    db = _connect(path)
    try:
        rows = [dict(row) for row in db.execute(
            "SELECT instrument, timeframe, utc_hour, cost_per_r, spread_pct FROM feed_cost_samples"
            " WHERE cost_per_r IS NOT NULL")]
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
            "SELECT instrument, timeframe, utc_hour, cost_per_r FROM feed_cost_samples"
            " WHERE cost_per_r IS NOT NULL")]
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


def round_trip_cost_pct(instrument: str, timeframe: str | None = None, *,
                        path: Path | None = None) -> dict[str, Any]:
    """The measured spread of one instrument, as a percent of its price.

    That spread is what a round trip pays in price terms: the entry crosses it once and the
    exit crosses it back, which is one spread either way. It is read from the app's own
    store rather than a published table, and the median is taken so a single wide hour
    cannot move a floor that a stop has to clear.

    A slot with no measurement returns a null cost and says so. A missing reading is not a
    cheap instrument: it is an instrument whose cost has not been measured yet, and a caller
    that needs a number has to treat it as absent rather than as zero.
    """
    name = str(instrument or "").strip().upper()
    frame = str(timeframe or "").strip()
    if not name:
        return {"instrument": "", "timeframe": frame, "cost_pct": None, "samples": 0,
                "session_hours": 0, "source": "absent", "reason": "instrument_required"}
    query = ("SELECT timeframe, utc_hour, spread_pct FROM feed_cost_samples"
             " WHERE instrument = ? AND spread_pct IS NOT NULL")
    params: list[Any] = [name]
    if frame:
        query += " AND timeframe = ?"
        params.append(frame)
    db = _connect(path)
    try:
        rows = [dict(row) for row in db.execute(query, params)]
    finally:
        db.close()
    values = [float(row["spread_pct"]) for row in rows
              if _number(row.get("spread_pct")) is not None]
    hours = sorted({int(row["utc_hour"]) for row in rows if row.get("utc_hour") is not None})
    median = _median(values)
    return {
        "instrument": name,
        "timeframe": frame or "all",
        "cost_pct": None if median is None else round(median, 6),
        "samples": len(values),
        "session_hours": len(hours),
        "source": "feed_cost_samples" if median is not None else "absent",
        "reason": "" if median is not None else "no_spread_measurement_for_slot",
    }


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
