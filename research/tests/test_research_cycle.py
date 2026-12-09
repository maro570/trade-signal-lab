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
        market_regime TEXT
    )""")
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for index in range(40):
        stamp = int((start + timedelta(minutes=index)).timestamp())
        rows.append(("EURUSD", "5m", "Chronos-2", 1, 1.1, 1.101, 1.102,
                     stamp, stamp + 60, stamp + 60, "trend"))
    connection.executemany("INSERT INTO forecast_observations VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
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
