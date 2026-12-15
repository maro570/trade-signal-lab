#!/usr/bin/env python3
"""Run the available read-only research reports and build one AI evidence bundle.

This process belongs in the isolated research worker. It never receives broker
credentials, changes production configuration, tunes on holdout, or places orders.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False),
                         encoding="utf-8")
    temporary.replace(path)


def _run_forecast(db_path: Path, output_dir: Path, minimum_samples: int) -> dict[str, Any]:
    if __package__:
        from .forecast_benchmark import _read_rows, evaluate_rows
    else:
        from forecast_benchmark import _read_rows, evaluate_rows

    rows = _read_rows(db_path)
    report = evaluate_rows(rows, minimum_samples=minimum_samples)
    report["status"] = "available" if report["valid_rows"] else "no_verified_rows"
    valid_rows = int(report["valid_rows"])
    report["source_rows"] = "read_only_forecast_journal"
    report["orders_sent"] = False
    _write_json(output_dir / "forecast-benchmark.json", report)
    return {"status": "available", "rows_seen": len(rows),
            "verified_rows": int(report["verified_rows"]),
            "unverified_rows": int(report["unverified_rows"]),
            "valid_rows": valid_rows, "group_count": len(report["groups"])}


def _run_drift(reference: Path | None, current: Path | None, output_dir: Path) -> dict[str, Any]:
    if not reference or not current:
        return {"status": "not_provided"}
    if __package__:
        from .drift_report import _load, create_report
    else:
        from drift_report import _load, create_report

    reference_frame = _load(reference)
    current_frame = _load(current)
    html = output_dir / "forecast-drift.html"
    create_report(reference, current, html)
    summary = {
        "status": "available",
        "report_generated": True,
        "artifact_name": html.name,
        "reference_samples": int(len(reference_frame)),
        "current_samples": int(len(current_frame)),
        "columns": ["account_mode", "symbol", "timeframe", "horizon_candles", "market_regime", "model", "target_timestamp", "absolute_error", "smape_pct", "direction_correct"],
        "cohort": reference_frame.attrs["cohort"],
        "reference_target_end": reference_frame.attrs["target_end"],
        "current_target_start": current_frame.attrs["target_start"],
        "interpretation": "Page-Hinkley is advisory only; the same account/model cohort and a later current window are required.",
    }
    _write_json(output_dir / "evidently-drift-summary.json", summary)
    return summary


def _run_duckdb(source: Path | None, output_dir: Path) -> dict[str, Any]:
    if source is None:
        return {"status": "not_provided"}
    import duckdb

    if not source.is_file() or source.suffix.lower() not in {".csv", ".parquet"}:
        raise ValueError("DuckDB input must be an existing CSV or Parquet file")
    con = duckdb.connect(":memory:")
    try:
        escaped = str(source.resolve()).replace("'", "''")
        reader = "read_parquet" if source.suffix.lower() == ".parquet" else "read_csv_auto"
        relation = f"{reader}('{escaped}')"
        row_count = int(con.execute(f"SELECT COUNT(*) FROM {relation}").fetchone()[0])
        columns = [row[0] for row in con.execute(f"DESCRIBE SELECT * FROM {relation}").fetchall()]
        null_cells = 0
        if columns:
            terms = []
            for index, column in enumerate(columns):
                safe_alias = f"c{index}"
                escaped_column = column.replace('"', '""')
                terms.append(f'COUNT(*) FILTER (WHERE "{escaped_column}" IS NULL) AS "{safe_alias}"')
            values = con.execute(f"SELECT {', '.join(terms)} FROM {relation}").fetchone()
            null_cells = sum(int(value or 0) for value in values)
        summary = {
            "status": "available",
            "rows": row_count,
            "column_count": len(columns),
            "null_cells": null_cells,
            "source_format": source.suffix.lower().lstrip("."),
            "raw_rows_exported": False,
        }
        _write_json(output_dir / "duckdb-quality-summary.json", summary)
        return summary
    finally:
        con.close()


def run_cycle(args: argparse.Namespace) -> dict[str, Any]:
    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    forecast = _run_forecast(args.forecast_db, output_dir, args.minimum_samples)
    forecast_report = json.loads((output_dir / "forecast-benchmark.json").read_text(encoding="utf-8"))
    if __package__:
        from .engine_weight_proposals import build_proposals
    else:
        from engine_weight_proposals import build_proposals
    engine_proposals = build_proposals(forecast_report)
    _write_json(output_dir / "engine-weight-proposals.json", engine_proposals)
    strategy_proposals = {
        "status": "blocked",
        "reason": "Strategy net PnL remains blocked until Exness commission, fee, swap and account-currency semantics are independently verified.",
        "optimization_started": False,
        "production_settings_changed": False,
    }
    _write_json(output_dir / "strategy-proposals.json", strategy_proposals)

    parameter_optimizer = {"status": "not_provided", "optimization_started": False,
                           "production_settings_changed": False, "orders_sent": False}
    if getattr(args, "strategy_candles", None):
        if not all((getattr(args, "strategy_symbol", None), getattr(args, "strategy_timeframe", None),
                    getattr(args, "strategy_market", None), getattr(args, "strategy_cost_bps", None) is not None)):
            raise ValueError("strategy optimizer requires symbol, timeframe, market and explicit round-trip cost")
        if __package__:
            from .strategy_parameter_optimizer import _load_candles, optimize_strategy_parameters
        else:
            from strategy_parameter_optimizer import _load_candles, optimize_strategy_parameters
        saved_strategy_config = None
        if getattr(args, "strategy_config", None):
            saved_strategy_config = json.loads(args.strategy_config.read_text(encoding="utf-8"))
        parameter_optimizer = optimize_strategy_parameters(
            _load_candles(args.strategy_candles), args.strategy_symbol,
            args.strategy_timeframe, args.strategy_market, args.strategy_cost_bps,
            current_config=saved_strategy_config)
    _write_json(output_dir / "strategy-parameter-optimizer.json", parameter_optimizer)
    drift = _run_drift(args.drift_reference, args.drift_current, output_dir)
    statsforecast = {"status": "not_provided"}
    if args.statsforecast_input:
        if __package__:
            from .statsforecast_baseline import run_cross_validation
        else:
            from statsforecast_baseline import run_cross_validation
        report = run_cross_validation(args.statsforecast_input,
                                      output_dir / "statsforecast-baseline.json",
                                      args.freq, args.horizon, args.windows)
        statsforecast = {"status": "available", "baseline": report["baseline"],
                         "series_count": len(report["series"])}
    duckdb = _run_duckdb(args.duckdb_input, output_dir)

    tracking_uri = os.getenv("MLFLOW_TRACKING_URI", "").strip()
    mlflow_summary = {"status": "not_configured"}
    if args.mlflow:
        if not tracking_uri:
            mlflow_summary = {"status": "not_configured", "reason": "MLFLOW_TRACKING_URI_missing"}
        else:
            if __package__:
                from .forecast_benchmark import _log_mlflow, _read_rows, evaluate_rows
            else:
                from forecast_benchmark import _log_mlflow, _read_rows, evaluate_rows
            report = evaluate_rows(_read_rows(args.forecast_db), minimum_samples=args.minimum_samples)
            _log_mlflow(report)
            mlflow_summary = {"status": "logged", "group_count": len(report["groups"]),
                              "valid_rows": report["valid_rows"]}
    _write_json(output_dir / "mlflow-summary.json", mlflow_summary)

    # These analyses deliberately remain blocked until their evidence prerequisites exist.
    optuna_summary = {
        "status": "blocked",
        "reason": "No approved, cost-complete strategy outcome dataset with chronological train/validation and untouched holdout is available.",
        "optimization_started": False,
        "holdout_used_for_tuning": False,
    }
    quantstats_summary = {
        "status": "blocked",
        "reason": "A reconciled, cost-adjusted account-currency equity curve is not yet verified.",
        "net_pnl_assumed": False,
    }
    _write_json(output_dir / "optuna-summary.json", optuna_summary)
    _write_json(output_dir / "quantstats-summary.json", quantstats_summary)

    if __package__:
        from .evidence_aggregator import build_bundle, post_bundle
    else:
        from evidence_aggregator import build_bundle, post_bundle
    bundle = build_bundle(output_dir)
    bundle_path = output_dir / "ai-evidence-bundle.json"
    _write_json(bundle_path, bundle)
    if args.upload:
        endpoint = os.getenv("TSL_RESEARCH_EVIDENCE_API_URL", "").strip()
        token = os.getenv("TSL_RESEARCH_WORKER_TOKEN", "").strip()
        if not endpoint:
            raise ValueError("TSL_RESEARCH_EVIDENCE_API_URL is required for upload")
        post_bundle(bundle, endpoint, token)

    return {
        "status": "completed",
        "forecast_benchmark": forecast,
        "engine_weight_proposals": engine_proposals,
        "strategy_proposals": strategy_proposals,
        "strategy_parameter_optimizer": parameter_optimizer,
        "evidently_drift": drift,
        "statsforecast_baseline": statsforecast,
        "duckdb_quality": duckdb,
        "mlflow": mlflow_summary,
        "optuna": optuna_summary,
        "quantstats": quantstats_summary,
        "bundle_path": bundle_path.name,
        "uploaded": bool(args.upload),
        "production_settings_changed": False,
        "orders_sent": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--forecast-db", type=Path, default=Path(os.getenv("TSL_RESEARCH_DB")) if os.getenv("TSL_RESEARCH_DB", "").strip() else None)
    parser.add_argument("--snapshot-url", default=os.getenv("TSL_RESEARCH_SNAPSHOT_API_URL", "").strip() or None)
    parser.add_argument("--output-dir", type=Path, default=Path("research-output"))
    parser.add_argument("--minimum-samples", type=int, default=30)
    parser.add_argument("--drift-reference", type=Path)
    parser.add_argument("--drift-current", type=Path)
    parser.add_argument("--statsforecast-input", type=Path)
    parser.add_argument("--freq", default="5min")
    parser.add_argument("--horizon", type=int, default=1)
    parser.add_argument("--windows", type=int, default=5)
    parser.add_argument("--duckdb-input", type=Path)
    parser.add_argument("--strategy-candles", type=Path)
    parser.add_argument("--strategy-config", type=Path)
    parser.add_argument("--strategy-symbol")
    parser.add_argument("--strategy-timeframe", choices=("1m", "5m", "15m", "30m", "1h", "4h"))
    parser.add_argument("--strategy-market", choices=("forex", "metals", "energies", "indices", "crypto"))
    parser.add_argument("--strategy-cost-bps", type=float)
    parser.add_argument("--mlflow", action="store_true")
    parser.add_argument("--upload", action="store_true")
    args = parser.parse_args()
    if args.minimum_samples < 1 or not 1 <= args.horizon <= 12 or not 2 <= args.windows <= 20:
        parser.error("minimum-samples must be positive, horizon 1..12 and windows 2..20")
    if args.snapshot_url and args.forecast_db:
        parser.error("use either --snapshot-url or --forecast-db, not both")
    if args.snapshot_url:
        args.output_dir.mkdir(parents=True, exist_ok=True)
        token = os.getenv("TSL_RESEARCH_WORKER_TOKEN", "").strip()
        if not token:
            parser.error("TSL_RESEARCH_WORKER_TOKEN is required to fetch a snapshot")
        if __package__:
            from .fetch_forecast_snapshot import fetch_forecast_snapshot
        else:
            from fetch_forecast_snapshot import fetch_forecast_snapshot
        snapshot = fetch_forecast_snapshot(
            args.snapshot_url, token, args.output_dir / "forecast-snapshot.sqlite3")
        snapshot_metadata = {
            "status": snapshot["status"],
            "row_count": snapshot["row_count"],
            "truncated": snapshot["truncated"],
            "max_age_days": snapshot["max_age_days"],
            "window_start_utc": snapshot["window_start_utc"],
            "snapshot_generated_at_utc": snapshot["snapshot_generated_at_utc"],
        }
        (args.output_dir / "forecast-snapshot-metadata.json").write_text(
            json.dumps(snapshot_metadata, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(json.dumps({
            "snapshot_status": snapshot["status"],
            "snapshot_rows": snapshot["row_count"],
            "snapshot_truncated": snapshot["truncated"],
            "snapshot_max_age_days": snapshot["max_age_days"],
        }, sort_keys=True))
        args.forecast_db = args.output_dir / "forecast-snapshot.sqlite3"
    if not args.forecast_db:
        parser.error("provide --forecast-db or --snapshot-url")
    result = run_cycle(args)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
