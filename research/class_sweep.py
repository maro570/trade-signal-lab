"""Export and preflight the instrument classes the 20-instrument table never covered.

One job: take the class map (every instrument with its Exness category and whether H1 history
came back), keep the ones that can be measured, and export each the same way the deep run was
exported - 1h from the broker, aggregated to 4h, bid and ask, volume and spread - so a class
comparison is honest rather than a comparison of differently-built series.

Share CFDs are excluded by the class map itself: every candle read for them returns 404, so there
is no series to build. That is a limit of the broker's history route, not a gap in the data, and
the summary says so in those words.

Usage:
    python3 research/class_sweep.py --classes /app/data/bench/classes.jsonl \
        --out /app/data/bench/classes_series [--limit-per-class N] [--pace 1.2]
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import json
import os
import sys
import time

sys.path.insert(0, "/app")

from timeframe_catalog import EXNESS_CANDLE_TIMEFRAMES  # noqa: E402

import candle_resample  # noqa: E402
import main  # noqa: E402

START = "2023-01-01T00:00:00+00:00"
PAGE = 1000
MAX_PAGES = 45


def load_classes(path: str) -> dict[str, list[str]]:
    """Testable instruments per class, from the class map.

    Untestable classes are returned separately by the caller; a class with no testable
    instrument is reported as untestable rather than dropped silently.
    """
    rows = [json.loads(line) for line in open(path) if line.strip()]
    grouped: dict[str, list[str]] = collections.defaultdict(list)
    untestable: dict[str, list[str]] = collections.defaultdict(list)
    for row in rows:
        symbol = row.get("symbol")
        category = row.get("category") or "unknown"
        if not symbol:
            continue
        if row.get("h1"):
            grouped[category].append(symbol)
        else:
            untestable[category].append(symbol)
    return {"testable": {k: sorted(v) for k, v in grouped.items()},
            "untestable": {k: sorted(v) for k, v in untestable.items()}}


def page_forward(client, instrument: str, price_type: str, summary: dict) -> dict:
    bars, cursor = {}, START
    now = int(dt.datetime.now(dt.timezone.utc).timestamp())
    for _ in range(MAX_PAGES):
        raw = None
        for attempt in range(6):
            try:
                raw = client.read_candles(instrument, EXNESS_CANDLE_TIMEFRAMES["1h"], cursor,
                                          PAGE, price_type)
                break
            except Exception as exc:  # noqa: BLE001 - a retry, recorded
                summary["failures"].append(f"{instrument} {price_type} {type(exc).__name__}")
                time.sleep(4 * (attempt + 1))
        if raw is None:
            break
        rows = raw.get("candles") or raw.get("data") or []
        if not rows:
            break
        fresh = 0
        for row in rows:
            stamp = int(row["time"])
            if stamp >= now:
                continue
            if stamp not in bars:
                fresh += 1
            bars[stamp] = row
        if not fresh:
            break
        cursor = dt.datetime.fromtimestamp(max(bars), dt.timezone.utc).isoformat()
        if len(rows) < PAGE:
            break
        time.sleep(0.5)
    return bars


def export_one(client, instrument: str, out_dir: str, summary: dict) -> dict:
    bid = page_forward(client, instrument, "bid", summary)
    time.sleep(0.6)
    ask = page_forward(client, instrument, "ask", summary)
    stamps = sorted(t for t in bid if t in ask)
    candles = [{
        "timestamp": t,
        "open": float(bid[t]["open"]), "high": float(bid[t]["high"]),
        "low": float(bid[t]["low"]), "close": float(bid[t]["close"]),
        "volume": float(bid[t].get("volume") or 0.0),
        "spread": float(ask[t]["close"]) - float(bid[t]["close"]),
    } for t in stamps]
    bars, stats = candle_resample.resample_candles(candles, "4h")
    path = os.path.join(out_dir, f"{instrument}_4h.csv")
    with open(path, "w", newline="") as sink:
        writer = csv.writer(sink)
        writer.writerow(["symbol", "timeframe", "timestamp", "iso", "open", "high", "low",
                         "close", "volume", "spread", "spread_mean"])
        for bar in bars:
            writer.writerow([instrument, "4h", bar["timestamp"],
                             dt.datetime.fromtimestamp(bar["timestamp"],
                                                       dt.timezone.utc).isoformat(),
                             "%.6f" % bar["open"], "%.6f" % bar["high"],
                             "%.6f" % bar["low"], "%.6f" % bar["close"],
                             "%.1f" % bar.get("volume", 0.0),
                             "%.8f" % bar.get("spread", 0.0),
                             "%.8f" % bar.get("spread_mean", 0.0)])
    return {"hourly_bars": len(candles), "four_hour_bars": len(bars),
            "dropped_incomplete_buckets": stats["dropped_incomplete_buckets"],
            "first": (dt.datetime.fromtimestamp(bars[0]["timestamp"], dt.timezone.utc).isoformat()
                      if bars else None),
            "last": (dt.datetime.fromtimestamp(bars[-1]["timestamp"], dt.timezone.utc).isoformat()
                     if bars else None)}


def main_argv() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--classes", default="/app/data/bench/classes.jsonl")
    parser.add_argument("--out", default="/app/data/bench/classes_series")
    parser.add_argument("--limit-per-class", type=int, default=0)
    parser.add_argument("--pace", type=float, default=1.2, help="seconds between instruments")
    parser.add_argument("--only-class", default="", help="one class, for a smoke test")
    args = parser.parse_args()

    grouped = load_classes(args.classes)
    testable = grouped["testable"]
    untestable = grouped["untestable"]
    if args.only_class:
        testable = {k: v for k, v in testable.items() if k == args.only_class}
    os.makedirs(args.out, exist_ok=True)

    client = main.ExnessReadOnlyClient.from_profile("demo")
    summary = {"start": START, "out": args.out, "instruments": {}, "failures": [],
               "classes": {}, "untestable_classes": {}}
    for category, symbols in sorted(testable.items()):
        chosen = symbols[: args.limit_per_class] if args.limit_per_class else symbols
        summary["classes"][category] = {"instruments_total": len(symbols),
                                        "instruments_exported": 0}
        for symbol in chosen:
            # Resume: a deploy restarts the container and kills this process, and the exports
            # already on disk are the work of hours. A symbol whose file exists is done.
            existing = os.path.join(args.out, f"{symbol}_4h.csv")
            if os.path.exists(existing) and os.path.getsize(existing) > 0:
                summary["instruments"][symbol] = {"class": category, "resumed": True,
                                                  "bytes": os.path.getsize(existing)}
                summary["classes"][category]["instruments_exported"] += 1
                continue
            try:
                detail = export_one(client, symbol, args.out, summary)
                summary["instruments"][symbol] = {"class": category, **detail}
                summary["classes"][category]["instruments_exported"] += 1
            except Exception as exc:  # noqa: BLE001 - one instrument must not stop a class
                summary["instruments"][symbol] = {"class": category,
                                                  "error": f"{type(exc).__name__}: {exc}"[:160]}
            time.sleep(args.pace)
        print(f"{category}: {summary['classes'][category]['instruments_exported']}"
              f"/{len(symbols)} exported", flush=True)
    for category, symbols in sorted(untestable.items()):
        if category.lower().startswith("stock"):
            summary["untestable_classes"][category] = {
                "instruments": len(symbols),
                "reason": ("every candle read returns 404: this broker's history route does not "
                           "serve this class, so it cannot be measured here"),
            }
        else:
            summary["untestable_classes"][category] = {
                "instruments": len(symbols),
                "reason": "no 1h history came back for these symbols",
                "symbols": symbols[:20],
            }
    with open(os.path.join(args.out, "class_export_summary.json"), "w") as sink:
        json.dump(summary, sink, indent=1)
    print(json.dumps({"classes": summary["classes"],
                      "untestable": summary["untestable_classes"],
                      "failures": len(summary["failures"])}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main_argv())
