"""Bars in, bars out.

Public OHLCV is loaded from the exchange's own CSV export and aggregated into
coarser frames with the same rule `backend/candle_resample.py` uses: a bucket is
emitted only when it holds a full set of source bars, and the number of buckets
dropped for being incomplete travels with the result. Dropping beats passing off
a short bucket as a full bar, and the count keeps the loss visible.

A bar is a plain dict::

    {"timestamp": int, "open": float, "high": float, "low": float,
     "close": float, "volume": float}

`timestamp` is the bar's opening time in integer epoch seconds, which is what
`backend/strategy_engine.py` and `backend/historical_validation.py` expect.
"""
from __future__ import annotations

import csv
import glob
import os

# Binance's own CSV export columns, in order. Only the first seven are read.
_BINANCE_COLUMNS = (
    "open_time", "open", "high", "low", "close", "volume", "close_time",
)


def read_binance_csv(path):
    """Read one Binance kline CSV into bars, in file order."""
    bars = []
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        for row in reader:
            if not row or len(row) < 7:
                continue
            try:
                open_time = int(float(row[0]))
            except ValueError:
                continue  # header row
            # Binance's export has used seconds, milliseconds and microseconds
            # for this column over the years; normalise to seconds.
            while open_time > 10 ** 11:
                open_time //= 1000
            bars.append({
                "timestamp": open_time,
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]),
            })
    bars.sort(key=lambda bar: bar["timestamp"])
    return _dedupe(bars)


def _dedupe(bars):
    out = []
    for bar in bars:
        if out and bar["timestamp"] <= out[-1]["timestamp"]:
            continue
        out.append(bar)
    return out


def load_symbol(directory, symbol):
    """Every monthly CSV for one symbol in `directory`, concatenated and sorted."""
    pattern = os.path.join(directory, "%s-1m-*.csv" % symbol)
    bars = []
    for path in sorted(glob.glob(pattern)):
        bars.extend(read_binance_csv(path))
    bars.sort(key=lambda bar: bar["timestamp"])
    return _dedupe(bars)


def resample(bars, factor):
    """Aggregate `factor` consecutive source bars into one, causally.

    Returns ``(bars_out, dropped)``. A bucket whose source count is not exactly
    `factor` is dropped, never emitted short.
    """
    if factor < 1:
        raise ValueError("resample_factor_must_be_positive")
    if factor == 1:
        return list(bars), 0
    step = factor * _source_seconds(bars)
    buckets = {}
    for bar in bars:
        buckets.setdefault(bar["timestamp"] - bar["timestamp"] % step, []).append(bar)
    out = []
    dropped = 0
    for start in sorted(buckets):
        group = buckets[start]
        if len(group) != factor:
            dropped += 1
            continue
        volumes = [bar.get("volume") for bar in group]
        bar = {
            "timestamp": start,
            "open": group[0]["open"],
            "high": max(item["high"] for item in group),
            "low": min(item["low"] for item in group),
            "close": group[-1]["close"],
        }
        if all(volume is not None for volume in volumes):
            bar["volume"] = float(sum(float(volume) for volume in volumes))
        out.append(bar)
    return out, dropped


def _source_seconds(bars):
    if len(bars) < 2:
        return 60
    deltas = [b["timestamp"] - a["timestamp"] for a, b in zip(bars, bars[1:])]
    positive = sorted(delta for delta in deltas if delta > 0)
    return positive[len(positive) // 2] if positive else 60


def resample_to(bars, target_seconds):
    """Resample a 1m series to `target_seconds` (300, 900, 3600)."""
    source = _source_seconds(bars)
    if target_seconds % source:
        raise ValueError("resample_target_not_a_multiple_of_source")
    return resample(bars, target_seconds // source)


def slice_by_timestamp(bars, start=None, end=None):
    return [
        bar for bar in bars
        if (start is None or bar["timestamp"] >= start)
        and (end is None or bar["timestamp"] < end)
    ]


def read_yahoo_json(path):
    """Read a Yahoo chart JSON payload into bars.

    Yahoo is a free public source for FX, which has no exchange CSV. Its volume
    field is empty for currency pairs, so `volume` comes back as 0.0 and any
    factor that needs volume is meaningless on these bars - stated rather than
    silently computed from zeros.
    """
    import json
    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle)
    result = payload["chart"]["result"][0]
    quote = result["indicators"]["quote"][0]
    bars = []
    for position, stamp in enumerate(result["timestamp"]):
        values = [quote[key][position] for key in ("open", "high", "low", "close")]
        if any(value is None for value in values):
            continue
        volume = quote.get("volume", [None] * len(result["timestamp"]))[position]
        bars.append({
            "timestamp": int(stamp),
            "open": float(values[0]),
            "high": float(values[1]),
            "low": float(values[2]),
            "close": float(values[3]),
            "volume": float(volume or 0.0),
        })
    bars.sort(key=lambda bar: bar["timestamp"])
    return _dedupe(bars)
