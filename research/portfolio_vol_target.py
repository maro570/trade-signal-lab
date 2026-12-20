"""Measure the portfolio-wide volatility target against the per-instrument one and fixed notional.

Rules and pass bars are in `docs/PORTFOLIO_VOL_TARGET_PREREGISTRATION.md`, committed before
this ran. The trade set is the published 1h momentum set (`research/momentum_1h_oos_trades.csv`),
priced three ways, all three through the deployed `/research/monte-carlo-risk` endpoint on the
same sample and the same seed.

Usage:
  python3 research/portfolio_vol_target.py --trades research/momentum_1h_oos_trades.csv \
      --out /tmp/tsl/portfolio_vol_target.json
"""
import argparse
import json
import os
import random
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))

import vol_sizing  # noqa: E402

STOP_ATR = 1.5
BASE_NOTIONAL = 1000.0
STARTING_BALANCE = 10000.0
SIMULATIONS = 2000
TRADES_PER_PATH = 500
SEED = 42
ENDPOINT_SAMPLE = 10000
SAMPLE_SEED = 7


def load_trades(path):
    trades = []
    with open(path) as handle:
        header = handle.readline().strip().split(",")
        index = {name: position for position, name in enumerate(header)}
        for line in handle:
            parts = line.strip().split(",")
            if len(parts) != len(header):
                continue
            trades.append({"instrument": parts[index["instrument"]],
                           "net_r": float(parts[index["net_r"]]),
                           "atr_pct": float(parts[index["atr_pct"]])})
    return trades


def endpoint_risk(returns, label):
    os.environ.setdefault("TSL_ADMIN_TOKEN", "portfolio-vol-target-study-token-0001")
    os.environ.setdefault("TSL_API_TOKEN", "portfolio-vol-target-study-api-0001")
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--trades", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "momentum_1h_oos_trades.csv"))
    parser.add_argument("--out", default="/tmp/tsl/portfolio_vol_target.json")
    args = parser.parse_args()

    trades = load_trades(args.trades)
    by_instrument = {}
    for trade in trades:
        by_instrument.setdefault(trade["instrument"], []).append(trade["atr_pct"])
    per_instrument_target = {name: statistics.median(values)
                             for name, values in by_instrument.items()}
    # One target for the whole book: the median ATR% of every trade on the frame. This is the
    # number the store's median stop would give, on the same basis the sizing layer uses.
    portfolio_target = statistics.median([trade["atr_pct"] for trade in trades])

    fixed, per_inst, portfolio, multipliers = [], [], [], []
    for trade in trades:
        stop_fraction = STOP_ATR * trade["atr_pct"] / 100.0
        fixed.append(BASE_NOTIONAL * trade["net_r"] * stop_fraction)
        m_inst, _ = vol_sizing.multiplier_for(trade["atr_pct"],
                                              per_instrument_target[trade["instrument"]])
        m_book, _ = vol_sizing.multiplier_for(trade["atr_pct"], portfolio_target)
        multipliers.append((m_inst, m_book))
        per_inst.append(BASE_NOTIONAL * m_inst * trade["net_r"] * stop_fraction)
        portfolio.append(BASE_NOTIONAL * m_book * trade["net_r"] * stop_fraction)

    rng = random.Random(SAMPLE_SEED)
    indices = sorted(rng.sample(range(len(trades)), min(ENDPOINT_SAMPLE, len(trades))))
    series = {"fixed_notional": fixed, "per_instrument_target": per_inst,
              "portfolio_target": portfolio}
    result = {
        "trades": len(trades),
        "mean_net_r": round(sum(t["net_r"] for t in trades) / len(trades), 6),
        "portfolio_target_atr_pct": round(portfolio_target, 6),
        "per_instrument_targets": {name: round(value, 6)
                                   for name, value in sorted(per_instrument_target.items())},
        "multiplier_median": {"per_instrument": round(statistics.median(
            m[0] for m in multipliers), 4),
            "portfolio": round(statistics.median(m[1] for m in multipliers), 4)},
        "multiplier_capped_share": {
            "per_instrument": round(sum(1 for m in multipliers
                                        if m[0] in (vol_sizing.MIN_MULTIPLIER,
                                                    vol_sizing.MAX_MULTIPLIER)) / len(multipliers), 4),
            "portfolio": round(sum(1 for m in multipliers
                                   if m[1] in (vol_sizing.MIN_MULTIPLIER,
                                               vol_sizing.MAX_MULTIPLIER)) / len(multipliers), 4)},
        "series": {},
    }
    for name, values in series.items():
        sample = [values[index] for index in indices]
        result["series"][name] = {
            "mean": round(sum(values) / len(values), 6),
            "stdev": round(statistics.stdev(values), 6),
            "total": round(sum(values), 2),
            "monte_carlo": endpoint_risk(sample, name),
        }
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True, default=str)
    for name in series:
        block = result["series"][name]["monte_carlo"]
        print(name, "mean$", result["series"][name]["mean"],
              "| p95 dd", block["max_drawdown_pct_percentiles"]["p95"],
              "| P(below)", block["probability_below_start_pct"],
              "| p05", block["ending_balance_percentiles"]["p05"])


if __name__ == "__main__":
    main()
