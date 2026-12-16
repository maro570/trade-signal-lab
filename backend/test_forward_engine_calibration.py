import time
import sqlite3

import forecast_monitor

from forecast_monitor import (
    performance_report,
    record_engine_ensemble_forecasts,
)


def _candles(count=512, start=1_700_000_000):
    return [
        {"timestamp": start + i * 60, "open": 10.0, "high": 10.5,
         "low": 9.5, "close": 10.0 + i * 0.001}
        for i in range(count)
    ]


def test_engine_forecasts_are_journaled_once_and_resolved_on_future_closed_candle(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "forward.sqlite3"))
    candles = _candles()
    report = {
        "complete": True, "engines_expected": 8, "engines_succeeded": 8,
        "engines": [
            {"engine_id": "chronos_bolt_tiny", "forecast_close": [10.6, 10.7, 10.8]},
            {"engine_id": "chronos_2", "forecast_close": [10.6, 10.7, 10.8]},
            {"engine_id": "granite_ttm_r2", "forecast_close": [10.6, 10.7, 10.8]},
            {"engine_id": "kronos_mini", "forecast_close": [10.6, 10.7, 10.8]},
            {"engine_id": "toto_2_22m", "forecast_close": [10.6, 10.7, 10.8]},
            {"engine_id": "toto_2_4m", "forecast_close": [10.6, 10.7, 10.8]},
            {"engine_id": "tirex", "forecast_close": [10.5, 10.6, 10.7]},
            {"engine_id": "sundial_base_128m", "forecast_close": [10.6, 10.7, 10.8]},
        ],
    }

    first = record_engine_ensemble_forecasts(
        symbol="EURUSD", timeframe="1m", candles=candles, ensemble=report, account_mode="demo")
    second = record_engine_ensemble_forecasts(
        symbol="EURUSD", timeframe="1m", candles=candles, ensemble=report, account_mode="demo")

    assert first["recorded"] == 24
    assert second["recorded"] == 0
    assert second["duplicates_or_existing"] == 24

    target_ts = candles[-1]["timestamp"]
    future = [
        {"timestamp": target_ts + 60, "open": 10.5, "high": 10.6,
         "low": 10.4, "close": 10.55},
        {"timestamp": target_ts + 120, "open": 10.6, "high": 10.7,
         "low": 10.5, "close": 10.65},
        {"timestamp": target_ts + 180, "open": 10.7, "high": 10.9,
         "low": 10.6, "close": 10.75},
    ]
    # The future target candle is old enough to be closed in this deterministic test.
    assert time.time() > target_ts + 60
    resolved = record_engine_ensemble_forecasts(
        symbol="EURUSD", timeframe="1m",
        candles=candles + future, ensemble={"engines": []}, account_mode="demo")
    assert resolved["resolved"] == 24

    chronos = performance_report(symbol="EURUSD", timeframe="1m", model="chronos_2",
                                  horizon_candles=3)
    assert chronos["metrics"]["samples"] == 1
    assert chronos["metrics"]["mae"] == 0.05
    one_step = performance_report(symbol="EURUSD", timeframe="1m", model="chronos_2",
                                  horizon_candles=1)
    assert one_step["metrics"]["samples"] == 1
    assert chronos["pending_observations"] == 0


def test_engine_forecast_journal_ignores_incomplete_engine_rows(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "partial.sqlite3"))
    result = record_engine_ensemble_forecasts(
        symbol="EURUSD", timeframe="5m", candles=_candles(), account_mode="demo",
        ensemble={"engines": [
            {"engine_id": "broken", "forecast_close": []},
            {"forecast_close": [10.1]},
            "invalid",
        ]})
    assert result["recorded"] == 0
    assert result["engines_seen"] == 3
    assert result["skipped_incomplete_ensemble"] == 1



def test_forward_forecast_journal_uses_durable_data_dir_and_preserves_legacy_rows(monkeypatch, tmp_path):
    legacy = tmp_path / "legacy" / "forecast_monitor.sqlite3"
    legacy.parent.mkdir(parents=True)
    with sqlite3.connect(legacy) as db:
        db.execute("""CREATE TABLE forecast_observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at INTEGER NOT NULL,
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            model TEXT NOT NULL,
            horizon_candles INTEGER NOT NULL,
            origin_close REAL NOT NULL,
            forecast_close REAL NOT NULL,
            target_timestamp INTEGER,
            actual_close REAL,
            resolved_at INTEGER
        )""")
        db.execute(
            """INSERT INTO forecast_observations
               (created_at,symbol,timeframe,model,horizon_candles,origin_close,forecast_close)
               VALUES(1,'EURUSD','1m','chronos_2',3,1.1,1.2)"""
        )
    durable_dir = tmp_path / "durable"
    monkeypatch.setattr(forecast_monitor, "DEFAULT_DB", legacy)
    monkeypatch.setenv("TSL_DATA_DIR", str(durable_dir))
    monkeypatch.delenv("TSL_RESEARCH_DB", raising=False)

    target = durable_dir / "forecast_monitor.sqlite3"
    assert forecast_monitor._db_path() == target
    forecast_monitor.initialize_store()

    with sqlite3.connect(target) as db:
        row = db.execute(
            "SELECT symbol,model,account_mode,market_regime,ensemble_complete FROM forecast_observations"
        ).fetchone()
    assert row == ("EURUSD", "chronos_2", "unknown", "unknown", 0)
    assert legacy.is_file()


def test_forward_forecast_journal_explicit_path_overrides_data_dir(monkeypatch, tmp_path):
    explicit = tmp_path / "explicit" / "research.sqlite3"
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path / "durable"))
    monkeypatch.setenv("TSL_RESEARCH_DB", str(explicit))
    assert forecast_monitor._db_path() == explicit



def test_forward_directional_accuracy_excludes_flat_actual_outcomes(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "flat-outcomes.sqlite3"))
    flat = forecast_monitor.record_forecast(
        symbol="EURUSD", timeframe="5m", model="chronos_2",
        horizon_candles=1, origin_close=1.1, forecast_close=1.11,
        target_timestamp=1000, source_key="flat-outcome", account_mode="demo",
        ensemble_complete=True,
    )
    wrong = forecast_monitor.record_forecast(
        symbol="EURUSD", timeframe="5m", model="chronos_2",
        horizon_candles=1, origin_close=1.1, forecast_close=1.11,
        target_timestamp=1300, source_key="wrong-direction", account_mode="demo",
        ensemble_complete=True,
    )
    forecast_monitor.resolve_forecast(flat["id"], 1.1)
    forecast_monitor.resolve_forecast(wrong["id"], 1.09)

    report = performance_report(
        symbol="EURUSD", timeframe="5m", model="chronos_2",
        account_mode="demo", minimum_samples=1, recent_window=1,
    )
    metrics = report["metrics"]
    assert metrics["samples"] == 2
    assert metrics["directional_samples"] == 1
    assert metrics["non_directional_samples"] == 1
    assert metrics["directional_accuracy_pct"] == 0.0


def test_all_flat_forward_outcomes_have_no_directional_accuracy_and_do_not_crash(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "all-flat.sqlite3"))
    for index in range(2):
        row = forecast_monitor.record_forecast(
            symbol="EURUSD", timeframe="5m", model="chronos_2",
            horizon_candles=1, origin_close=1.1, forecast_close=1.11,
            target_timestamp=1000 + index * 300, source_key=f"flat-{index}",
            account_mode="demo", ensemble_complete=True,
        )
        forecast_monitor.resolve_forecast(row["id"], 1.1)

    report = performance_report(
        symbol="EURUSD", timeframe="5m", model="chronos_2",
        account_mode="demo", minimum_samples=1, recent_window=1,
    )
    assert report["metrics"]["directional_samples"] == 0
    assert report["metrics"]["non_directional_samples"] == 2
    assert report["metrics"]["directional_accuracy_pct"] is None
    assert report["model_diagnostics"]["leaderboard"][0]["eligible"] is False
    assert report["model_diagnostics"]["model_health"][0]["status"] == "no_clear_deterioration"



def test_legacy_unverified_forecasts_are_preserved_but_excluded_from_learning(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "legacy-unverified.sqlite3"))
    legacy = forecast_monitor.record_forecast(
        symbol="EURUSD", timeframe="5m", model="chronos_2",
        horizon_candles=1, origin_close=1.1, forecast_close=1.11,
        target_timestamp=1000, source_key="legacy-unverified",
        account_mode="demo", ensemble_complete=False,
    )
    verified = forecast_monitor.record_forecast(
        symbol="EURUSD", timeframe="5m", model="chronos_2",
        horizon_candles=1, origin_close=1.1, forecast_close=1.12,
        target_timestamp=1300, source_key="verified-complete-batch",
        account_mode="demo", ensemble_complete=True,
    )
    pending_verified = forecast_monitor.record_forecast(
        symbol="EURUSD", timeframe="5m", model="chronos_2",
        horizon_candles=1, origin_close=1.1, forecast_close=1.13,
        target_timestamp=1600, source_key="verified-pending",
        account_mode="demo", ensemble_complete=True,
    )
    pending_legacy = forecast_monitor.record_forecast(
        symbol="EURUSD", timeframe="5m", model="chronos_2",
        horizon_candles=1, origin_close=1.1, forecast_close=1.14,
        target_timestamp=1900, source_key="legacy-pending",
        account_mode="demo", ensemble_complete=False,
    )
    forecast_monitor.resolve_forecast(legacy["id"], 1.12)
    forecast_monitor.resolve_forecast(verified["id"], 1.13)

    report = performance_report(
        symbol="EURUSD", timeframe="5m", model="chronos_2", account_mode="demo",
        minimum_samples=1, recent_window=1,
    )

    assert report["metrics"]["samples"] == 1
    assert report["pending_observations"] == 1
    assert report["unverified_legacy_observations"] == 2
    assert report["records"][0]["source_key"] == "verified-complete-batch"
    assert pending_verified["actual_close"] is None
    assert pending_legacy["actual_close"] is None
    assert legacy["ensemble_complete"] == 0
    assert verified["ensemble_complete"] == 1



def test_verified_batch_does_not_collide_with_legacy_partial_source_keys(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "legacy-key-collision.sqlite3"))
    candles = _candles()
    origin_timestamp = candles[-1]["timestamp"]
    legacy = forecast_monitor.record_forecast(
        symbol="EURUSD", timeframe="1m", model="chronos_2",
        horizon_candles=1, origin_close=10.0, forecast_close=10.1,
        target_timestamp=origin_timestamp + 60,
        source_key=f"eight-engine:demo:EURUSD:1m:chronos_2:{origin_timestamp}:1",
        account_mode="demo", ensemble_complete=False,
    )
    engine_ids = (
        "chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini",
        "toto_2_22m", "toto_2_4m", "tirex", "sundial_base_128m",
    )
    ensemble = {
        "complete": True, "engines_expected": 8, "engines_succeeded": 8,
        "engines": [{"engine_id": engine, "forecast_close": [10.2, 10.3, 10.4]}
                    for engine in engine_ids],
    }

    result = record_engine_ensemble_forecasts(
        symbol="EURUSD", timeframe="1m", candles=candles, ensemble=ensemble,
        account_mode="demo",
    )

    assert result["recorded"] == 24
    assert result["duplicates_or_existing"] == 0
    with forecast_monitor._connect() as db:
        rows = db.execute(
            """SELECT ensemble_complete,source_key FROM forecast_observations
               WHERE model='chronos_2' AND horizon_candles=1 ORDER BY id"""
        ).fetchall()
    assert [row["ensemble_complete"] for row in rows] == [0, 1]
    assert rows[0]["source_key"] == legacy["source_key"]
    assert rows[1]["source_key"].startswith("eight-engine-complete-v1:")



def test_forecast_performance_api_scopes_metrics_to_selected_account(monkeypatch):
    import main
    calls = []
    monkeypatch.setattr(
        forecast_monitor, "performance_report",
        lambda **kwargs: calls.append(kwargs) or {"metrics": {"samples": 0}},
    )

    demo = main.forecast_performance(account_mode="demo")
    real = main.forecast_performance(account_mode="real")

    assert demo["metrics"]["samples"] == 0
    assert real["metrics"]["samples"] == 0
    assert calls[0]["account_mode"] == "demo"
    assert calls[1]["account_mode"] == "real"
    import pytest
    with pytest.raises(main.HTTPException):
        main.forecast_performance(timeframe="1d", account_mode="demo")


def test_forward_learning_health_flags_stalled_resolution(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "stalled-learning.sqlite3"))
    now = int(time.time())
    forecast_monitor.record_forecast(
        symbol="EURUSD", timeframe="15m", model="chronos_2", horizon_candles=1,
        origin_close=1.1, forecast_close=1.11, target_timestamp=now - 7200,
        source_key="stalled-resolution", account_mode="demo", ensemble_complete=True,
    )
    forecast_monitor.record_forecast(
        symbol="GBPUSD", timeframe="15m", model="chronos_2", horizon_candles=1,
        origin_close=1.1, forecast_close=1.11, target_timestamp=now + 3600,
        source_key="still-collecting", account_mode="demo", ensemble_complete=True,
    )

    report = performance_report(account_mode="demo")
    health = report["learning_health"]

    assert health["status"] == "stalled"
    assert health["overdue_pending_samples"] == 1
    assert health["pending_samples"] == 2
    assert health["resolved_samples"] == 0
    assert health["oldest_overdue_age_seconds"] >= 7200
    assert health["last_resolved_at"] is None


def test_forward_learning_health_distinguishes_collecting_from_learning(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "collecting-learning.sqlite3"))
    now = int(time.time())
    pending = forecast_monitor.record_forecast(
        symbol="EURUSD", timeframe="1h", model="chronos_2", horizon_candles=2,
        origin_close=1.1, forecast_close=1.11, target_timestamp=now + 7200,
        source_key="collecting-health", account_mode="demo", ensemble_complete=True,
    )
    assert performance_report(account_mode="demo")["learning_health"]["status"] == "collecting"

    forecast_monitor.resolve_forecast(pending["id"], 1.12)
    health = performance_report(account_mode="demo")["learning_health"]

    assert health["status"] == "learning"
    assert health["resolved_samples"] == 1
    assert health["pending_samples"] == 0
    assert health["overdue_pending_samples"] == 0
    assert health["last_resolved_at"] is not None


def test_forward_learning_health_reports_no_evidence_before_any_forecast(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "empty-learning.sqlite3"))
    health = performance_report(account_mode="demo")["learning_health"]
    assert health["status"] == "no_evidence"
    assert health["resolved_samples"] == 0
    assert health["pending_samples"] == 0


def test_manual_actual_close_cannot_resolve_a_verified_ensemble_forecast(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "manual-resolution.sqlite3"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "o" * 40)
    from fastapi.testclient import TestClient
    import main

    target = int(time.time()) + 3600
    verified = forecast_monitor.record_forecast(
        symbol="EURUSD", timeframe="5m", model="chronos_2", horizon_candles=1,
        origin_close=1.1, forecast_close=1.11, target_timestamp=target,
        source_key="manual-verified", account_mode="demo", ensemble_complete=True,
    )
    legacy = forecast_monitor.record_forecast(
        symbol="EURUSD", timeframe="5m", model="chronos_2", horizon_candles=1,
        origin_close=1.1, forecast_close=1.12, target_timestamp=target,
        source_key="manual-legacy", account_mode="demo", ensemble_complete=False,
    )
    client = TestClient(main.app)
    verified_url = f"/research/forecast-observations/{verified['id']}/actual"

    assert client.put(verified_url, json={"actual_close": 1.2}).status_code == 403
    assert client.put(verified_url, json={"actual_close": 1.2},
                      headers={"X-Admin-Token": "o" * 40}).status_code == 409
    assert forecast_monitor.observation(verified["id"])["actual_close"] is None

    legacy_response = client.put(f"/research/forecast-observations/{legacy['id']}/actual",
                                 json={"actual_close": 1.2},
                                 headers={"X-Admin-Token": "o" * 40})
    assert legacy_response.status_code == 200
    assert legacy_response.json()["observation"]["actual_close"] == 1.2

