"""Conservative, validation-only engine weight proposal generator.

This emits candidates for human review. It never edits the engine config, uses
holdout for tuning, changes the active engine count, or submits broker orders.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

ENGINE_ALIASES = {
    "chronosbolttiny": "chronos_bolt_tiny",
    "chronos2": "chronos_2",
    "granitettmr2": "granite_ttm_r2",
    "kronosmini": "kronos_mini",
    "toto2022m": "toto_2_22m",
    "toto2022m": "toto_2_22m",
    "toto204m": "toto_2_4m",
    "toto204m": "toto_2_4m",
    "tirex": "tirex",
    "sundialbase128m": "sundial_base_128m",
}
APPROVED = set(ENGINE_ALIASES.values())


def canonical_engine(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    key = re.sub(r"[^a-z0-9]", "", value.lower())
    return ENGINE_ALIASES.get(key)


def build_proposals(report: dict[str, Any], minimum_validation_samples: int = 10) -> dict[str, Any]:
    if not isinstance(report, dict) or not isinstance(report.get("groups"), list):
        raise ValueError("forecast_benchmark_groups_missing")
    if isinstance(minimum_validation_samples, bool) or not isinstance(minimum_validation_samples, int) or minimum_validation_samples < 5:
        raise ValueError("minimum_validation_samples_invalid")

    cohorts: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for item in report["groups"]:
        if not isinstance(item, dict) or not isinstance(item.get("cohort"), dict):
            continue
        cohort = item["cohort"]
        account_mode = cohort.get("account_mode")
        engine = canonical_engine(cohort.get("model"))
        validation = item.get("validation")
        holdout = item.get("holdout")
        if (account_mode not in {"demo", "real"} or engine not in APPROVED
                or not isinstance(validation, dict) or not isinstance(holdout, dict)):
            continue
        samples = validation.get("samples")
        directional_samples = validation.get("directional_samples")
        mae = validation.get("mae")
        smape = validation.get("smape_pct")
        direction = validation.get("directional_accuracy_pct")
        if (isinstance(samples, bool) or not isinstance(samples, int) or samples < 0
                or isinstance(directional_samples, bool) or not isinstance(directional_samples, int)
                or directional_samples < minimum_validation_samples
                or not all(isinstance(x, (int, float)) and math.isfinite(x) for x in (mae, smape, direction))
                or mae < 0 or smape < 0 or not 0 <= direction <= 100):
            continue
        key = (account_mode, *tuple(str(cohort.get(field, "unknown")) for field in
                    ("symbol", "timeframe", "horizon_candles", "market_regime")))
        score = (direction / 100.0) / (1.0 + smape / 100.0)
        proposals_for_engine = {
            "engine": engine,
            "validation_samples": samples,
            "validation_directional_samples": directional_samples,
            "validation_mae": float(mae),
            "validation_smape_pct": float(smape),
            "validation_directional_accuracy_pct": float(direction),
            "validation_score": score,
            "holdout_samples_report_only": int(holdout.get("samples", 0) or 0),
            "holdout_directional_samples_report_only": int(holdout.get("directional_samples", 0) or 0),
        }
        cohorts.setdefault(key, []).append(proposals_for_engine)

    proposals = []
    for key, candidates in sorted(cohorts.items()):
        # Do not compare engines unless at least two approved engines share this exact cohort.
        if len(candidates) < 2:
            continue
        mean_score = sum(row["validation_score"] for row in candidates) / len(candidates)
        if not math.isfinite(mean_score) or mean_score <= 0:
            continue
        entries = []
        for row in sorted(candidates, key=lambda x: x["engine"]):
            relative = row["validation_score"] / mean_score
            multiplier = max(0.90, min(1.10, 1.0 + 0.10 * (relative - 1.0)))
            entries.append({**row, "proposed_weight_multiplier": round(multiplier, 4)})
        proposals.append({
            "cohort": {
                "account_mode": key[0], "symbol": key[1], "timeframe": key[2],
                "horizon_candles": key[3], "market_regime": key[4],
            },
            "basis": "validation_only_matched_cohort",
            "engines_compared": len(entries),
            "candidates": entries,
            "holdout_used_for_proposal": False,
            "configuration_changed": False,
        })

    return {
        "status": "available" if proposals else "insufficient_matched_validation_evidence",
        "minimum_validation_samples": minimum_validation_samples,
        "cohort_count": len(proposals),
        "proposals": proposals,
        "approved_engine_universe_only": True,
        "ninth_engine_added": False,
        "production_weights_changed": False,
        "holdout_used_for_tuning": False,
        "orders_sent": False,
        "warning": "These are bounded research candidates, not validated improvements or production configuration changes.",
    }


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--benchmark", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--minimum-validation-samples", type=int, default=10)
    args = parser.parse_args()
    report = json.loads(args.benchmark.read_text(encoding="utf-8"))
    result = build_proposals(report, args.minimum_validation_samples)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(args.output.suffix + ".tmp")
    temporary.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(args.output)
    print(json.dumps({"status": result["status"], "cohort_count": result["cohort_count"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
