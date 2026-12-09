"""Bounded, research-only optimizer for the six existing strategy strength thresholds.

The optimizer selects candidates on a chronological validation window and scores
once on an untouched final holdout. It never writes application configuration.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from historical_validation import walk_forward_evaluate
from strategy_config_store import STRATEGY_IDS

SEARCH_VALUES = (0, 1, 2, 3)
MIN_VALIDATION_TRADES = 30
MIN_HOLDOUT_TRADES = 30


def _load_candles(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"timestamp", "open", "high", "low", "close"}
        if not required.issubset(set(reader.fieldnames or [])):
            raise ValueError("strategy_csv_missing_required_columns")
        for raw in reader:
            row = {"timestamp": int(raw["timestamp"])}
            for key in ("open", "high", "low", "close"):
                row[key] = float(raw[key])
            if raw.get("volume", "").strip():
                row["volume"] = float(raw["volume"])
            rows.append(row)
    return rows


def _score(metrics: dict[str, Any]) -> float | None:
    expectancy = metrics.get("expectancy_bps")
    drawdown = metrics.get("max_drawdown_bps")
    count = metrics.get("closed_trades", 0)
    if (not isinstance(expectancy, (int, float)) or not math.isfinite(expectancy)
            or not isinstance(drawdown, (int, float)) or not math.isfinite(drawdown)
            or count < MIN_VALIDATION_TRADES):
        return None
    # Penalize drawdown without rewarding a low sample count.
    return float(expectancy) - 0.25 * float(drawdown) / math.sqrt(max(1, count))


def optimize_strategy_parameters(
    candles: list[dict[str, Any]], symbol: str, timeframe: str, market: str,
    round_trip_cost_bps: float, current_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Tune only existing minimum_strength fields; no new strategy or model is added."""
    if not isinstance(candles, list) or not 240 <= len(candles) <= 2000:
        raise ValueError("strategy_optimizer_requires_240_to_2000_candles")
    if isinstance(round_trip_cost_bps, bool) or not isinstance(round_trip_cost_bps, (int, float)):
        raise ValueError("strategy_optimizer_explicit_cost_required")
    if not math.isfinite(float(round_trip_cost_bps)) or not 0 <= float(round_trip_cost_bps) <= 500:
        raise ValueError("strategy_optimizer_cost_invalid")

    from strategy_config_store import _defaults
    base = current_config or _defaults()
    config_source = "provided_saved_configuration" if current_config else "safe_defaults"
    config = {
        "global": dict(base["global"]),
        "strategies": {key: dict(value) for key, value in base["strategies"].items()},
    }
    # Validation sees bars 60%-80%; the final 20% is held untouched until selection ends.
    validation_cut = int(len(candles) * 0.80)
    validation_data = candles[:validation_cut]
    holdout_data = candles[validation_cut:]
    if len(validation_data) < 180 or len(holdout_data) < 48:
        raise ValueError("strategy_optimizer_chronological_windows_too_small")

    def evaluate(data, cfg, split):
        return walk_forward_evaluate(
            data, symbol, timeframe, market=market, split_ratio=split,
            round_trip_cost_bps=float(round_trip_cost_bps), strategy_config=cfg,
        )

    baseline_validation = evaluate(validation_data, config, 0.75)
    baseline_holdout = evaluate(candles, config, 0.80)
    validation_by_key = {row["strategy_key"]: row for row in baseline_validation["results"]}
    holdout_by_key = {row["strategy_key"]: row for row in baseline_holdout["results"]}
    changes = []
    candidate_config = {
        "global": dict(config["global"]),
        "strategies": {key: dict(value) for key, value in config["strategies"].items()},
    }

    for key in STRATEGY_IDS:
        current_strength = int(config["strategies"][key]["minimum_strength"])
        baseline_score = _score(validation_by_key[key])
        if baseline_score is None:
            changes.append({
                "strategy_key": key, "status": "blocked_insufficient_validation_samples",
                "current_minimum_strength": current_strength, "candidate_minimum_strength": current_strength,
                "validation_samples": validation_by_key[key].get("closed_trades", 0),
            })
            continue
        candidates = []
        for threshold in SEARCH_VALUES:
            trial = {
                "global": dict(config["global"]),
                "strategies": {name: dict(value) for name, value in config["strategies"].items()},
            }
            trial["strategies"][key]["minimum_strength"] = threshold
            report = evaluate(validation_data, trial, 0.75)
            metrics = next(row for row in report["results"] if row["strategy_key"] == key)
            score = _score(metrics)
            if score is not None:
                candidates.append((score, threshold, metrics))
        if not candidates:
            changes.append({
                "strategy_key": key, "status": "blocked_no_qualified_candidate",
                "current_minimum_strength": current_strength, "candidate_minimum_strength": current_strength,
            })
            continue
        best_score, best_threshold, best_metrics = max(candidates, key=lambda item: (item[0], -abs(item[1] - current_strength)))
        improvement = best_score - baseline_score
        # Require a material validation improvement; do not change the baseline config in-place.
        if best_threshold == current_strength or improvement < max(1.0, abs(baseline_score) * 0.05):
            changes.append({
                "strategy_key": key, "status": "hold_no_material_validation_improvement",
                "current_minimum_strength": current_strength, "candidate_minimum_strength": current_strength,
                "validation_samples": best_metrics["closed_trades"],
                "validation_score_improvement": round(improvement, 6),
            })
            continue
        candidate_config["strategies"][key]["minimum_strength"] = best_threshold
        holdout_trial = evaluate(candles, candidate_config, 0.80)
        candidate_holdout = next(row for row in holdout_trial["results"] if row["strategy_key"] == key)
        baseline_hold = holdout_by_key[key]
        holdout_samples = int(candidate_holdout.get("closed_trades", 0))
        baseline_hold_score = _score(baseline_hold)
        candidate_hold_score = _score(candidate_holdout)
        # Untouched holdout is a final reject gate only; it never selects parameters.
        holdout_pass = (
            holdout_samples >= MIN_HOLDOUT_TRADES
            and candidate_hold_score is not None
            and baseline_hold_score is not None
            and candidate_hold_score > baseline_hold_score
            and candidate_holdout["expectancy_bps"] > 0
            and candidate_holdout["max_drawdown_bps"] <= max(0.0, baseline_hold["max_drawdown_bps"]) * 1.10
        )
        if not holdout_pass:
            candidate_config["strategies"][key]["minimum_strength"] = current_strength
        changes.append({
            "strategy_key": key,
            "status": "candidate_passed_holdout_research_only" if holdout_pass else "rejected_by_untouched_holdout",
            "current_minimum_strength": current_strength,
            "candidate_minimum_strength": best_threshold if holdout_pass else current_strength,
            "validation_samples": best_metrics["closed_trades"],
            "validation_expectancy_bps": best_metrics["expectancy_bps"],
            "validation_score_improvement": round(improvement, 6),
            "holdout_samples": holdout_samples,
            "baseline_holdout_expectancy_bps": baseline_hold.get("expectancy_bps"),
            "candidate_holdout_expectancy_bps": candidate_holdout.get("expectancy_bps"),
            "holdout_used_for_tuning": False,
        })

    accepted = [row for row in changes if row["status"] == "candidate_passed_holdout_research_only"]
    return {
        "status": "candidates_available" if accepted else "no_qualified_parameter_changes",
        "symbol": symbol.upper(), "timeframe": timeframe, "market": market,
        "configuration_baseline": config_source,
        "base_config_revision": base.get("revision") if isinstance(base.get("revision"), int) else None,
        "account_mode": "research_dataset_unverified",
        "data_provenance": "caller_supplied_ohlc_not_broker_verified",
        "data_rows": len(candles),
        "validation_window": {"bars": len(validation_data), "chronological_fraction": "60%-80%"},
        "untouched_holdout": {"bars": len(holdout_data), "chronological_fraction": "80%-100%"},
        "round_trip_cost_bps": float(round_trip_cost_bps),
        "cost_source": "caller_supplied_estimate_not_broker_reconciled",
        "changes": changes,
        "candidate_config": candidate_config,
        "approval_required": True,
        "approval_eligible": False,
        "approval_block_reason": "Broker-verified Demo provenance and complete Exness cost reconciliation are required before this research candidate can enter the existing Demo approval queue.",
        "production_settings_changed": False,
        "real_data_used": False,
        "real_trading_enabled": False,
        "orders_sent": False,
        "execution": "research_only_no_orders_sent",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candles", required=True, type=Path)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--timeframe", required=True)
    parser.add_argument("--market", required=True, choices=("forex", "metals", "energies", "indices", "crypto"))
    parser.add_argument("--round-trip-cost-bps", required=True, type=float)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = optimize_strategy_parameters(
        _load_candles(args.candles), args.symbol, args.timeframe, args.market,
        args.round_trip_cost_bps,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(args.output.suffix + ".tmp")
    temporary.write_text(json.dumps(result, indent=2, sort_keys=True, allow_nan=False), encoding="utf-8")
    temporary.replace(args.output)
    print(json.dumps({"status": result["status"], "qualified_changes": sum(
        row["status"] == "candidate_passed_holdout_research_only" for row in result["changes"]
    ), "approval_eligible": False, "orders_sent": False}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
