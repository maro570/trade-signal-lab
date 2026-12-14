#!/usr/bin/env python3
"""Offline, read-only, chronological benchmark for the existing forecast journal.

This tool never calls Exness, changes engine weights, creates signals, or places orders.
It evaluates each symbol/timeframe/horizon/regime/model cohort separately.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable


DEFAULT_DB = Path(__file__).resolve().parents[1] / "backend" / "data" / "forecast_monitor.sqlite3"
GROUP_FIELDS = ("account_mode", "symbol", "timeframe", "horizon_candles", "market_regime", "model")


def _read_rows(db_path: Path) -> list[dict[str, Any]]:
    if not db_path.is_file():
        raise FileNotFoundError(f"Forecast journal not found: {db_path}")
    uri = db_path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        tables = {row["name"] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "forecast_observations" not in tables:
            raise ValueError("forecast_observations table is missing")
        columns = {row["name"] for row in conn.execute(
            "PRAGMA table_info(forecast_observations)")}
        required = {"account_mode", "ensemble_complete", "symbol", "timeframe",
                    "model", "horizon_candles", "origin_close", "forecast_close",
                    "actual_close", "created_at", "resolved_at"}
        missing = sorted(required - columns)
        if missing:
            raise ValueError("forecast journal schema missing: " + ",".join(missing))
        regime_expr = "market_regime" if "market_regime" in columns else "'unknown' AS market_regime"
        target_expr = "target_timestamp" if "target_timestamp" in columns else "NULL AS target_timestamp"
        query = f"""SELECT symbol,timeframe,model,horizon_candles,origin_close,
                           forecast_close,actual_close,created_at,resolved_at,
                           account_mode,ensemble_complete,{target_expr},{regime_expr}
                    FROM forecast_observations
                    WHERE actual_close IS NOT NULL
                    ORDER BY COALESCE(target_timestamp,resolved_at,created_at) ASC"""
        return [dict(row) for row in conn.execute(query)]
    finally:
        conn.close()


def _valid_row(row: dict[str, Any]) -> bool:
    try:
        values = [float(row[k]) for k in ("origin_close", "forecast_close", "actual_close")]
        horizon = int(row["horizon_candles"])
        return (all(math.isfinite(v) and v > 0 for v in values)
                and 1 <= horizon <= 12
                and row.get("timeframe") in {"1m", "5m", "15m", "30m", "1h", "4h"}
                and all(str(row.get(k, "")).strip() for k in ("symbol", "timeframe", "model")))
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"samples": 0, "directional_samples": 0, "non_directional_samples": 0,
                "mae": None, "smape_pct": None, "directional_accuracy_pct": None}
    errors: list[float] = []
    smapes: list[float] = []
    directional_rows = []
    for row in rows:
        origin = float(row["origin_close"])
        forecast = float(row["forecast_close"])
        actual = float(row["actual_close"])
        errors.append(abs(forecast - actual))
        denom = abs(forecast) + abs(actual)
        if denom > 1e-15:
            smapes.append(200.0 * abs(forecast - actual) / denom)
        if abs(actual - origin) > 1e-12:
            directional_rows.append((origin, forecast, actual))
    correct = sum((forecast > origin) == (actual > origin)
                  for origin, forecast, actual in directional_rows)
    return {
        "samples": len(rows),
        "directional_samples": len(directional_rows),
        "non_directional_samples": len(rows) - len(directional_rows),
        "mae": round(sum(errors) / len(errors), 10),
        "smape_pct": round(sum(smapes) / len(smapes), 6) if smapes else None,
        "directional_accuracy_pct": (
            round(100.0 * correct / len(directional_rows), 4) if directional_rows else None
        ),
    }


def chronological_split(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """60/20/20 time-ordered split. Holdout is report-only and never tuned against."""
    ordered = sorted(rows, key=lambda r: (
        int(r.get("target_timestamp") or r.get("resolved_at") or r.get("created_at") or 0),
        int(r.get("created_at") or 0)))
    n = len(ordered)
    train_end = int(n * 0.60)
    validation_end = int(n * 0.80)
    return {
        "train": ordered[:train_end],
        "validation": ordered[train_end:validation_end],
        "holdout": ordered[validation_end:],
    }




def rolling_origin_splits(
    rows: list[dict[str, Any]], *, initial_train_size: int = 30,
    horizon: int = 5, step: int | None = None, max_windows: int = 5,
) -> list[dict[str, list[dict[str, Any]]]]:
    """Build expanding, time-ordered folds with disjoint future validation windows."""
    values = (initial_train_size, horizon, max_windows)
    if any(isinstance(value, bool) or not isinstance(value, int) or value < 1 for value in values):
        raise ValueError("rolling_origin_sizes_must_be_positive_integers")
    step_size = horizon if step is None else step
    if isinstance(step_size, bool) or not isinstance(step_size, int) or step_size < horizon:
        raise ValueError("step_must_be_at_least_horizon")
    ordered = sorted(rows, key=lambda r: (
        int(r.get("target_timestamp") or r.get("resolved_at") or r.get("created_at") or 0),
        int(r.get("created_at") or 0),
    ))
    timestamps = [
        int(row.get("target_timestamp") or row.get("resolved_at") or row.get("created_at") or 0)
        for row in ordered
    ]
    unique_times = sorted(set(timestamps))
    starts = list(range(initial_train_size, len(unique_times) - horizon + 1, step_size))
    if max_windows and len(starts) > max_windows:
        starts = starts[-max_windows:]
    folds = []
    for start in starts:
        train_cutoff = unique_times[start]
        validation_end = unique_times[start + horizon - 1]
        train = [row for row, stamp in zip(ordered, timestamps) if stamp < train_cutoff]
        validation = [row for row, stamp in zip(ordered, timestamps)
                      if train_cutoff <= stamp <= validation_end]
        if train and validation:
            folds.append({"train": train, "validation": validation})
    return folds

def evaluate_rows(rows: Iterable[dict[str, Any]], minimum_samples: int = 30) -> dict[str, Any]:
    source_rows = [dict(row) for row in rows]
    verified = [
        row for row in source_rows
        if row.get("ensemble_complete") in (1, True)
        and row.get("account_mode") in {"demo", "real"}
    ]
    unverified_rows = len(source_rows) - len(verified)
    valid = [row for row in verified if _valid_row(row)]
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for row in valid:
        key = tuple(row.get(field) if row.get(field) not in (None, "") else "unknown"
                    for field in GROUP_FIELDS)
        groups.setdefault(key, []).append(row)

    reports = []
    for key, cohort in sorted(groups.items(), key=lambda item: tuple(map(str, item[0]))):
        splits = chronological_split(cohort)
        cohort_metrics = metrics(cohort)
        directional_samples = cohort_metrics["directional_samples"]
        reports.append({
            "cohort": dict(zip(GROUP_FIELDS, key)),
            "eligible_for_comparison": directional_samples >= minimum_samples,
            "eligibility_reason": None if directional_samples >= minimum_samples else "insufficient_directional_samples",
            "total": cohort_metrics,
            "train": metrics(splits["train"]),
            "validation": metrics(splits["validation"]),
            "holdout": metrics(splits["holdout"]),
            "rolling_origin": [
                {
                    "fold": index + 1,
                    "train_samples": len(fold["train"]),
                    "validation": metrics(fold["validation"]),
                    "train_through": max(int(row.get("target_timestamp") or row.get("resolved_at") or row.get("created_at") or 0) for row in fold["train"]),
                    "validation_from": min(int(row.get("target_timestamp") or row.get("resolved_at") or row.get("created_at") or 0) for row in fold["validation"]),
                    "holdout_used_for_tuning": False,
                }
                for index, fold in enumerate(rolling_origin_splits(cohort))
            ],
            "holdout_policy": "untouched_report_only_no_parameter_tuning",
        })
    return {
        "schema_version": 2,
        "created_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": "forecast_observations_read_only",
        "rows_seen": len(source_rows),
        "verified_rows": len(verified),
        "unverified_rows": unverified_rows,
        "valid_rows": len(valid),
        "invalid_rows": len(verified) - len(valid),
        "minimum_samples": minimum_samples,
        "grouping": list(GROUP_FIELDS),
        "groups": reports,
        "engine_count_changed": False,
        "engine_weights_changed": False,
        "orders_sent": False,
        "warning": "Only complete eight-engine batches with explicit Demo/Real provenance are eligible. Legacy/unverified rows are preserved but excluded; flat outcomes are excluded from directional accuracy. Forecast accuracy is not trading profitability, and cohorts are not pooled across accounts, symbols, timeframes, horizons, regimes, or models.",
    }


def _log_mlflow(report: dict[str, Any]) -> None:
    tracking_uri = os.getenv("MLFLOW_TRACKING_URI", "").strip()
    if not tracking_uri:
        return
    import mlflow  # Optional and only available in the isolated research image.
    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(os.getenv("MLFLOW_EXPERIMENT_NAME", "trade-signal-lab-forecast"))
    with mlflow.start_run(run_name="chronological-forecast-benchmark"):
        mlflow.log_param("minimum_samples", report["minimum_samples"])
        mlflow.log_param("group_count", len(report["groups"]))
        mlflow.log_metric("valid_rows", report["valid_rows"])
        for index, group in enumerate(report["groups"]):
            prefix = f"group_{index}"
            mlflow.log_param(f"{prefix}_cohort", json.dumps(group["cohort"], sort_keys=True))
            for split in ("train", "validation", "holdout"):
                for metric_name, value in group[split].items():
                    if metric_name != "samples" and isinstance(value, (int, float)):
                        mlflow.log_metric(f"{prefix}_{split}_{metric_name}", value)
        mlflow.log_dict(report, "aggregate_forecast_benchmark.json")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db-path", type=Path, default=Path(os.getenv("TSL_RESEARCH_DB", DEFAULT_DB)))
    parser.add_argument("--output", type=Path, default=Path("research-output/forecast-benchmark.json"))
    parser.add_argument("--minimum-samples", type=int, default=30)
    parser.add_argument("--mlflow", action="store_true", help="Log aggregate metrics only when MLFLOW_TRACKING_URI is set.")
    args = parser.parse_args()
    if args.minimum_samples < 10:
        parser.error("--minimum-samples must be at least 10")
    rows = _read_rows(args.db_path)
    report = evaluate_rows(rows, minimum_samples=args.minimum_samples)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(args.output.suffix + ".tmp")
    temporary.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(args.output)
    if args.mlflow:
        _log_mlflow(report)
    print(json.dumps({k: report[k] for k in ("rows_seen", "valid_rows", "invalid_rows", "minimum_samples")}, sort_keys=True))
    print(f"Report written to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
