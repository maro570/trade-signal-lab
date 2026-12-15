from __future__ import annotations

from datetime import datetime, timezone
import time

import pytest

import auto_live
import forecast_monitor
import health_routes
import live_execution_readiness
import live_execution_store
import strategy_forward_monitor


def test_live_execution_readiness_fails_closed_without_evidence_databases(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "missing-auto-live.sqlite3"))
    monkeypatch.setattr(forecast_monitor, "_db_path", lambda: tmp_path / "missing-forecast.sqlite3")
    monkeypatch.setattr(strategy_forward_monitor, "_path", lambda: tmp_path / "missing-strategy.sqlite3")
    monkeypatch.setattr(live_execution_store, "_db_path", lambda: tmp_path / "missing-journal.sqlite3")
    monkeypatch.setattr(live_execution_readiness, "_read_oom_kill_count", lambda: None)

    result = live_execution_readiness.evaluate_live_execution_readiness("demo")

    assert result["ready"] is False
    assert any(item.startswith("live_market_validation_incomplete") for item in result["blockers"])
    assert any(item.startswith("out_of_sample_calibration_incomplete") for item in result["blockers"])
    assert any(item.startswith("transaction_cost_validation_incomplete") for item in result["blockers"])
    assert "broker_lifecycle_reconciliation_not_fresh_and_healthy" in result["blockers"]
    assert "runtime_oom_history_unavailable" in result["blockers"]


def test_live_execution_readiness_requires_all_account_scoped_evidence(tmp_path, monkeypatch):
    forecast_db = tmp_path / "forecast.sqlite3"
    strategy_db = tmp_path / "strategy.sqlite3"
    journal_db = tmp_path / "live.sqlite3"
    auto_db = tmp_path / "auto.sqlite3"
    for path in (forecast_db, strategy_db, journal_db, auto_db):
        path.touch()

    monkeypatch.setattr(forecast_monitor, "_db_path", lambda: forecast_db)
    forecast_call: dict = {}
    def fake_forecast_report(**kwargs):
        forecast_call.update(kwargs)
        return {"breakdowns": {"by_model": [
            {"group": engine, "metrics": {"samples": 30}}
            for engine in live_execution_readiness.ACTIVE_ENGINE_IDS
        ]}}
    monkeypatch.setattr(forecast_monitor, "performance_report", fake_forecast_report)
    monkeypatch.setattr(strategy_forward_monitor, "_path", lambda: strategy_db)
    strategy_call: dict = {}
    def fake_strategy_report(**kwargs):
        strategy_call.update(kwargs)
        return {"results": [
            {"strategy_key": strategy, "resolved_samples": 30}
            for strategy in live_execution_readiness.ACTIVE_STRATEGY_IDS
        ]}
    monkeypatch.setattr(strategy_forward_monitor, "performance_report", fake_strategy_report)
    monkeypatch.setattr(live_execution_store, "_db_path", lambda: journal_db)
    monkeypatch.setattr(
        live_execution_store,
        "execution_cost_observations",
        lambda mode: [
            {"bid": 1.1, "ask": 1.1001, "fill_price": 1.1002, "commission": 0.0}
            for _ in range(30)
        ],
    )
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(auto_db))
    monkeypatch.setattr(live_execution_readiness, "_auto_live_db_path", lambda: auto_db)
    monkeypatch.setattr(
        auto_live,
        "get_state",
        lambda mode: {
            "lifecycle_status": "healthy",
            "lifecycle_last_check_at": datetime.now(timezone.utc).isoformat(),
            "lifecycle_last_error": "",
        },
    )
    monkeypatch.setattr(health_routes, "_STARTED_MONOTONIC", time.monotonic() - 86_401)
    monkeypatch.setattr(health_routes, "_journal_health", lambda: {"writable": True})
    monkeypatch.setattr(live_execution_readiness, "_read_oom_kill_count", lambda: 0)

    result = live_execution_readiness.evaluate_live_execution_readiness("demo")

    assert result["ready"] is True
    assert result["blockers"] == []
    assert forecast_call["evidence_source"] == "exness_live_market"
    assert strategy_call["evidence_source"] == "exness_live_market"
    assert result["criteria"]["live_market_validation"]["ready"] is True
    assert result["criteria"]["chronological_out_of_sample_calibration"]["ready"] is True
    assert result["criteria"]["transaction_cost_validation"]["matched_samples"] == 30
    assert result["criteria"]["broker_lifecycle_reconciliation"]["ready"] is True
    assert result["criteria"]["server_stability"]["ready"] is True


def test_live_execution_readiness_rejects_invalid_account_mode():
    result = live_execution_readiness.evaluate_live_execution_readiness("both")
    assert result["ready"] is False
    assert result["blockers"] == ["account_mode_invalid"]


def test_model_registry_ready_field_uses_selected_account_evidence(monkeypatch):
    import model_registry
    monkeypatch.setattr(model_registry, "evaluate_live_execution_readiness", lambda mode: {
        "account_mode": mode, "ready": mode == "demo", "blockers": [] if mode == "demo" else ["real_profile_not_ready"],
        "criteria": {}, "policy": "read_only_fail_closed",
    })
    demo = model_registry.model_registry(account_mode="demo")["active_eight_engine_ensemble"]
    real = model_registry.model_registry(account_mode="real")["active_eight_engine_ensemble"]
    assert demo["ready_for_live_execution"] is True
    assert demo["readiness_account_mode"] == "demo"
    assert real["ready_for_live_execution"] is False
    assert real["blocking_reason"] == "real_profile_not_ready"


def test_forward_forecast_resolution_isolated_by_account_and_evidence_source(tmp_path, monkeypatch):
    import time
    monkeypatch.setenv("TSL_RESEARCH_DB", str(tmp_path / "forecast-provenance.sqlite3"))
    from forecast_monitor import record_forecast, resolve_due_engine_forecasts, _connect
    target = int(time.time()) - 3600
    common = dict(symbol="EURUSD", timeframe="5m", model="chronos_bolt_tiny",
                  horizon_candles=1, origin_close=1.1, forecast_close=1.2,
                  target_timestamp=target, ensemble_complete=True)
    record_forecast(**common, source_key="demo-live", account_mode="demo", evidence_source="exness_live_market")
    record_forecast(**common, source_key="real-live", account_mode="real", evidence_source="exness_live_market")
    record_forecast(**common, source_key="demo-supplied", account_mode="demo", evidence_source="user_supplied_market_window")
    resolved = resolve_due_engine_forecasts(
        symbol="EURUSD", timeframe="5m", candles=[{"timestamp": target, "close": 1.15}],
        account_mode="demo", evidence_source="exness_live_market"
    )
    assert resolved == 1
    db = _connect()
    try:
        rows = {row["source_key"]: row["actual_close"] for row in db.execute(
            "SELECT source_key,actual_close FROM forecast_observations"
        ).fetchall()}
    finally:
        db.close()
    assert rows["demo-live"] == pytest.approx(1.15)
    assert rows["real-live"] is None
    assert rows["demo-supplied"] is None
