"""Staged comparison of engine A (the project's backtester) and engine B (vectorbt).

The order of the stages is deliberate: identity of inputs, then signals, then execution,
then gross return, then cost, and only then aggregate statistics. A failure in an earlier
stage is reported as a failure and is not explained away by a later stage agreeing.

Agreement criteria, fixed before the run:
  * trade keys (strategy + entry bar) identical, both directions of the set difference empty;
  * direction identical for every matched trade;
  * entry and exit price identical to floating-point tolerance (1e-9 relative);
  * gross return per trade identical to 1e-8 bps;
  * net return per trade identical to 1e-8 bps once each engine's own cost rule is applied
    to its own gross number (engine A: fixed bps; engine B: vectorbt's percentage fees, and
    separately the same fixed bps for the cost-semantics check);
  * pooled paired difference in expectancy: |mean| <= 0.01 bps and its 95% CI inside +/-0.05 bps.
"""
from __future__ import annotations

import json
import math
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"

UNIVERSE = json.loads((HERE / "universe.json").read_text())
COSTS = json.loads((HERE / "frozen_costs.json").read_text())
STRATEGIES = (
    "ema_directional_efficiency_trend", "donchian_atr_breakout", "bollinger_rsi_mean_reversion",
    "macd_roc_momentum", "volatility_expansion", "liquidity_sweep_reversal",
)

PRICE_RTOL = 1e-9
GROSS_TOL = 1e-8
NET_TOL = 1e-8
MEAN_MARGIN = 0.01
CI_MARGIN = 0.05


def metrics(values: list[float]) -> dict:
    if not values:
        return {"trades": 0, "win_rate": None, "expectancy_bps": None, "profit_factor": None,
                "max_drawdown_bps": None, "net_bps": None}
    wins = [v for v in values if v > 0]
    losses = [v for v in values if v < 0]
    equity = peak = drawdown = 0.0
    for value in values:
        equity += value
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    gross_loss = abs(sum(losses))
    return {
        "trades": len(values),
        "win_rate": round(len(wins) / len(values), 6),
        "expectancy_bps": round(sum(values) / len(values), 8),
        "profit_factor": (round(sum(wins) / gross_loss, 6) if gross_loss else None),
        "max_drawdown_bps": round(drawdown, 6),
        "net_bps": round(sum(values), 6),
    }


def ci(values: list[float], rng: random.Random, resamples: int = 4000) -> dict:
    """Mean of the paired differences with a t interval and a bootstrap percentile interval."""
    if len(values) < 2:
        return {"mean": None, "sd": None, "t_ci": [None, None], "bootstrap_ci": [None, None]}
    import numpy as np
    array = np.asarray(values, dtype=float)
    mean = float(array.mean())
    sd = float(array.std(ddof=1))
    half = 1.96 * sd / math.sqrt(array.size)
    generator = np.random.default_rng(20261219)
    draws = generator.choice(array, size=(resamples, array.size), replace=True).mean(axis=1)
    low, high = np.percentile(draws, [2.5, 97.5])
    return {
        "mean": round(mean, 8), "sd": round(sd, 6), "n": int(array.size),
        "t_ci": [round(mean - half, 8), round(mean + half, 8)],
        "bootstrap_ci": [round(float(low), 8), round(float(high), 8)],
    }


def load(symbol: str) -> tuple[dict, dict]:
    a = json.loads((RESULTS / f"engine_a_{symbol}.json").read_text())
    b = json.loads((RESULTS / f"engine_b_{symbol}.json").read_text())
    return a, b


def main() -> None:
    rng = random.Random(20261219)
    frozen_cost = COSTS["instruments"]
    levels = ["0.0", "5.0"]
    report = {
        "engines": {"A": "backend/historical_validation.walk_forward_evaluate code path (project)",
                    "B": "vectorbt from_signals on an open/close two-tick series"},
        "criteria": {"price_rtol": PRICE_RTOL, "gross_tol_bps": GROSS_TOL, "net_tol_bps": NET_TOL,
                     "mean_margin_bps": MEAN_MARGIN, "ci_margin_bps": CI_MARGIN},
        "per_instrument": [], "cost_levels": {}, "stages": {},
    }

    pooled: dict[str, dict[str, list[float]]] = {}
    all_levels = ["frozen"] + levels
    for level in all_levels:
        pooled[level] = {"A": [], "B_vbt": [], "B_fixed": [], "delta_vbt": [], "delta_fixed": []}

    data_ok = True
    signal_mismatch_total = 0
    signal_comparisons = 0
    key_mismatch_total = 0
    direction_mismatch_total = 0
    price_violations = 0
    gross_violations = 0
    net_violations_fixed = 0
    max_price_rel = 0.0
    max_gross_diff = 0.0
    max_net_diff_fixed = 0.0
    max_net_diff_vbt = 0.0
    fee_semantics: list[float] = []

    for item in UNIVERSE["instruments"]:
        symbol = item["symbol"]
        a, b = load(symbol)
        level = str(frozen_cost[symbol])

        data_same = a["data_sha256"] == b["data_sha256"]
        config_same = a["config_sha256"] == b["config_sha256"]
        data_ok = data_ok and data_same and config_same

        # Stage 2: raw signals, per bar, per strategy.
        signal_mismatches = {}
        for key in STRATEGIES:
            pairs = list(zip(a["signals"][key], b["signals"][key]))
            bad = sum(1 for x, y in pairs if x != y)
            signal_comparisons += len(pairs)
            signal_mismatch_total += bad
            signal_mismatches[key] = bad

        # Stage 3-5: trade ledgers.
        ledger_a = {(t["strategy"], t["entry_timestamp"]): t for t in a["trades"]}
        ledger_b = {}
        for key, trades in b["trades_by_cost"][level].items():
            for trade in trades:
                ledger_b[(trade["strategy"], trade["entry_timestamp"])] = trade
        only_a = set(ledger_a) - set(ledger_b)
        only_b = set(ledger_b) - set(ledger_a)
        key_mismatch_total += len(only_a) + len(only_b)

        entry_prices = []
        gross_a, gross_b = [], []
        for key in sorted(set(ledger_a) & set(ledger_b)):
            ta, tb = ledger_a[key], ledger_b[key]
            if ta["direction"] != tb["direction"]:
                direction_mismatch_total += 1
                continue
            for pa, pb in ((ta["entry_price"], tb["entry_price"]), (ta["exit_price"], tb["exit_price"])):
                relative = abs(pa - pb) / max(abs(pa), abs(pb), 1e-12)
                max_price_rel = max(max_price_rel, relative)
                if relative > PRICE_RTOL:
                    price_violations += 1
            difference = abs(ta["gross_bps"] - tb["gross_bps"])
            max_gross_diff = max(max_gross_diff, difference)
            if difference > GROSS_TOL:
                gross_violations += 1
            entry_prices.append((ta, tb))
            gross_a.append(ta["gross_bps"])
            gross_b.append(tb["gross_bps"])

        instrument_levels = {}
        for label in all_levels:
            cost = float(frozen_cost[symbol]) if label == "frozen" else float(label)
            trades_b = b["trades_by_cost"][level] if label == "frozen" else b["trades_by_cost"][label]
            ledger_level_b = {(t["strategy"], t["entry_timestamp"]): t for trades in trades_b.values() for t in trades}
            net_a, net_b_vbt, net_b_fixed = [], [], []
            for key in sorted(set(ledger_a) & set(ledger_level_b)):
                ta, tb = ledger_a[key], ledger_level_b[key]
                value_a = ta["gross_bps"] - cost
                net_a.append(value_a)
                net_b_fixed.append(tb["gross_bps"] - cost)
                net_b_vbt.append(tb["net_bps_vectorbt"])
                if abs(value_a - (tb["gross_bps"] - cost)) > NET_TOL:
                    net_violations_fixed += 1
                max_net_diff_fixed = max(max_net_diff_fixed, abs(value_a - (tb["gross_bps"] - cost)))
                max_net_diff_vbt = max(max_net_diff_vbt, abs(value_a - tb["net_bps_vectorbt"]))
                fee_semantics.append(tb["net_bps_vectorbt"] - (tb["gross_bps"] - cost))
            delta_vbt = [x - y for x, y in zip(net_a, net_b_vbt)]
            delta_fixed = [x - y for x, y in zip(net_a, net_b_fixed)]
            pooled[label]["A"].extend(net_a)
            pooled[label]["B_vbt"].extend(net_b_vbt)
            pooled[label]["B_fixed"].extend(net_b_fixed)
            pooled[label]["delta_vbt"].extend(delta_vbt)
            pooled[label]["delta_fixed"].extend(delta_fixed)
            instrument_levels[label] = {
                "cost_bps": cost,
                "A": metrics(net_a), "B_vectorbt_fees": metrics(net_b_vbt), "B_fixed_bps": metrics(net_b_fixed),
                "delta_mean_vbt": round(sum(delta_vbt) / len(delta_vbt), 8) if delta_vbt else None,
                "delta_mean_fixed": round(sum(delta_fixed) / len(delta_fixed), 8) if delta_fixed else None,
            }

        report["per_instrument"].append({
            "symbol": symbol, "market": item["market"], "bars": a["bars"],
            "out_of_sample_bars": a["out_of_sample_bars"],
            "data_sha256": a["data_sha256"][:16], "data_identical": data_same, "config_identical": config_same,
            "signal_comparisons": signal_comparisons // len(UNIVERSE["instruments"]),
            "signal_mismatches": signal_mismatches,
            "trades_A": len(ledger_a), "trades_B": len(ledger_b),
            "only_A": len(only_a), "only_B": len(only_b),
            "direction_mismatches": direction_mismatch_total,
            "levels": instrument_levels,
            "published_function_check": a["published_function_check"],
        })

    report["stages"] = {
        "1_inputs": {"data_hashes_identical": data_ok},
        "2_signals": {"comparisons": signal_comparisons, "mismatches": signal_mismatch_total},
        "3_execution": {"trade_key_mismatches": key_mismatch_total,
                        "direction_mismatches": direction_mismatch_total,
                        "price_violations": price_violations,
                        "max_relative_price_difference": max_price_rel},
        "4_gross": {"violations": gross_violations, "max_abs_difference_bps": max_gross_diff},
        "5_cost": {"fixed_cost_rule_violations": net_violations_fixed,
                   "max_abs_difference_bps_fixed_cost": max_net_diff_fixed,
                   "max_abs_difference_bps_vectorbt_fees": max_net_diff_vbt,
                   "vectorbt_fee_minus_fixed_bps_mean": round(sum(fee_semantics) / len(fee_semantics), 6) if fee_semantics else None,
                   "vectorbt_fee_minus_fixed_bps_max_abs": round(max((abs(x) for x in fee_semantics), default=0.0), 6)},
    }

    pooled_report = {}
    for label, bucket in pooled.items():
        delta = bucket["delta_vbt"]
        delta_fixed = bucket["delta_fixed"]
        pooled_report[label] = {
            "A": metrics(bucket["A"]), "B_vectorbt_fees": metrics(bucket["B_vbt"]), "B_fixed_bps": metrics(bucket["B_fixed"]),
            "paired_delta_vectorbt": ci(delta, rng),
            "paired_delta_fixed": ci(delta_fixed, rng),
        }
    report["pooled"] = pooled_report

    # Verdict: every identity stage must pass and the pooled paired difference must sit inside
    # the pre-declared margin, for the frozen cost level.
    identity_pass = (data_ok and signal_mismatch_total == 0 and key_mismatch_total == 0
                     and direction_mismatch_total == 0 and price_violations == 0
                     and gross_violations == 0 and net_violations_fixed == 0)
    frozen_delta = pooled_report["frozen"]["paired_delta_fixed"]
    within_margin = (frozen_delta["mean"] is not None
                     and abs(frozen_delta["mean"]) <= MEAN_MARGIN
                     and frozen_delta["t_ci"][0] is not None
                     and frozen_delta["t_ci"][0] >= -CI_MARGIN and frozen_delta["t_ci"][1] <= CI_MARGIN)
    report["verdict"] = {
        "identity_and_accounting": "PASS" if identity_pass else "FAIL",
        "pooled_difference_within_margin": "PASS" if within_margin else "FAIL",
        "overall": "AGREE" if (identity_pass and within_margin) else "DISAGREE",
    }

    (RESULTS / "comparison.json").write_text(json.dumps(report, indent=2) + "\n")

    lines = ["# Engine A vs engine B (vectorbt) - staged comparison", "",
             f"Verdict: **{report['verdict']['overall']}**", "",
             "| instrument | bars OOS | trades A | trades B | only A | only B | signal mismatches | mean net A (bps) | mean net B (bps) | delta mean | delta 95% CI |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for row in report["per_instrument"]:
        level = row["levels"]["frozen"]
        delta = pooled_report["frozen"]
        lines.append("| {symbol} | {oos} | {ta} | {tb} | {oa} | {ob} | {sm} | {ea} | {eb} | {dm} | - |".format(
            symbol=row["symbol"], oos=row["out_of_sample_bars"], ta=row["trades_A"], tb=row["trades_B"],
            oa=row["only_A"], ob=row["only_B"], sm=sum(row["signal_mismatches"].values()),
            ea=level["A"]["expectancy_bps"], eb=level["B_fixed_bps"]["expectancy_bps"],
            dm=level["delta_mean_fixed"]))
    frozen_pool = pooled_report["frozen"]
    lines.append("| **pooled** | - | {ta} | {tb} | - | - | {sm} | {ea} | {eb} | {dm} | [{lo}, {hi}] |".format(
        ta=frozen_pool["A"]["trades"], tb=frozen_pool["B_fixed_bps"]["trades"],
        sm=signal_mismatch_total, ea=frozen_pool["A"]["expectancy_bps"],
        eb=frozen_pool["B_fixed_bps"]["expectancy_bps"], dm=frozen_pool["paired_delta_fixed"]["mean"],
        lo=frozen_pool["paired_delta_fixed"]["t_ci"][0], hi=frozen_pool["paired_delta_fixed"]["t_ci"][1]))
    lines += ["", "Stages: " + json.dumps(report["stages"], ensure_ascii=False)]
    (RESULTS / "comparison.md").write_text("\n".join(lines) + "\n")
    print(json.dumps(report["verdict"], indent=2))
    print("signal comparisons", signal_comparisons, "mismatches", signal_mismatch_total)
    print("key mismatches", key_mismatch_total, "direction", direction_mismatch_total,
          "price", price_violations, "gross", gross_violations, "net_fixed", net_violations_fixed)
    print("pooled frozen:", frozen_pool["A"]["trades"], frozen_pool["A"]["expectancy_bps"],
          frozen_pool["B_fixed_bps"]["expectancy_bps"], frozen_pool["paired_delta_fixed"])


if __name__ == "__main__":
    main()
