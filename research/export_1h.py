"""Export 1h bars from the account's own feed, for the pre-registered hypotheses.

The pre-registration fixes 1h bars from 2023-01-01 because that is the frame the automated path
trades. The 1h files on the box held 1,000 bars - about two months - so this exports the history
the document names rather than bending the document to what was lying around.

Paged forward from 2023-01-01, bid and ask, spread measured per bar as ask close minus bid close,
0.5 s between pages and no more than one instrument at a time, so it does not disturb the demo's
reconciliation or compete with the reviewer's CPU measurement.

Usage:
    python3 research/export_1h.py --out /app/data/bench/prereg_1h [--symbols EURUSD,XAUUSD,XAGUSD]
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import sys
import time

sys.path.insert(0, "/app")

from timeframe_catalog import EXNESS_CANDLE_TIMEFRAMES  # noqa: E402

import main  # noqa: E402

START = "2023-01-01T00:00:00+00:00"
PAGE = 1000
MAX_PAGES = 45


def _stamp(value) -> int:
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value or "").strip()
    if text.isdigit():
        return int(text)
    return int(dt.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())


def page_forward(client, instrument: str, price_type: str, summary: dict,
                 start: str = START, end: str = "") -> dict:
    bars, cursor = {}, start
    stop_at = (int(dt.datetime.fromisoformat(end.replace("Z", "+00:00")).timestamp())
               if end else None)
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
            stamp = _stamp(row.get("time"))
            if stamp >= now:
                continue
            if stamp not in bars:
                fresh += 1
            bars[stamp] = row
        if stop_at is not None and max(bars) >= stop_at:
            break
        if not fresh:
            break
        cursor = dt.datetime.fromtimestamp(max(bars), dt.timezone.utc).isoformat()
        if len(rows) < PAGE:
            break
        time.sleep(0.5)
    return bars


def export_one(client, instrument: str, out_dir: str, summary: dict,
               start: str = START, end: str = "") -> dict:
    bid = page_forward(client, instrument, "bid", summary, start, end)
    time.sleep(0.6)
    ask = page_forward(client, instrument, "ask", summary, start, end)
    stamps = sorted(t for t in bid if t in ask)
    path = os.path.join(out_dir, f"{instrument}_1h.csv")
    with open(path, "w", newline="") as sink:
        writer = csv.writer(sink)
        writer.writerow(["symbol", "timeframe", "timestamp", "iso", "open", "high", "low",
                         "close", "volume", "spread"])
        for t in stamps:
            row = bid[t]
            writer.writerow([instrument, "1h", t,
                             dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat(),
                             "%.6f" % float(row["open"]), "%.6f" % float(row["high"]),
                             "%.6f" % float(row["low"]), "%.6f" % float(row["close"]),
                             "%.1f" % float(row.get("volume") or 0.0),
                             "%.8f" % (float(ask[t]["close"]) - float(row["close"]))])
    return {"symbol": instrument, "hourly_bars": len(stamps),
            "first": (dt.datetime.fromtimestamp(stamps[0], dt.timezone.utc).isoformat()
                      if stamps else None),
            "last": (dt.datetime.fromtimestamp(stamps[-1], dt.timezone.utc).isoformat()
                     if stamps else None),
            "reached_2023": bool(stamps and stamps[0] <= 1672617600 + 40 * 86400)}


def main_argv() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="/app/data/bench/prereg_1h")
    parser.add_argument("--symbols", default="EURUSD,XAUUSD,XAGUSD")
    parser.add_argument("--start", default=START, help="first bar to request, ISO with offset")
    parser.add_argument("--end", default="", help="stop paging once bars pass this ISO instant")
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)
    summary = {"start": args.start, "end": args.end, "symbols": {}, "failures": []}
    client = main.ExnessReadOnlyClient.from_profile("demo")
    for symbol in [s.strip() for s in args.symbols.split(",") if s.strip()]:
        summary["symbols"][symbol] = export_one(client, symbol, args.out, summary,
                                               args.start, args.end)
        print(json.dumps(summary["symbols"][symbol]), flush=True)
        time.sleep(1.2)
    with open(os.path.join(args.out, "export_summary.json"), "w") as sink:
        json.dump(summary, sink, indent=1)
    print(json.dumps({"done": True, "failures": len(summary["failures"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main_argv())
