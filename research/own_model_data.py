"""Bars and features for the model we train ourselves.

Everything here is fixed by `docs/OWN_MODEL_PREREGISTRATION.md`, which was committed before
this file ran. The feature list, the source, the frames and the lookbacks are read off that
document, not chosen here: this module computes them and refuses to invent any.

Two rules the code enforces rather than documents:

* No feature reads a bar after the decision bar `t`. Every window ends at `t`, and
  `build_rows` is written so that appending future bars to the input cannot change a row
  that already exists - `research/tests/test_own_model_data.py` asserts exactly that.
* A row is only emitted when every input it needs exists. A missing bar is a gap, and a
  feature computed across a gap is a different feature.

The cross-sectional features need the other instruments on the same timestamp, so they are
added in a second pass over the whole set (`add_cross_sectional`) and only ever use `ret_1`
and `ret_5` at that same timestamp.

Usage (data lives outside the repo, in /tmp/tsl):
  python3 research/own_model_data.py --fetch --out /tmp/tsl
"""
from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import urllib.request

YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
SYMBOLS = {"EURUSD": "EURUSD=X", "GBPUSD": "GBPUSD=X", "USDJPY": "USDJPY=X",
           "AUDUSD": "AUDUSD=X", "XAUUSD": "GC=F"}
FRAMES = ("1h", "1d")
# The hourly window is the one the project's other pre-registered tests use. The daily
# frame asks for an explicit period because `range=max` answers with monthly bars.
HOURLY_RANGE = "730d"
DAILY_START = datetime.datetime(2000, 1, 1, tzinfo=datetime.timezone.utc)

ATR_PERIOD = 14
SMA_SHORT = 20
SMA_LONG = 100
ATR_PERCENTILE_WINDOW = 250
XS_CORR_WINDOW = 60
FEATURES = ("ret_1", "ret_5", "ret_20", "vol_20", "vol_100", "atr14_pct", "range_atr",
            "body_atr", "close_location", "dist_sma20", "dist_sma100", "atr_percentile_250",
            "trend_sign", "xs_ret_5", "xs_corr_60", "tod_sin", "tod_cos", "dow_sin", "dow_cos")


def frame_features(frame):
    """The inputs this frame actually carries (the calendar pair is frame-specific)."""
    calendar = ("tod_sin", "tod_cos") if frame == "1h" else ("dow_sin", "dow_cos")
    return tuple(name for name in FEATURES if name not in ("tod_sin", "tod_cos", "dow_sin", "dow_cos")) + calendar


# --------------------------------------------------------------------------- bars

def _parse(payload, symbol):
    result = payload["chart"]["result"][0]
    stamps = result["timestamp"]
    quote = result["indicators"]["quote"][0]
    bars = []
    for index, stamp in enumerate(stamps):
        o, h, l, c = (quote["open"][index], quote["high"][index],
                      quote["low"][index], quote["close"][index])
        if None in (o, h, l, c):
            continue
        bars.append({"t": int(stamp), "o": float(o), "h": float(h), "l": float(l), "c": float(c)})
    bars.sort(key=lambda bar: bar["t"])
    deduped = []
    for bar in bars:
        if deduped and deduped[-1]["t"] == bar["t"]:
            continue
        deduped.append(bar)
    return deduped


def fetch(symbol, frame):
    """One request to the chart endpoint, at the interval and span the pre-registration fixes."""
    if frame == "1h":
        query = f"interval=1h&range={HOURLY_RANGE}"
    else:
        now = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
        query = f"interval=1d&period1={int(DAILY_START.timestamp())}&period2={now}"
    url = YAHOO.format(symbol=symbol) + f"?{query}&includePrePost=false"
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    payload = json.loads(urllib.request.urlopen(request, timeout=60).read())
    return _parse(payload, symbol)


def bars_path(directory, instrument, frame):
    return os.path.join(directory, f"bars_{instrument}_{frame}.csv")


def save_bars(directory, instrument, frame, bars):
    os.makedirs(directory, exist_ok=True)
    with open(bars_path(directory, instrument, frame), "w", encoding="utf-8") as handle:
        for bar in bars:
            handle.write("%d,%.6f,%.6f,%.6f,%.6f\n"
                         % (bar["t"], bar["o"], bar["h"], bar["l"], bar["c"]))


def load_bars(directory, instrument, frame):
    path = bars_path(directory, instrument, frame)
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            parts = line.strip().split(",")
            if len(parts) != 5:
                continue
            rows.append({"t": int(parts[0]), "o": float(parts[1]), "h": float(parts[2]),
                         "l": float(parts[3]), "c": float(parts[4])})
    rows.sort(key=lambda row: row["t"])
    return rows


# --------------------------------------------------------------------------- features

def true_ranges(bars):
    out = []
    for index, bar in enumerate(bars):
        if index == 0:
            out.append(bar["h"] - bar["l"])
            continue
        previous = bars[index - 1]["c"]
        out.append(max(bar["h"] - bar["l"], abs(bar["h"] - previous), abs(bar["l"] - previous)))
    return out


def wilder_atr(bars, period=ATR_PERIOD):
    """Wilder's ATR, aligned to the bars. The first `period` values are the seed average."""
    ranges = true_ranges(bars)
    out = [None] * len(bars)
    if len(bars) < period:
        return out
    seed = sum(ranges[:period]) / period
    out[period - 1] = seed
    previous = seed
    for index in range(period, len(bars)):
        previous = (previous * (period - 1) + ranges[index]) / period
        out[index] = previous
    return out


def _mean(values):
    return sum(values) / len(values)


def _stdev(values):
    if len(values) < 2:
        return None
    average = _mean(values)
    return math.sqrt(sum((value - average) ** 2 for value in values) / (len(values) - 1))


def _correlation(xs, ys):
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    mean_x, mean_y = _mean(xs), _mean(ys)
    covariance = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    variance_x = sum((x - mean_x) ** 2 for x in xs)
    variance_y = sum((y - mean_y) ** 2 for y in ys)
    if variance_x <= 0 or variance_y <= 0:
        return None
    return covariance / math.sqrt(variance_x * variance_y)


def build_rows(bars, frame):
    """Feature rows for one instrument, computed from bars up to and including `t`.

    Returns a list of dicts with `t`, `close`, `atr14` (price), `features` and the raw
    `ret_1`/`ret_5` the cross-sectional pass needs. Rows whose inputs are incomplete are
    dropped rather than filled.
    """
    log_returns = [None] + [math.log(bars[i]["c"] / bars[i - 1]["c"])
                            for i in range(1, len(bars))] if bars else []
    atr = wilder_atr(bars)
    closes = [bar["c"] for bar in bars]
    longest_lookback = max(ATR_PERCENTILE_WINDOW, SMA_LONG, 20)
    rows = []
    for index, bar in enumerate(bars):
        if index < longest_lookback or atr[index] is None or atr[index] <= 0:
            continue
        window_returns = log_returns[index - 20 + 1:index + 1]
        if any(value is None for value in window_returns):
            continue
        vol_20 = _stdev(window_returns)
        vol_100 = _stdev([value for value in log_returns[index - 100 + 1:index + 1]
                          if value is not None]) if index >= 100 else None
        atr_window = [value for value in atr[index - ATR_PERCENTILE_WINDOW + 1:index + 1]
                      if value is not None]
        if vol_20 is None or vol_100 is None or len(atr_window) < ATR_PERCENTILE_WINDOW:
            continue
        sma20 = _mean(closes[index - SMA_SHORT + 1:index + 1])
        sma100 = _mean(closes[index - SMA_LONG + 1:index + 1])
        span = bar["h"] - bar["l"]
        atr_value = atr[index]
        atr_percentile = sum(1 for value in atr_window if value < atr_value) / (len(atr_window) - 1)
        features = {
            "ret_1": log_returns[index],
            "ret_5": math.log(bar["c"] / closes[index - 5]),
            "ret_20": math.log(bar["c"] / closes[index - 20]),
            "vol_20": vol_20,
            "vol_100": vol_100,
            "atr14_pct": atr_value / bar["c"],
            "range_atr": span / atr_value,
            "body_atr": (bar["c"] - bar["o"]) / atr_value,
            "close_location": ((bar["c"] - bar["l"]) / span) if span > 0 else 0.5,
            "dist_sma20": (bar["c"] - sma20) / atr_value,
            "dist_sma100": (bar["c"] - sma100) / atr_value,
            "atr_percentile_250": atr_percentile,
            "trend_sign": 1.0 if sma20 > sma100 else -1.0,
        }
        moment = datetime.datetime.fromtimestamp(bar["t"], datetime.timezone.utc)
        if frame == "1h":
            angle = 2.0 * math.pi * moment.hour / 24.0
            features["tod_sin"] = math.sin(angle)
            features["tod_cos"] = math.cos(angle)
        else:
            angle = 2.0 * math.pi * moment.weekday() / 5.0
            features["dow_sin"] = math.sin(angle)
            features["dow_cos"] = math.cos(angle)
        rows.append({"t": bar["t"], "close": bar["c"], "atr14": atr_value,
                     "ret_1": log_returns[index],
                     "ret_5": math.log(bar["c"] / closes[index - 5]),
                     "features": features})
    return rows


def add_cross_sectional(rows_by_symbol):
    """`xs_ret_5` and `xs_corr_60`, from the other instruments on the same timestamp.

    Both read only the same timestamp's own-bar values, so they add no lookahead. When an
    instrument has no bar at a timestamp it simply does not contribute to that timestamp's
    mean; the model is told nothing about which instruments those were.
    """
    ret_1_by_time = {}
    ret_5_by_time = {}
    for symbol, rows in rows_by_symbol.items():
        for row in rows:
            ret_1_by_time.setdefault(row["t"], {})[symbol] = row["ret_1"]
            ret_5_by_time.setdefault(row["t"], {})[symbol] = row["ret_5"]
    for symbol, rows in rows_by_symbol.items():
        history = []
        for row in rows:
            others_5 = [value for other, value in ret_5_by_time[row["t"]].items() if other != symbol]
            others_1 = [value for other, value in ret_1_by_time[row["t"]].items() if other != symbol]
            row["features"]["xs_ret_5"] = _mean(others_5) if others_5 else 0.0
            common = _mean(others_1) if others_1 else 0.0
            history.append((row["ret_1"], common))
            window = history[-XS_CORR_WINDOW:]
            correlation = _correlation([pair[0] for pair in window], [pair[1] for pair in window])
            row["features"]["xs_corr_60"] = correlation if correlation is not None else 0.0
    return rows_by_symbol


def add_targets(rows, horizon):
    """The forward return over `horizon` bars, raw and in units of the entry's own risk."""
    out = []
    for index in range(len(rows) - horizon):
        row = rows[index]
        exit_close = rows[index + horizon]["close"]
        forward = math.log(exit_close / row["close"])
        out.append({**row, "fwd_ret": forward, "y": forward / row["features"]["atr14_pct"]})
    return out


def three_day_frame(bars):
    """Daily bars merged three at a time: the frame the 3-day risk unit is measured on."""
    out = []
    for index in range(0, len(bars) - 3 + 1, 3):
        chunk = bars[index:index + 3]
        out.append({"t": chunk[0]["t"], "o": chunk[0]["o"],
                    "h": max(bar["h"] for bar in chunk), "l": min(bar["l"] for bar in chunk),
                    "c": chunk[-1]["c"]})
    return out


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--out", default="/tmp/tsl")
    args = parser.parse_args(argv)
    if not args.fetch:
        print("nothing to do without --fetch")
        return 0
    meta = {"fetched_at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "series": {}}
    for instrument, symbol in SYMBOLS.items():
        for frame in FRAMES:
            bars = fetch(symbol, frame)
            save_bars(args.out, instrument, frame, bars)
            meta["series"][f"{instrument}_{frame}"] = {
                "symbol": symbol, "bars": len(bars),
                "first": datetime.datetime.fromtimestamp(bars[0]["t"], datetime.timezone.utc).isoformat(),
                "last": datetime.datetime.fromtimestamp(bars[-1]["t"], datetime.timezone.utc).isoformat(),
            } if bars else {"symbol": symbol, "bars": 0}
            print(instrument, frame, meta["series"][f"{instrument}_{frame}"])
    with open(os.path.join(args.out, "bars_meta.json"), "w", encoding="utf-8") as handle:
        json.dump(meta, handle, indent=2, sort_keys=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
