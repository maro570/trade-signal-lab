"""Measure the stop-distance floor and volatility-scaled sizing on real bars and real trades.

Rules and pass bars are fixed in `docs/COST_FLOOR_AND_VOL_SIZING_PREREGISTRATION.md`. Nothing
here searches a parameter: K = 8, the sizing window, the cap, the Monte Carlo settings and the
sample of trades put through it are all stated before the run.

Two measurements:

1. **The floor.** For every instrument and frame, the median ATR(14) as a percent of price,
   the stop the app places (1.5 x ATR), the instrument's measured spread, and whether K = 8
   refuses a trade there. The spread is not re-measured here: it is derived from the cost per
   R the app already measured at the 1h slot (`docs/MOMENTUM_1H_RESULT.md`), divided back
   through the same 1.5 x ATR, so the number is the app's own store and not a new assumption.
2. **Volatility sizing.** The trade set is the pre-registered 1h momentum test's own
   out-of-sample trades. That set is committed as `research/momentum_1h_oos_trades.csv`
   because the strategy module it came from was deleted in #260; the file is the input to this
   study and nothing else. Each trade's dollar result is computed twice - once at the fixed
   notional the app uses today, once at the volatility-scaled notional - and both series go
   through the existing `/research/monte-carlo-risk` endpoint with the same seed, so the two
   runs share their random draws.

Usage:
  python3 research/cost_floor_and_vol_sizing_study.py --data /tmp/tsl \
      --trades research/momentum_1h_oos_trades.csv --out /tmp/tsl/cost_floor_vol_sizing.json
"""
import argparse
import json
import math
import os
import random
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))

import entry_gates  # noqa: E402
import vol_sizing  # noqa: E402

FRAMES = ("5m", "15m", "1h", "1d")
K = entry_gates.STOP_FLOOR_K
STOP_ATR = 1.5
BASE_NOTIONAL = 1000.0
STARTING_BALANCE = 10000.0
SIMULATIONS = 2000
TRADES_PER_PATH = 500
SEED = 42
# The endpoint accepts at most 10,000 returns per call, so a fixed sample of the trade set is
# scored. Both series use the same trade indices, so the comparison is the same trades.
ENDPOINT_SAMPLE = 10000
SAMPLE_SEED = 7
# The app's own measured 1h cost per R, from docs/MOMENTUM_1H_RESULT.md.
MEASURED_1H_COST_PER_R = {
    "EURUSD": 0.0310, "GBPUSD": 0.0300, "USDJPY": 0.0344, "AUDUSD": 0.0655,
    "USDCAD": 0.0887, "USDCHF": 0.0748, "NZDUSD": 0.1122, "EURJPY": 0.0459,
    "GBPJPY": 0.0411, "EURCHF": 0.1249, "EURCAD": 0.0658, "AUDJPY": 0.0451,
    "CADJPY": 0.0521, "CHFJPY": 0.0579, "NZDJPY": 0.0613, "XAUUSD": 0.0101,
}


def load_bars(path):
    bars = []
    with open(path) as handle:
        for line in handle:
            parts = line.strip().split(",")
            if len(parts) != 5:
                continue
            try:
                bars.append({"timestamp": int(parts[0]), "open": float(parts[1]),
                             "high": float(parts[2]), "low": float(parts[3]),
                             "close": float(parts[4])})
            except ValueError:
                continue
    bars.sort(key=lambda row: row["timestamp"])
    return bars


def load_trades(path):
    trades = []
    with open(path) as handle:
        header = handle.readline().strip().split(",")
        index = {name: position for position, name in enumerate(header)}
        for line in handle:
            parts = line.strip().split(",")
            if len(parts) != len(header):
                continue
            trades.append({
                "instrument": parts[index["instrument"]],
                "ts": int(parts[index["ts"]]),
                "side": parts[index["side"]],
                "net_r": float(parts[index["net_r"]]),
                "atr_pct": float(parts[index["atr_pct"]]),
            })
    return trades


def spread_pct(instrument, atr_pct_1h):
    """The instrument's measured spread, back out of its measured 1h cost per R."""
    cost = MEASURED_1H_COST_PER_R.get(instrument)
    if cost is None or not atr_pct_1h:
        return None
    return round(cost * STOP_ATR * atr_pct_1h, 6)


def floor_table(data_dir):
    rows = {}
    for instrument in MEASURED_1H_COST_PER_R:
        per_frame = {}
        atr_1h = None
        for frame in FRAMES:
            path = os.path.join(data_dir, f"bars_{instrument}_{frame}.csv")
            if not os.path.exists(path):
                continue
            bars = load_bars(path)
            series = entry_gates.atr_percent_series(bars, vol_sizing.ATR_PERIOD)
            if not series:
                continue
            median = statistics.median(series[-vol_sizing.TARGET_WINDOW:])
            per_frame[frame] = {"median_atr_pct": round(median, 6), "bars": len(bars)}
            if frame == "1h":
                atr_1h = median
        spread = spread_pct(instrument, atr_1h)
        for frame, cell in per_frame.items():
            stop = STOP_ATR * cell["median_atr_pct"]
            cell["stop_pct"] = round(stop, 6)
            cell["spread_pct"] = spread
            cell["binding_atr_pct"] = (None if spread is None
                                       else round(K * spread / STOP_ATR, 6))
            if spread:
                cell["multiple_of_cost"] = round(stop / spread, 3)
                cell["refused_at_k"] = bool(stop < K * spread)
            else:
                cell["multiple_of_cost"] = None
                cell["refused_at_k"] = None
        rows[instrument] = {"spread_pct": spread, "frames": per_frame}
    return rows


def dollar_series(trades):
    """The same trades priced at a fixed notional and at a volatility-scaled one."""
    by_instrument = {}
    for trade in trades:
        by_instrument.setdefault(trade["instrument"], []).append(trade["atr_pct"])
    target = {name: statistics.median(values) for name, values in by_instrument.items()}
    fixed, scaled, multipliers = [], [], []
    for trade in trades:
        stop_fraction = STOP_ATR * trade["atr_pct"] / 100.0
        # The multiplier is the sizing layer's own function, applied to this trade's realised
        # volatility against its instrument's median. Same code as the app, not a copy of it.
        multiplier, _clamped = vol_sizing.multiplier_for(trade["atr_pct"],
                                                         target[trade["instrument"]])
        multipliers.append(multiplier)
        fixed.append(round(BASE_NOTIONAL * trade["net_r"] * stop_fraction, 6))
        scaled.append(round(BASE_NOTIONAL * multiplier * trade["net_r"] * stop_fraction, 6))
    return fixed, scaled, multipliers


def endpoint_risk(returns, label):
    """Run one series through the deployed endpoint's own code path."""
    os.environ.setdefault("TSL_ADMIN_TOKEN", "cost-floor-vol-sizing-study-token-0001")
    os.environ.setdefault("TSL_API_TOKEN", "cost-floor-vol-sizing-study-api-token-0001")
    from fastapi.testclient import TestClient
    import main
    client = TestClient(main.app)
    response = client.post("/research/monte-carlo-risk",
                           headers={"X-Admin-Token": os.environ["TSL_ADMIN_TOKEN"],
                                    "X-API-Key": os.environ["TSL_API_TOKEN"]},
                           json={"account_mode": "demo", "trade_returns": returns,
                                 "starting_balance": STARTING_BALANCE,
                                 "simulations": SIMULATIONS,
                                 "trades_per_path": TRADES_PER_PATH, "seed": SEED})
    if response.status_code != 200:
        raise SystemExit(f"endpoint refused the {label} series: "
                         f"{response.status_code} {response.text[:200]}")
    return response.json()


def summarise(label, values):
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
    return {"label": label, "trades": len(values), "mean": round(mean, 6),
            "stdev": round(math.sqrt(variance), 6),
            "total": round(sum(values), 2)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="/tmp/tsl")
    parser.add_argument("--trades", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "momentum_1h_oos_trades.csv"))
    parser.add_argument("--out", default="/tmp/tsl/cost_floor_vol_sizing.json")
    args = parser.parse_args()

    floors = floor_table(args.data)
    refused = [(name, frame) for name, row in floors.items()
               for frame, cell in row["frames"].items() if cell.get("refused_at_k")]
    frames_refused = {}
    for _, frame in refused:
        frames_refused[frame] = frames_refused.get(frame, 0) + 1

    trades = load_trades(args.trades)
    fixed, scaled, multipliers = dollar_series(trades)
    rng = random.Random(SAMPLE_SEED)
    indices = sorted(rng.sample(range(len(trades)), min(ENDPOINT_SAMPLE, len(trades))))
    fixed_sample = [fixed[index] for index in indices]
    scaled_sample = [scaled[index] for index in indices]
    fixed_risk = endpoint_risk(fixed_sample, "fixed notional")
    scaled_risk = endpoint_risk(scaled_sample, "volatility scaled")

    result = {
        "rules": {"k": K, "stop_atr": STOP_ATR, "base_notional": BASE_NOTIONAL,
                  "starting_balance": STARTING_BALANCE, "simulations": SIMULATIONS,
                  "trades_per_path": TRADES_PER_PATH, "seed": SEED,
                  "endpoint_sample": len(indices),
                  "sizing_window": vol_sizing.TARGET_WINDOW,
                  "sizing_cap": [vol_sizing.MIN_MULTIPLIER, vol_sizing.MAX_MULTIPLIER]},
        "floor": {"instruments": floors, "refused": refused,
                  "refused_by_frame": frames_refused},
        "trades": {"count": len(trades),
                   "mean_net_r": round(sum(t["net_r"] for t in trades) / len(trades), 6),
                   "multiplier_median": round(statistics.median(multipliers), 4),
                   "multiplier_capped_share": round(
                       sum(1 for m in multipliers
                           if m in (vol_sizing.MIN_MULTIPLIER, vol_sizing.MAX_MULTIPLIER))
                       / len(multipliers), 4)},
        "fixed_notional": {"dollars": summarise("fixed notional", fixed),
                           "monte_carlo": fixed_risk},
        "volatility_scaled": {"dollars": summarise("volatility scaled", scaled),
                              "monte_carlo": scaled_risk},
    }
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
    print(json.dumps({"refused_by_frame": frames_refused,
                      "refused": refused,
                      "trades": result["trades"],
                      "fixed": result["fixed_notional"],
                      "scaled": result["volatility_scaled"]}, indent=2, default=str)[:6000])


if __name__ == "__main__":
    main()
