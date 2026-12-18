"""Build the held-out bench: 1h to 4h, exactly as the fit data was built.

The cost filter was fitted on 4h bars aggregated from 1h with candle_resample. A held-out test on
differently built bars would be a different test, so this uses the same resampler, the same
columns and the same frame, on the window the fit never saw.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import sys

sys.path.insert(0, "/app")

import candle_resample  # noqa: E402

SYMBOLS = ("EURUSD", "XAUUSD", "XAGUSD")


def main_argv() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--src", default="/app/data/bench/heldout_1h")
    parser.add_argument("--out", default="/app/data/bench/heldout")
    args = parser.parse_args()
    series_dir = os.path.join(args.out, "series")
    os.makedirs(series_dir, exist_ok=True)
    summary = {}
    for symbol in SYMBOLS:
        rows = list(csv.DictReader(open(os.path.join(args.src, f"{symbol}_1h.csv"))))
        candles = [{"timestamp": int(r["timestamp"]), "open": float(r["open"]),
                    "high": float(r["high"]), "low": float(r["low"]),
                    "close": float(r["close"]), "volume": float(r["volume"] or 0.0),
                    "spread": float(r["spread"] or 0.0)} for r in rows]
        bars, stats = candle_resample.resample_candles(candles, "4h")
        path = os.path.join(series_dir, f"{symbol}_4h.csv")
        with open(path, "w", newline="") as sink:
            writer = csv.writer(sink)
            writer.writerow(["symbol", "timeframe", "timestamp", "iso", "open", "high", "low",
                             "close", "volume", "spread", "spread_mean"])
            for bar in bars:
                writer.writerow([symbol, "4h", bar["timestamp"],
                                 dt.datetime.fromtimestamp(bar["timestamp"], dt.timezone.utc).isoformat(),
                                 "%.6f" % bar["open"], "%.6f" % bar["high"], "%.6f" % bar["low"],
                                 "%.6f" % bar["close"], "%.1f" % bar.get("volume", 0.0),
                                 "%.8f" % bar.get("spread", 0.0),
                                 "%.8f" % bar.get("spread_mean", 0.0)])
        summary[symbol] = {"hourly": len(candles), "four_hour": len(bars),
                           "first": dt.datetime.fromtimestamp(bars[0]["timestamp"], dt.timezone.utc).isoformat(),
                           "last": dt.datetime.fromtimestamp(bars[-1]["timestamp"], dt.timezone.utc).isoformat()}
        print(json.dumps({symbol: summary[symbol]}), flush=True)
    open(os.path.join(args.out, "bench_summary.json"), "w").write(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main_argv())
