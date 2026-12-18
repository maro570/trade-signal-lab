"""Apply the frozen cost filter to the held-out window and report filtered against unfiltered.

The rules are the ones measured on the fit data, frozen as numbers before this ran:
  - refuse a trade when the expected move over the horizon is below 2.5 times the measured spread;
  - refuse a trade when the entry bar's spread is above that instrument's fit-data 75th percentile.
Nothing is refitted here. The trade set is the same mechanics as the fit measurement, with the
direction taken from the ensemble median of the engines run on this window.

Usage:
    python3 research/measure_heldout_filter.py [--bench /app/data/bench/heldout] [--boot 10000]
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
from pathlib import Path

SYMBOLS = ("EURUSD", "XAUUSD", "XAGUSD")
MULT = 2.5
# Frozen from the fit data's own 75th percentile spread, recorded before this ran.
SPREAD_CAP = {"EURUSD": 0.0001, "XAUUSD": 0.2, "XAGUSD": 0.042}
HORIZON = 24
LOOKBACK = 20
ATR_PERIOD = 14
STOP_ATR = 1.5
TARGET_R = 2.0
MAX_HOLD = 24


def load(path: Path) -> list[dict]:
    bars = []
    with path.open(newline="") as sink:
        for row in csv.DictReader(sink):
            bars.append({"ts": int(row["timestamp"]), "open": float(row["open"]),
                         "high": float(row["high"]), "low": float(row["low"]),
                         "close": float(row["close"]), "spread": float(row["spread"] or 0.0)})
    bars.sort(key=lambda b: b["ts"])
    return bars


def atr(bars, i):
    if i < ATR_PERIOD:
        return None
    trs = []
    for j in range(i - ATR_PERIOD + 1, i + 1):
        prev = bars[j - 1]["close"]
        trs.append(max(bars[j]["high"] - bars[j]["low"],
                       abs(bars[j]["high"] - prev), abs(bars[j]["low"] - prev)))
    return sum(trs) / len(trs)


def realised_vol(bars, i):
    if i - LOOKBACK < 1:
        return None
    rets = []
    for j in range(i - LOOKBACK + 1, i + 1):
        if bars[j - 1]["close"] <= 0 or bars[j]["close"] <= 0:
            return None
        rets.append(math.log(bars[j]["close"] / bars[j - 1]["close"]))
    return statistics.pstdev(rets) if len(rets) >= 5 else None


def simulate(bars, i, direction):
    if i + 2 >= len(bars):
        return None
    a = atr(bars, i)
    if not a or a <= 0:
        return None
    entry = bars[i + 1]["open"]
    stop_distance = STOP_ATR * a
    stop = entry - direction * stop_distance
    target = entry + direction * TARGET_R * stop_distance
    for j in range(i + 1, min(len(bars), i + 1 + MAX_HOLD)):
        if direction > 0:
            if bars[j]["low"] <= stop:
                return {"r": -1.0, "stop_distance": stop_distance}
            if bars[j]["high"] >= target:
                return {"r": TARGET_R, "stop_distance": stop_distance}
        else:
            if bars[j]["high"] >= stop:
                return {"r": -1.0, "stop_distance": stop_distance}
            if bars[j]["low"] <= target:
                return {"r": TARGET_R, "stop_distance": stop_distance}
    last = bars[min(len(bars) - 1, i + MAX_HOLD)]["close"]
    return {"r": (last - entry) / stop_distance * direction, "stop_distance": stop_distance}


def bootstrap(values, resamples, seed=20261218):
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(resamples))
    return means[int(0.025 * resamples)], means[int(0.975 * resamples) - 1]


def stats(rows, resamples):
    if not rows:
        return {"trades": 0}
    nets = [r["net_r"] for r in rows]
    lo, hi = bootstrap(nets, resamples) if len(nets) >= 2 else (float("nan"), float("nan"))
    return {"trades": len(nets), "mean_net_r": round(statistics.mean(nets), 4),
            "bootstrap_95": [round(lo, 4), round(hi, 4)],
            "total_net_r": round(sum(nets), 2),
            "win_rate_pct": round(100 * sum(1 for r in rows if r["r"] > 0) / len(rows), 2),
            "mean_cost_r": round(statistics.mean(r["cost_r"] for r in rows), 4)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bench", default="/app/data/bench/heldout")
    parser.add_argument("--boot", type=int, default=10000)
    args = parser.parse_args()
    bench = Path(args.bench)
    table = bench / "table"

    forecasts = {}
    # A killed run's file is archived with .partial in its name; reading it would silently mix a
    # truncated engine into the median, which is exactly the kind of plausible-looking input that
    # makes a result wrong without making it look wrong.
    paths = [p for p in sorted(table.glob("*.jsonl")) if ".partial" not in p.name]
    for path in paths:
        engine = path.stem
        with path.open() as sink:
            for line in sink:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get("kind") != "cell":
                    continue
                series = str(row.get("series") or "").split("_")[0]
                try:
                    forecasts.setdefault(series, {}).setdefault(int(row["origin_ts"]), []).append(
                        float(row["forecast"]))
                except (KeyError, TypeError, ValueError):
                    continue
    engines_used = sorted(p.stem for p in paths)

    report = {"engines": engines_used, "multiple": MULT, "spread_cap": SPREAD_CAP,
              "horizon_bars": HORIZON, "per_instrument": {}, "pooled": {}}
    kept_all, blocked_all, removed_all = [], [], []
    for symbol in SYMBOLS:
        path = bench / "series" / f"{symbol}_4h.csv"
        if not path.exists() or symbol not in forecasts:
            continue
        bars = load(path)
        index_of = {b["ts"]: i for i, b in enumerate(bars)}
        rows = []
        for ts, values in sorted(forecasts[symbol].items()):
            i = index_of.get(ts)
            if i is None:
                continue
            direction = 1 if statistics.median(values) > bars[i]["close"] else -1
            trade = simulate(bars, i, direction)
            if trade is None:
                continue
            sigma = realised_vol(bars, i)
            if sigma is None:
                continue
            expected_move = sigma * bars[i]["close"] * math.sqrt(HORIZON)
            cost = bars[i]["spread"]
            cost_r = cost / trade["stop_distance"] if trade["stop_distance"] else 0.0
            rows.append({"r": trade["r"], "net_r": trade["r"] - cost_r, "cost_r": cost_r,
                         "cost": cost, "expected_move": expected_move})
        # The two frozen rules, applied to the held-out trades.
        refused = [r for r in rows if r["expected_move"] < MULT * r["cost"]
                   or (SPREAD_CAP.get(symbol) is not None and r["cost"] > SPREAD_CAP[symbol])]
        allowed = [r for r in rows if r not in refused]
        report["per_instrument"][symbol] = {"unfiltered": stats(rows, args.boot),
                                            "filtered": stats(allowed, args.boot),
                                            "refused": stats(refused, args.boot),
                                            "refused_share_pct": round(100 * len(refused) / len(rows), 1)
                                            if rows else 0.0}
        kept_all.extend(allowed)
        blocked_all.extend(refused)
        removed_all.extend(rows)
    report["pooled"] = {"unfiltered": stats(removed_all, args.boot),
                        "filtered": stats(kept_all, args.boot),
                        "refused": stats(blocked_all, args.boot)}

    # The decision rule, written before the run: positive mean net R, interval clearing zero, and
    # not one instrument carrying the other two.
    filtered = report["pooled"].get("filtered", {})
    per = {s: v["filtered"].get("mean_net_r") for s, v in report["per_instrument"].items()}
    positives = [s for s, v in per.items() if v is not None and v > 0]
    lo, hi = (filtered.get("bootstrap_95") or [None, None])
    report["decision"] = {
        "mean_net_r_positive": bool(filtered.get("mean_net_r", 0) > 0),
        "interval_clears_zero": bool(lo is not None and lo > 0),
        "positive_instruments": positives,
        "not_one_instrument_carrying": bool(len(positives) >= 2),
        "survives": bool(filtered.get("mean_net_r", 0) > 0 and lo is not None and lo > 0
                         and len(positives) >= 2),
    }
    print(json.dumps(report, indent=1))
    (bench / "heldout_filter_result.json").write_text(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
