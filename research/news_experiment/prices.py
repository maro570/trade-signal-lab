"""Price data for the news experiment: Dukascopy free minute candles, cached on disk.

Only bid candles are used. Minute candles are aggregated to the experiment timeframe with
UTC bar-close timestamps. Nothing here touches a broker account, a live journal, or the
running app.

Dukascopy serves one LZMA-compressed file per UTC day:
    https://datafeed.dukascopy.com/datafeed/{SYMBOL}/{YYYY}/{MM-1:02d}/{DD:02d}/BID_candles_min_1.bi5
Each decompressed record is 24 bytes: int32 seconds-into-day, then int32 open, close, low,
high, and float32 volume. Prices are stored as integers scaled by 10**digits.
"""
from __future__ import annotations

import datetime as dt
import json
import lzma
import os
import struct
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Iterable

BASE = "https://datafeed.dukascopy.com/datafeed"
RECORD = struct.Struct(">5if")

# symbol -> price digits (the scale Dukascopy stores integers at)
SYMBOLS: dict[str, int] = {
    "EURUSD": 5,
    "GBPUSD": 5,
    "USDJPY": 3,
    "AUDUSD": 5,
}

# Dukascopy stores the bid; the spread is applied later by the simulator, never here.
HEADERS = {"User-Agent": "trade-signal-lab research (news experiment)"}


def _day_url(symbol: str, day: dt.date) -> str:
    return f"{BASE}/{symbol}/{day.year:04d}/{day.month - 1:02d}/{day.day:02d}/BID_candles_min_1.bi5"


def decode_day(payload: bytes, day: dt.date, digits: int) -> list[tuple[dt.datetime, float, float, float, float, float]]:
    """Decode one daily file into minute rows (UTC, naive timestamps)."""
    if not payload:
        return []
    try:
        raw = lzma.decompress(payload)
    except lzma.LZMAError:
        return []
    scale = float(10 ** digits)
    rows = []
    midnight = dt.datetime(day.year, day.month, day.day)
    for offset in range(0, len(raw) - RECORD.size + 1, RECORD.size):
        seconds, o, c, low, high, volume = RECORD.unpack_from(raw, offset)
        if not (0 <= seconds < 86400):
            continue
        rows.append((
            midnight + dt.timedelta(seconds=seconds),
            o / scale, c / scale, low / scale, high / scale, float(volume),
        ))
    return rows


def fetch_day(symbol: str, day: dt.date, retries: int = 6, timeout: int = 30) -> list[tuple]:
    """One day of minute candles. A missing day (weekend/holiday) is empty, not an error.

    Dukascopy answers 503 when it is being hit too hard, so a throttled request backs off
    and retries instead of dropping the day: a silently missing day would become a hole in
    the price series that the rule engine then reads as a gap.
    """
    url = _day_url(symbol, day)
    for attempt in range(retries):
        try:
            request = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = response.read()
            return decode_day(payload, day, SYMBOLS[symbol])
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 403):
                return []
            if exc.code not in (429, 503) or attempt == retries - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == retries - 1:
                raise
        time.sleep(2.0 * (attempt + 1))
    return []


def _days(start: dt.date, end: dt.date) -> Iterable[dt.date]:
    cursor = start
    while cursor <= end:
        yield cursor
        cursor += dt.timedelta(days=1)


def fetch_symbol(symbol: str, start: dt.date, end: dt.date, cache_dir: str,
                 workers: int = 2) -> list[str]:
    """Fetch and cache one symbol's minute candles, one file per calendar year.

    Per-year files make the fetch resumable: Dukascopy throttles a burst of requests with
    503s, so a long fetch is run in chunks and a year already on disk is never requested
    again. Returns the list of cache paths in date order.
    """
    os.makedirs(cache_dir, exist_ok=True)
    paths = []
    for year in range(start.year, end.year + 1):
        first = max(start, dt.date(year, 1, 1))
        last = min(end, dt.date(year, 12, 31))
        path = os.path.join(cache_dir, f"{symbol}_{year}_min1.csv")
        paths.append(path)
        if os.path.exists(path) and os.path.getsize(path) > 0:
            continue
        days = list(_days(first, last))
        rows: list[tuple] = []
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for day_rows in pool.map(lambda d: fetch_day(symbol, d), days):
                rows.extend(day_rows)
        rows.sort(key=lambda r: r[0])
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write("timestamp,open,close,low,high,volume\n")
            for stamp, o, c, low, high, volume in rows:
                handle.write(f"{stamp:%Y-%m-%dT%H:%M:%S},{o:.6f},{c:.6f},{low:.6f},{high:.6f},{volume:.4f}\n")
        os.replace(tmp, path)
    return paths


def aggregate(path: str, timeframe_minutes: int = 60) -> list[dict]:
    """Aggregate cached minute candles into fixed-width bars, stamped at bar close (UTC)."""
    bars: list[dict] = []
    current_bucket = None
    bar = None
    with open(path, encoding="utf-8") as handle:
        next(handle)
        for line in handle:
            stamp_text, o, c, low, high, volume = line.rstrip("\n").split(",")
            stamp = dt.datetime.strptime(stamp_text, "%Y-%m-%dT%H:%M:%S")
            bucket = stamp.replace(minute=0, second=0, microsecond=0)
            bucket = bucket - dt.timedelta(minutes=bucket.minute % timeframe_minutes)
            if bucket != current_bucket:
                if bar is not None:
                    bars.append(bar)
                current_bucket = bucket
                bar = {
                    "timestamp": int((bucket + dt.timedelta(minutes=timeframe_minutes) - dt.timedelta(seconds=1)).replace(tzinfo=dt.timezone.utc).timestamp()) + 1,
                    "open": float(o), "high": float(high), "low": float(low),
                    "close": float(c), "volume": float(volume),
                    "start": bucket.replace(tzinfo=dt.timezone.utc).isoformat(),
                }
            else:
                bar["high"] = max(bar["high"], float(high))
                bar["low"] = min(bar["low"], float(low))
                bar["close"] = float(c)
                bar["volume"] += float(volume)
    if bar is not None:
        bars.append(bar)
    return bars


# --- hourly candles ---------------------------------------------------------------
# The per-day minute files above are the fallback. Dukascopy also serves 30,000 hourly
# candles in one JSON response, which is the same bid data at the resolution this
# experiment trades, without the request burst that gets the minute endpoint throttled.

HOURLY_ENDPOINT = ("https://freeserv.dukascopy.com/2.0/index.php?path=chart%2Fjson3"
                   "&instrument={instrument}&offer_side=B&interval=1HOUR&splits=false"
                   "&stocks=false&time_direction=P&timestamp={timestamp}&jsonp=_callbacks____")


def _hourly_url(symbol: str, moment_ms: int) -> str:
    instrument = f"{symbol[:3]}%2F{symbol[3:]}"
    return HOURLY_ENDPOINT.format(instrument=instrument, timestamp=moment_ms)


def _parse_hourly(text: str) -> list[list[float]]:
    body = text[text.index("(") + 1:text.rindex(")")]
    rows = json.loads(body)
    if not isinstance(rows, list):
        return []
    return rows


def fetch_hourly(symbol: str, start: dt.date, end: dt.date, cache_dir: str) -> str:
    """One request per symbol: hourly bid candles for the whole range, cached as CSV."""
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, f"{symbol}_1h.csv")
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return path
    moment = int(dt.datetime(end.year, end.month, end.day, tzinfo=dt.timezone.utc).timestamp() * 1000)
    url = _hourly_url(symbol, moment)
    for attempt in range(5):
        try:
            request = urllib.request.Request(url, headers={**HEADERS, "Referer": "https://www.dukascopy.com/"})
            with urllib.request.urlopen(request, timeout=60) as response:
                text = response.read().decode("utf-8", "replace")
            break
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == 4:
                raise
            time.sleep(3.0 * (attempt + 1))
    rows = _parse_hourly(text)
    first = dt.datetime(start.year, start.month, start.day, tzinfo=dt.timezone.utc).timestamp() * 1000
    # one response holds 30,000 bars; page further back when the range needs it
    for _ in range(3):
        oldest = min(row[0] for row in rows) if rows else None
        if oldest is None or oldest <= first:
            break
        url = _hourly_url(symbol, int(oldest) - 1)
        try:
            request = urllib.request.Request(url, headers={**HEADERS, "Referer": "https://www.dukascopy.com/"})
            with urllib.request.urlopen(request, timeout=60) as response:
                rows.extend(_parse_hourly(response.read().decode("utf-8", "replace")))
        except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError):
            break
    last = moment
    kept = [row for row in rows if first <= row[0] <= last]
    kept.sort(key=lambda row: row[0])
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write("timestamp,open,high,low,close,volume\n")
        for stamp, o, h, low, c, volume in kept:
            moment_dt = dt.datetime.fromtimestamp(stamp / 1000, tz=dt.timezone.utc)
            handle.write(f"{moment_dt:%Y-%m-%dT%H:%M:%S},{o:.6f},{h:.6f},{low:.6f},{c:.6f},{volume:.4f}\n")
    os.replace(tmp, path)
    return path


def load_hourly(path: str) -> list[dict]:
    """Read a cached hourly CSV into the bar shape the rule engine and simulator use."""
    bars: list[dict] = []
    with open(path, encoding="utf-8") as handle:
        next(handle)
        for line in handle:
            stamp_text, o, h, low, c, volume = line.rstrip("\n").split(",")
            stamp = dt.datetime.strptime(stamp_text, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc)
            bars.append({
                "timestamp": int(stamp.timestamp()),
                "start": stamp.isoformat(),
                "open": float(o), "high": float(h), "low": float(low),
                "close": float(c), "volume": float(volume),
            })
    return bars
