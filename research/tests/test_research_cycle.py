import json
import sqlite3
from argparse import Namespace
from datetime import datetime, timezone, timedelta

from research.run_research_cycle import run_cycle


def _forecast_db(path):
    connection = sqlite3.connect(path)
    connection.execute("""CREATE TABLE forecast_observations (
        symbol TEXT, timeframe TEXT, model TEXT, horizon_candles INTEGER,
        origin_close REAL, forecast_close REAL, actual_close REAL,
        created_at INTEGER, resolved_at INTEGER, target_timestamp INTEGER,
        market_regime TEXT,
        account_mode TEXT NOT NULL DEFAULT 'unknown',
        ensemble_complete INTEGER NOT NULL DEFAULT 0
    )""")
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for index in range(40):
        stamp = int((start + timedelta(minutes=index)).timestamp())
        rows.append(("EURUSD", "5m", "Chronos-2", 1, 1.1, 1.101, 1.102,
                     stamp, stamp + 60, stamp + 60, "trend", "demo", 1))
    connection.executemany("INSERT INTO forecast_observations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    connection.commit()
    connection.close()


def test_cycle_runs_forecast_and_marks_blocked_analyses_without_fabricating(tmp_path):
    db = tmp_path / "forecast.sqlite3"
    _forecast_db(db)
    args = Namespace(
        forecast_db=db, output_dir=tmp_path / "out", minimum_samples=30,
        drift_reference=None, drift_current=None, statsforecast_input=None,
        freq="5min", horizon=1, windows=5, duckdb_input=None,
        mlflow=False, upload=False,
    )
    result = run_cycle(args)
    assert result["status"] == "completed"
    assert result["forecast_benchmark"]["valid_rows"] == 40
    assert result["optuna"]["status"] == "blocked"
    assert result["quantstats"]["status"] == "blocked"
    bundle = json.loads((tmp_path / "out" / "ai-evidence-bundle.json").read_text())
    assert bundle["reports"]["forecast_benchmark"]["status"] == "available"
    assert bundle["reports"]["engine_weight_proposals"]["summary"]["status"] == "insufficient_matched_validation_evidence"
    assert bundle["reports"]["strategy_proposals"]["summary"]["optimization_started"] is False
    assert bundle["reports"]["strategy_parameter_optimizer"]["status"] == "available"
    assert bundle["reports"]["strategy_parameter_optimizer"]["summary"]["status"] == "not_provided"
    assert bundle["reports"]["optuna_search"]["summary"]["optimization_started"] is False
    assert bundle["safety"]["orders_sent"] is False
    assert bundle["safety"]["holdout_used_for_tuning"] is False



def test_forecast_benchmark_keeps_demo_real_and_legacy_evidence_separate():
    from research.forecast_benchmark import evaluate_rows

    rows = []
    for account_mode in ("demo", "real"):
        for index in range(40):
            rows.append({
                "account_mode": account_mode, "ensemble_complete": 1,
                "symbol": "EURUSD", "timeframe": "5m", "horizon_candles": 1,
                "market_regime": "trend", "model": "chronos_2",
                "origin_close": 1.1, "forecast_close": 1.11, "actual_close": 1.12,
                "created_at": 1000 + index, "resolved_at": 1060 + index,
                "target_timestamp": 1060 + index,
            })
    rows.append({
        "account_mode": "demo", "ensemble_complete": 1,
        "symbol": "EURUSD", "timeframe": "5m", "horizon_candles": 1,
        "market_regime": "trend", "model": "chronos_2",
        "origin_close": 1.1, "forecast_close": 1.11, "actual_close": 1.1,
        "created_at": 2000, "resolved_at": 2060, "target_timestamp": 2060,
    })
    rows.append({
        "account_mode": "demo", "ensemble_complete": 0,
        "symbol": "EURUSD", "timeframe": "5m", "horizon_candles": 1,
        "market_regime": "trend", "model": "chronos_2",
        "origin_close": 1.1, "forecast_close": 1.11, "actual_close": 1.12,
        "created_at": 3000, "resolved_at": 3060, "target_timestamp": 3060,
    })
    rows.append({
        "account_mode": "unknown", "ensemble_complete": 1,
        "symbol": "EURUSD", "timeframe": "5m", "horizon_candles": 1,
        "market_regime": "trend", "model": "chronos_2",
        "origin_close": 1.1, "forecast_close": 1.11, "actual_close": 1.12,
        "created_at": 4000, "resolved_at": 4060, "target_timestamp": 4060,
    })

    report = evaluate_rows(rows, minimum_samples=30)

    assert report["rows_seen"] == 83
    assert report["verified_rows"] == 81
    assert report["unverified_rows"] == 2
    assert report["valid_rows"] == 81
    assert len(report["groups"]) == 2
    by_account = {group["cohort"]["account_mode"]: group for group in report["groups"]}
    assert by_account["demo"]["total"]["samples"] == 41
    assert by_account["demo"]["total"]["directional_samples"] == 40
    assert by_account["demo"]["total"]["non_directional_samples"] == 1
    assert by_account["demo"]["total"]["directional_accuracy_pct"] == 100.0
    assert by_account["real"]["total"]["samples"] == 40
    assert by_account["real"]["total"]["directional_samples"] == 40
    assert all(group["eligible_for_comparison"] for group in report["groups"])
