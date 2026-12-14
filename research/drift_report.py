#!/usr/bin/env python3
"""Compare sanitized forecast-error samples with Evidently and Page-Hinkley drift checks."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Iterable

METADATA_FIELDS = ("account_mode", "symbol", "timeframe", "horizon_candles", "market_regime", "model")
REQUIRED = (*METADATA_FIELDS, "target_timestamp", "absolute_error", "smape_pct", "direction_correct")


def validate_drift_cohorts(
    reference_cohort: dict, current_cohort: dict, reference_end: int, current_start: int
) -> dict:
    """Require the exact same account/model cohort and strictly later current window."""
    if not isinstance(reference_cohort, dict) or not isinstance(current_cohort, dict):
        raise ValueError("drift_cohort_metadata_required")
    if reference_cohort != current_cohort:
        raise ValueError("drift_samples_must_match_exact_account_cohort")
    if reference_cohort.get("account_mode") not in {"demo", "real"}:
        raise ValueError("drift_account_mode_must_be_demo_or_real")
    if isinstance(reference_end, bool) or isinstance(current_start, bool) or current_start <= reference_end:
        raise ValueError("current_drift_window_must_follow_reference_window")
    return dict(reference_cohort)


def page_hinkley_detect(
    reference_values: Iterable[float], current_values: Iterable[float], *,
    delta: float = 0.25, threshold: float = 8.0,
) -> dict:
    """Detect a sustained upward shift in matured forecast sMAPE; advisory only."""
    reference = [float(value) for value in reference_values]
    current = [float(value) for value in current_values]
    if len(reference) < 30 or len(current) < 30:
        raise ValueError("reference_and_current_require_at_least_30_matured_samples")
    if (not math.isfinite(delta) or delta < 0 or not math.isfinite(threshold) or threshold <= 0
            or any(not math.isfinite(value) or value < 0 for value in reference + current)):
        raise ValueError("smape_values_and_thresholds_must_be_finite_non_negative")
    baseline = sum(reference) / len(reference)
    cumulative = 0.0
    minimum = 0.0
    maximum_statistic = 0.0
    trigger_index = None
    for index, value in enumerate(current):
        cumulative += value - baseline - delta
        minimum = min(minimum, cumulative)
        statistic = cumulative - minimum
        maximum_statistic = max(maximum_statistic, statistic)
        if statistic > threshold:
            trigger_index = index
            break
    return {
        "algorithm": "one_sided_page_hinkley",
        "metric": "smape_pct",
        "baseline_mean": round(baseline, 6),
        "max_statistic": round(maximum_statistic, 6),
        "delta": delta,
        "threshold": threshold,
        "drift_detected": trigger_index is not None,
        "trigger_index": trigger_index,
        "reference_samples": len(reference),
        "current_samples": len(current),
        "advisory_only": True,
        "automatic_model_or_strategy_changes": False,
    }


def _load(path: Path):
    import pandas as pd

    frame = pd.read_csv(path)
    missing = sorted(set(REQUIRED) - set(frame.columns))
    if missing:
        raise ValueError("missing drift columns: " + ",".join(missing))
    if len(frame) < 30:
        raise ValueError("each reference/current sample must contain at least 30 matured forecasts")
    frame = frame.loc[:, list(REQUIRED)].copy()
    for column in ("target_timestamp", "horizon_candles", "absolute_error", "smape_pct", "direction_correct"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.dropna()
    if len(frame) < 30:
        raise ValueError("fewer than 30 valid rows remain after cleaning")
    if (frame["absolute_error"] < 0).any() or (frame["smape_pct"] < 0).any():
        raise ValueError("error metrics cannot be negative")
    if not frame["direction_correct"].isin([0, 1]).all():
        raise ValueError("direction_correct must contain only 0 or 1")
    cohort = {}
    for column in METADATA_FIELDS:
        values = frame[column].dropna().unique().tolist()
        if len(values) != 1 or not str(values[0]).strip():
            raise ValueError("drift_file_must_contain_one_exact_cohort:" + column)
        cohort[column] = str(int(values[0])) if column == "horizon_candles" else str(values[0])
    if cohort["account_mode"] not in {"demo", "real"}:
        raise ValueError("drift_account_mode_must_be_demo_or_real")
    if int(cohort["horizon_candles"]) < 1:
        raise ValueError("drift_horizon_must_be_positive")
    frame["target_timestamp"] = frame["target_timestamp"].astype("int64")
    frame.attrs["cohort"] = cohort
    frame.attrs["target_start"] = int(frame["target_timestamp"].min())
    frame.attrs["target_end"] = int(frame["target_timestamp"].max())
    return frame


def create_report(reference_path: Path, current_path: Path, output_path: Path) -> None:
    from evidently import Report
    from evidently.presets import DataDriftPreset

    reference = _load(reference_path)
    current = _load(current_path)
    cohort = validate_drift_cohorts(
        reference.attrs["cohort"], current.attrs["cohort"],
        reference.attrs["target_end"], current.attrs["target_start"],
    )
    drift = page_hinkley_detect(reference["smape_pct"].tolist(), current["smape_pct"].tolist())
    drift["cohort"] = cohort
    drift["reference_target_end"] = reference.attrs["target_end"]
    drift["current_target_start"] = current.attrs["target_start"]
    metric_columns = ["absolute_error", "smape_pct", "direction_correct"]
    report = Report(metrics=[DataDriftPreset()])
    result = report.run(
        reference_data=reference.loc[:, metric_columns],
        current_data=current.loc[:, metric_columns],
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    result.save_html(str(output_path))
    sidecar = output_path.with_suffix(".page-hinkley.json")
    temporary = sidecar.with_suffix(sidecar.suffix + ".tmp")
    temporary.write_text(json.dumps(drift, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(sidecar)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--current", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    create_report(args.reference, args.current, args.output)
    print(f"Drift report written to {args.output}")
    print(f"Page-Hinkley summary written to {args.output.with_suffix('.page-hinkley.json')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
