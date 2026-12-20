"""Dukascopy-derived bid/ask bars from EV Trading Labs, and the spread they carry.

`docs/OWN_MODEL_V4_PREREGISTRATION.md` fixes what is pulled: the free historical years of the
H1 and D1 files, five instruments, one provider, no account. This module downloads them,
builds one series per instrument, checks the D1 files against an aggregation of H1, and reports
the spread per instrument and per hour of day.

The spread is the point. Every earlier dataset in this project carried a single price, so every
net R it reported rested on an assumed spread. Here each bar carries a bid and an ask, and the
difference at the entry bar is the cost that was actually on offer.

Usage:
  python3 research/own_model_v4_data.py --fetch --data /tmp/evt --out /tmp/evt/spread.json
"""
from __future__ import annotations

import argparse
import datetime
import gzip
import json
import os
import statistics
import sys
import urllib.request

URL = "https://evtradelabs.com/api/simulator/data/{symbol}/{frame}/{year}.json.gz"
INSTRUMENTS = ("EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "XAUUSD")
FRAMES = ("H1", "D1")
YEARS = tuple(range(2003, 2026))


def fetch_year(symbol, frame, year):
    """One year's file, or None when the provider has no file for it (404)."""
    url = URL.format(symbol=symbol, frame=frame, year=year)
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        raw = urllib.request.urlopen(request, timeout=40).read()
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise
    return json.loads(gzip.decompress(raw).decode("utf-8"))


def bar_path(directory, symbol, frame):
    return os.path.join(directory, f"{symbol}_{frame}.json")


def load_bars(directory, symbol, frame):
    path = bar_path(directory, symbol, frame)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def save_bars(directory, symbol, frame, bars):
    os.makedirs(directory, exist_ok=True)
    with open(bar_path(directory, symbol, frame), "w", encoding="utf-8") as handle:
        json.dump(bars, handle)


def fetch_all(directory, instruments=INSTRUMENTS):
    """Every free year of every frame, deduplicated and ordered, with the span recorded."""
    report = {}
    for symbol in instruments:
        for frame in FRAMES:
            existing = load_bars(directory, symbol, frame)
            if existing:
                report[f"{symbol}_{frame}"] = _span(existing)
                continue
            merged = []
            first_year = None
            last_year = None
            for year in YEARS:
                payload = fetch_year(symbol, frame, year)
                if payload is None:
                    continue
                first_year = first_year or year
                last_year = year
                merged.extend(payload)
            seen = set()
            clean = []
            for row in sorted(merged, key=lambda item: int(item["ts"])):
                stamp = int(row["ts"])
                if stamp in seen:
                    continue
                seen.add(stamp)
                clean.append({"t": stamp, "bo": float(row["o"]), "bh": float(row["h"]),
                              "bl": float(row["l"]), "bc": float(row["c"]),
                              "ao": float(row["ao"]), "ah": float(row["ah"]),
                              "al": float(row["al"]), "ac": float(row["ac"]),
                              "v": float(row.get("v") or 0.0)})
            save_bars(directory, symbol, frame, clean)
            report[f"{symbol}_{frame}"] = {**_span(clean), "first_year": first_year,
                                           "last_year": last_year}
            print(symbol, frame, report[f"{symbol}_{frame}"], flush=True)
    return report


def _span(bars):
    if not bars:
        return {"bars": 0}
    return {"bars": len(bars), "first": _iso(bars[0]["t"]), "last": _iso(bars[-1]["t"])}


def _iso(stamp):
    return datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")


def spread_series(bars):
    """Spread in price and in basis points of the mid, per bar."""
    out = []
    for bar in bars:
        mid = (bar["bc"] + bar["ac"]) / 2.0
        if mid <= 0:
            continue
        out.append({"t": bar["t"], "spread": bar["ac"] - bar["bc"],
                    "spread_bp": (bar["ac"] - bar["bc"]) / mid * 10000.0})
    return out


def spread_by_hour(bars):
    """Median, 10th and 90th percentile spread by UTC hour, and the cheapest hour."""
    buckets = {}
    for row in spread_series(bars):
        hour = datetime.datetime.fromtimestamp(row["t"], datetime.timezone.utc).hour
        buckets.setdefault(hour, []).append(row["spread_bp"])
    table = {}
    for hour in sorted(buckets):
        values = sorted(buckets[hour])
        table[str(hour)] = {
            "n": len(values),
            "median_bp": round(statistics.median(values), 3),
            "p10_bp": round(values[int(0.10 * (len(values) - 1))], 3),
            "p90_bp": round(values[int(0.90 * (len(values) - 1))], 3),
        }
    best = min(table, key=lambda hour: table[hour]["median_bp"]) if table else None
    return {"by_hour": table, "cheapest_hour_utc": int(best) if best is not None else None,
            "cheapest_hour_median_bp": table[best]["median_bp"] if best is not None else None}


def overall_spread(bars):
    values = sorted(row["spread_bp"] for row in spread_series(bars))
    if not values:
        return {"n": 0}
    return {"n": len(values), "median_bp": round(statistics.median(values), 3),
            "p10_bp": round(values[int(0.10 * (len(values) - 1))], 3),
            "p90_bp": round(values[int(0.90 * (len(values) - 1))], 3),
            "mean_bp": round(sum(values) / len(values), 3)}


def d1_against_h1(d1_bars, h1_bars):
    """Does the served D1 file match an aggregation of its own H1 by UTC date?

    The Yahoo daily bars failed exactly this check, so it is the first thing done with a new
    daily series: a daily bar's close must be the last hour's close of that day, and its high
    and low must be that day's extremes, to within a few basis points.
    """
    by_day = {}
    for bar in h1_bars:
        day = datetime.datetime.fromtimestamp(bar["t"], datetime.timezone.utc).date()
        by_day.setdefault(day, []).append(bar)
    close_diffs, high_diffs, low_diffs, compared = [], [], [], 0
    for bar in d1_bars:
        day = datetime.datetime.fromtimestamp(bar["t"], datetime.timezone.utc).date()
        chunk = by_day.get(day)
        if not chunk:
            continue
        compared += 1
        close_diffs.append(abs(bar["bc"] - chunk[-1]["bc"]) / bar["bc"] * 10000)
        high_diffs.append(abs(bar["bh"] - max(item["bh"] for item in chunk)) / bar["bc"] * 10000)
        low_diffs.append(abs(bar["bl"] - min(item["bl"] for item in chunk)) / bar["bc"] * 10000)
    if not compared:
        return {"compared": 0}
    return {"compared": compared,
            "mean_close_diff_bp": round(sum(close_diffs) / compared, 3),
            "mean_high_diff_bp": round(sum(high_diffs) / compared, 3),
            "mean_low_diff_bp": round(sum(low_diffs) / compared, 3),
            "close_matches_within_1bp": round(sum(1 for value in close_diffs if value <= 1.0) / compared, 3)}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="/tmp/evt")
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--out", default="/tmp/evt/spread.json")
    args = parser.parse_args(argv)
    report = {"source": URL, "instruments": list(INSTRUMENTS), "series": {}}
    if args.fetch:
        report["series"] = fetch_all(args.data)
    report["spread"] = {}
    report["d1_check"] = {}
    for symbol in INSTRUMENTS:
        hourly = load_bars(args.data, symbol, "H1")
        daily = load_bars(args.data, symbol, "D1")
        if not hourly:
            continue
        report["spread"][symbol] = {**overall_spread(hourly), **spread_by_hour(hourly)}
        if daily:
            report["d1_check"][symbol] = d1_against_h1(daily, hourly)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    for symbol, row in report["spread"].items():
        print(f"{symbol}: median {row['median_bp']} bp  p10 {row['p10_bp']}  p90 {row['p90_bp']}  "
              f"cheapest hour {row['cheapest_hour_utc']} UTC at {row['cheapest_hour_median_bp']} bp")
    print("wrote", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
