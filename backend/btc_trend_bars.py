"""Daily closes for the BTCUSD trend journal: seeded once, extended by the broker's own bars.

The journal reads a rule that needs 312 daily closes. The broker's candle API serves hourly
bars and only the history the account still holds - roughly 999 bars, about six weeks - so a
daily series has to come from two places and say which is which:

* **The broker, going forward.** Every cycle takes the hourly bars the API will give, keeps the
  last close of each completed UTC day, and stores it with source `exness:H1`. This is the
  series the journal actually trades on, and it becomes the whole of it once 312 days have
  accumulated.
* **A free public daily series, once, for the warm-up.** Until the broker series is long
  enough, the earlier days are seeded from Yahoo's `BTC-USD` daily closes and stored with
  source `yahoo:BTC-USD`. A seed is labelled so a reader can tell which closes the rule was
  reading, and the seed only decides the *direction* of the first few reads; the spread and
  swap the journal exists to measure are measured from the account either way.

Nothing here decides anything. It stores bars and returns them in ascending order.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import urllib.request
from pathlib import Path
from typing import Any, Iterable

INSTRUMENT = "BTCUSD"
SOURCE_FRAME = "H1"
YAHOO_SYMBOL = "BTC-USD"
DAY = 86400
MIN_BARS = 312
SEED_EXTRA = 40
YAHOO_RANGE = "20y"

SCHEMA = """
CREATE TABLE IF NOT EXISTS btc_trend_daily_bars (
    bar INTEGER PRIMARY KEY,
    close REAL NOT NULL,
    source TEXT NOT NULL,
    recorded_at INTEGER NOT NULL
);
"""


def _data_dir() -> Path:
    return Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))


def _path() -> Path:
    return _data_dir() / "btc_trend_bars.sqlite3"


def _connect(path: Path | None = None) -> sqlite3.Connection:
    target = path or _path()
    target.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(target, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    return db


def _store(rows: Iterable[tuple[int, float]], source: str, *, path: Path | None = None,
           now: int | None = None) -> int:
    """Store daily closes, never overwriting a day that is already held.

    The first source to see a day keeps it. A broker close and a seed close for the same day
    are the same day, and rewriting one with the other would make the series move under a
    decision that was already taken.
    """
    stamp = int(now if now is not None else time.time())
    stored = 0
    db = _connect(path)
    try:
        for bar, close in rows:
            try:
                bar, close = int(bar), float(close)
            except (TypeError, ValueError):
                continue
            if bar <= 0 or not (close > 0):
                continue
            cursor = db.execute(
                "INSERT OR IGNORE INTO btc_trend_daily_bars (bar, close, source, recorded_at)"
                " VALUES (?,?,?,?)", (bar, close, str(source), stamp))
            stored += cursor.rowcount or 0
    finally:
        db.close()
    return stored


def daily_bars(*, path: Path | None = None) -> list[tuple[int, float]]:
    """Every stored daily close, oldest first."""
    db = _connect(path)
    try:
        rows = db.execute("SELECT bar, close FROM btc_trend_daily_bars ORDER BY bar").fetchall()
    finally:
        db.close()
    return [(int(row["bar"]), float(row["close"])) for row in rows]


def sources(*, path: Path | None = None) -> dict[str, int]:
    db = _connect(path)
    try:
        rows = db.execute("SELECT source, COUNT(*) AS n FROM btc_trend_daily_bars"
                          " GROUP BY source").fetchall()
    finally:
        db.close()
    return {str(row["source"]): int(row["n"]) for row in rows}


def resample_daily(hourly: Iterable[tuple[int, float]], *, now: int | None = None
                   ) -> list[tuple[int, float]]:
    """One close per completed UTC day: the day's last hourly close.

    A day whose last hour has not closed yet is left out. A half-day counted as a day would
    put a partial close into a rule that reads weekly closes.
    """
    stamp_now = int(now if now is not None else time.time())
    by_day: dict[int, tuple[int, float]] = {}
    for item in hourly:
        try:
            bar, close = int(item[0]), float(item[1])
        except (TypeError, ValueError, IndexError):
            continue
        if bar <= 0 or not (close > 0):
            continue
        day = bar - bar % DAY
        if day + DAY > stamp_now:
            continue
        previous = by_day.get(day)
        if previous is None or bar >= previous[0]:
            by_day[day] = (bar, close)
    return [(day, by_day[day][1]) for day in sorted(by_day)]


def _candle_rows(payload: Any) -> list[tuple[int, float]]:
    """(epoch, close) from whatever the client returned: dicts or candle objects."""
    rows: list[tuple[int, float]] = []
    candles = payload.get("candles") if isinstance(payload, dict) else payload
    for candle in candles or []:
        if isinstance(candle, dict):
            stamp, close = candle.get("timestamp"), candle.get("close")
        else:
            stamp, close = getattr(candle, "timestamp", None), getattr(candle, "close", None)
        try:
            rows.append((int(stamp), float(close)))
        except (TypeError, ValueError):
            continue
    return rows


def fetch_hourly(client, *, days: int = 45, count: int = 999, now: int | None = None
                 ) -> list[tuple[int, float]]:
    """The hourly bars the broker will give for the last `days`, as (epoch, close)."""
    stamp_now = int(now if now is not None else time.time())
    start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stamp_now - days * DAY))
    payload = client.read_candles(INSTRUMENT, SOURCE_FRAME, start, int(count), "bid")
    return _candle_rows(payload)


def update_from_broker(client, *, path: Path | None = None, days: int = 45, count: int = 999,
                       now: int | None = None) -> dict[str, Any]:
    """Take the broker's hourly bars, keep their daily closes, and say what was added."""
    stamp_now = int(now if now is not None else time.time())
    hourly = fetch_hourly(client, days=days, count=count, now=stamp_now)
    daily = resample_daily(hourly, now=stamp_now)
    stored = _store(daily, "exness:H1", path=path, now=stamp_now)
    return {"hourly_bars": len(hourly), "days_seen": len(daily), "days_stored": stored,
            "source": "exness:H1"}


def seed_from_yahoo(*, path: Path | None = None, need: int = MIN_BARS + SEED_EXTRA,
                    timeout: float = 60.0, now: int | None = None) -> dict[str, Any]:
    """Fill the warm-up from a free public daily series, labelled as a seed."""
    stamp_now = int(now if now is not None else time.time())
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{YAHOO_SYMBOL}"
           f"?interval=1d&range={YAHOO_RANGE}&includePrePost=false")
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    payload = json.loads(urllib.request.urlopen(request, timeout=timeout).read())
    result = payload["chart"]["result"][0]
    stamps = result["timestamp"]
    closes = result["indicators"]["quote"][0]["close"]
    rows = [(int(stamp), float(close)) for stamp, close in zip(stamps, closes)
            if close is not None and stamp is not None]
    daily = [(stamp - stamp % DAY, close) for stamp, close in rows if stamp - stamp % DAY + DAY <= stamp_now]
    stored = _store(daily[-need:], "yahoo:" + YAHOO_SYMBOL, path=path, now=stamp_now)
    return {"series_days": len(daily), "days_stored": stored, "source": "yahoo:" + YAHOO_SYMBOL}


def ensure(client, *, path: Path | None = None, need: int = MIN_BARS,
           now: int | None = None, seed: bool = True) -> dict[str, Any]:
    """Make sure there are enough daily closes, then extend them with the broker's own bars.

    The seed runs only while the series is short, so it happens once, and only when the caller
    asks for it: the trading cycle passes `seed=False`, because a cycle that reached out to a
    public series on every start would be doing network work on the trading path. The backfill
    endpoint does the seeding once. The broker update costs one candle request.
    """
    stamp_now = int(now if now is not None else time.time())
    held = daily_bars(path=path)
    seeded = None
    if seed and len(held) < need:
        try:
            seeded = seed_from_yahoo(path=path, need=need + SEED_EXTRA, now=stamp_now)
        except Exception as error:  # noqa: BLE001 - a missing seed is reported, not fatal
            seeded = {"error": type(error).__name__}
    try:
        updated = update_from_broker(client, path=path, now=stamp_now)
    except Exception as error:  # noqa: BLE001 - the caller decides what a failed fetch means
        updated = {"error": type(error).__name__}
    held = daily_bars(path=path)
    return {"bars": len(held), "sources": sources(path=path), "seed": seeded, "broker": updated,
            "enough": len(held) >= need, "newest_bar": held[-1][0] if held else None}
