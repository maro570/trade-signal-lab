"""The pre-registered sweep-continuation (ICT) test: one pass, then closed either way.

Rule, data, sample bar and pass bar are in `docs/SWEEP_CONTINUATION_PREREGISTRATION.md`,
committed before this ran. Nothing here searches a parameter: swing 5, the 96-bar time stop
and the stop at the sweep wick are the four numbers the pre-registration fixed.

Usage:
  python3 research/sweep_continuation.py --data /tmp/tsl --out /tmp/tsl/sweep_continuation.json
"""
import argparse
import json
import math
import os
import statistics
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
from deflated_sharpe import deflated_sharpe  # noqa: E402

INSTRUMENTS = [
    "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD",
    "EURJPY", "GBPJPY", "EURCHF", "EURCAD", "AUDJPY", "CADJPY", "CHFJPY", "NZDJPY",
    "XAUUSD",
]
SWING = 5
TIME_STOP_BARS = 96
SPLIT_HALVES = 2
MIN_TRADES = 200
TRIALS = 985
MEASURED_1H_COST_PER_R = {
    "EURUSD": 0.0310, "GBPUSD": 0.0300, "USDJPY": 0.0344, "AUDUSD": 0.0655,
    "USDCAD": 0.0887, "USDCHF": 0.0748, "NZDUSD": 0.1122, "EURJPY": 0.0459,
    "GBPJPY": 0.0411, "EURCHF": 0.1249, "EURCAD": 0.0658, "AUDJPY": 0.0451,
    "CADJPY": 0.0521, "CHFJPY": 0.0579, "NZDJPY": 0.0613, "XAUUSD": 0.0101,
}
ATR_PERIOD = 14


def load(path):
    bars = []
    with open(path) as handle:
        for line in handle:
            parts = line.strip().split(",")
            if len(parts) != 5:
                continue
            try:
                bars.append({"t": int(parts[0]), "o": float(parts[1]), "h": float(parts[2]),
                             "l": float(parts[3]), "c": float(parts[4])})
            except ValueError:
                continue
    bars.sort(key=lambda row: row["t"])
    return bars


def spread_pct_from_hourly(path, cost_per_r):
    """The instrument's measured spread, back out of its measured 1h cost per R."""
    bars = load(path)
    ranges = []
    for index, bar in enumerate(bars):
        previous = bars[index - 1]["c"] if index else bar["c"]
        ranges.append(max(bar["h"] - bar["l"], abs(bar["h"] - previous), abs(bar["l"] - previous)))
    values = []
    for index in range(ATR_PERIOD, len(ranges)):
        close = bars[index]["c"]
        if close > 0:
            values.append(sum(ranges[index - ATR_PERIOD:index]) / ATR_PERIOD / close * 100.0)
    if not values:
        return None
    return cost_per_r * 1.5 * statistics.median(values[-250:])


def swings(bars):
    """Confirmed swing highs and lows, as bar indices, from the bars before each signal."""
    highs, lows = [], []
    for index in range(SWING, len(bars) - SWING):
        window = bars[index - SWING:index + SWING + 1]
        if bars[index]["h"] >= max(bar["h"] for bar in window):
            highs.append(index)
        if bars[index]["l"] <= min(bar["l"] for bar in window):
            lows.append(index)
    return highs, lows


def run_instrument(name, bars, spread_pct):
    highs, lows = swings(bars)
    trades, busy_until = [], -1
    for index in range(SWING * 2, len(bars) - 1):
        if index <= busy_until:
            continue
        prior_highs = [position for position in highs if position < index - SWING]
        prior_lows = [position for position in lows if position < index - SWING]
        if not prior_highs and not prior_lows:
            continue
        bar = bars[index]
        signal = None
        if prior_highs:
            level = bars[prior_highs[-1]]["h"]
            if bar["h"] > level and bar["c"] < level:
                signal = ("SELL", bar["h"])
        if signal is None and prior_lows:
            level = bars[prior_lows[-1]]["l"]
            if bar["l"] < level and bar["c"] > level:
                signal = ("BUY", bar["l"])
        if signal is None:
            continue
        side, extreme = signal
        entry = bar["c"]
        stop_distance = abs(extreme - entry)
        if stop_distance <= 0 or entry <= 0:
            continue
        exit_index = min(index + TIME_STOP_BARS, len(bars) - 1)
        outcome = None
        for forward in range(index + 1, exit_index + 1):
            price = bars[forward]
            if side == "SELL" and price["h"] >= extreme:
                outcome = -stop_distance
                exit_index = forward
                break
            if side == "BUY" and price["l"] <= extreme:
                outcome = -stop_distance
                exit_index = forward
                break
        if outcome is None:
            outcome = (bars[exit_index]["c"] - entry) * (1 if side == "BUY" else -1)
        gross_r = outcome / stop_distance
        cost_r = (spread_pct / 100.0) * entry / stop_distance if spread_pct else 0.0
        trades.append({"instrument": name, "ts": bar["t"], "side": side,
                       "gross_r": gross_r, "net_r": gross_r - cost_r,
                       "stop_pct": stop_distance / entry * 100.0})
        busy_until = exit_index
    return trades


def clustered(rows):
    n = len(rows)
    if n < 2:
        return {}
    mean = sum(row["net_r"] for row in rows) / n
    groups = {}
    for row in rows:
        day = datetime.fromtimestamp(row["ts"], timezone.utc).date().isoformat()
        groups.setdefault(day, []).append(row["net_r"] - mean)
    g = len(groups)
    ss = sum(sum(values) ** 2 for values in groups.values())
    var = (g / (g - 1)) * ss / (n ** 2) if g > 1 else None
    if not var:
        return {"n": n, "mean_net_r": round(mean, 4)}
    se = math.sqrt(var)
    t = mean / se
    return {"n": n, "mean_net_r": round(mean, 4), "clustered_se": round(se, 4),
            "t": round(t, 2), "p_one_sided": round(0.5 * math.erfc(t / math.sqrt(2)), 4),
            "days": g}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="/tmp/tsl")
    parser.add_argument("--out", default="/tmp/tsl/sweep_continuation.json")
    args = parser.parse_args()
    rows, per_instrument, excluded = [], {}, {}
    for name in INSTRUMENTS:
        path = os.path.join(args.data, f"bars_{name}_15m.csv")
        if not os.path.exists(path):
            excluded[name] = "no 15m series"
            continue
        hourly = os.path.join(args.data, f"bars_{name}_1h.csv")
        cost = MEASURED_1H_COST_PER_R.get(name)
        spread = spread_pct_from_hourly(hourly, cost) if cost and os.path.exists(hourly) else None
        if spread is None:
            excluded[name] = "no measured spread"
            continue
        trades = run_instrument(name, load(path), spread)
        per_instrument[name] = {"trades": len(trades),
                                "mean_net_r": round(sum(t["net_r"] for t in trades) / len(trades), 4)
                                if trades else None, "spread_pct": round(spread, 6)}
        rows.extend(trades)
    rows.sort(key=lambda row: row["ts"])
    middle = rows[len(rows) // 2]["ts"] if rows else 0
    first = [row for row in rows if row["ts"] < middle]
    second = [row for row in rows if row["ts"] >= middle]
    pooled = clustered(rows)
    result = {
        "rule": {"swing": SWING, "time_stop_bars": TIME_STOP_BARS, "trials": TRIALS},
        "excluded": excluded, "per_instrument": per_instrument,
        "pooled": pooled, "first_half": clustered(first), "second_half": clustered(second),
        "min_trades": MIN_TRADES,
        "verdict": ("underpowered" if pooled.get("n", 0) < MIN_TRADES else "measured"),
    }
    if pooled.get("n", 0) >= MIN_TRADES:
        nets = [row["net_r"] for row in rows]
        stdev = statistics.stdev(nets)
        result["deflated"] = deflated_sharpe(
            statistics.mean(nets) / stdev, len(nets), trials=TRIALS, trial_sr_variance=1.0)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True, default=str)
    print(json.dumps({k: result[k] for k in ("pooled", "first_half", "second_half", "verdict",
                                             "excluded")}, indent=2, default=str))


if __name__ == "__main__":
    main()
