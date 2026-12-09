from datetime import datetime, timezone, timedelta

import ai_supervisor
import engine_config_store
import forecast_monitor
import main
import strategy_config_store
from fastapi.testclient import TestClient


def test_strength_threshold_suggestion_uses_cost_inclusive_demo_cohorts_only(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "learning.sqlite3"))
    config = strategy_config_store._defaults()
    target = "ema_directional_efficiency_trend"

    for index in range(60):
        segment = 0 if index < 30 else 1
        within = index % 30
        strength = 1 if within % 2 == 0 else 2
        instrument, timeframe = ("EURUSD", "5m") if segment == 0 else ("GBPUSD", "15m")
        request_id = "demo-request-" + str(index)
        stamp = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=within // 2)
        signature = {"strategy_signals": [{
            "strategy": target, "direction": "BUY", "strength": strength,
            "enabled": True, "applicable": True, "weight": 1.0,
        }]}
        assert ai_supervisor.record_candidate_attribution(
            "candidate-" + str(index), request_id, target, instrument,
            timeframe, "buy", int(stamp.timestamp()), signature)
        pnl = -1.0 if strength == 1 else 2.0
        ai_supervisor.record_demo_trade(
            "deal-" + str(index), target, instrument, timeframe, "buy", pnl,
            "USD", stamp.isoformat(), True,
            evidence={"details": {"client_request_id": request_id}},
        )

    suggestions = ai_supervisor.strategy_strength_parameter_suggestions(config)
    item = next(row for row in suggestions if row["strategy_key"] == target)
    assert item["action"] == "suggest_minimum_strength_increase"
    assert item["current_minimum_strength"] == 1
    assert item["suggested_minimum_strength"] == 2
    assert item["candidate"]["closed_demo_trades"] == 30
    assert item["qualified_instrument_timeframe_segments"] == 2
    assert item["account_mode"] == "demo"
    assert item["real_data_used"] is False


def test_strength_threshold_learning_holds_without_cost_inclusive_sample(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "learning.sqlite3"))
    config = strategy_config_store._defaults()
    suggestions = ai_supervisor.strategy_strength_parameter_suggestions(config)
    assert all(row["action"] == "hold_insufficient_or_mixed_strength_evidence" for row in suggestions)



def test_demo_parameter_candidate_enters_existing_approval_queue_and_saves_only_after_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "p" * 40)
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "learning.sqlite3"))
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "strategy.sqlite3"))
    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    monkeypatch.setattr(forecast_monitor, "performance_report",
                        lambda **kwargs: {"records": [], "metrics": {"samples": 0}})
    config = strategy_config_store._defaults()
    target = "ema_directional_efficiency_trend"

    for index in range(60):
        segment = 0 if index < 30 else 1
        within = index % 30
        strength = 1 if within % 2 == 0 else 2
        instrument, timeframe = ("EURUSD", "5m") if segment == 0 else ("GBPUSD", "15m")
        request_id = "approval-demo-request-" + str(index)
        stamp = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=within // 2)
        signature = {"strategy_signals": [{
            "strategy": target, "direction": "BUY", "strength": strength,
            "enabled": True, "applicable": True, "weight": 1.0,
        }]}
        ai_supervisor.record_candidate_attribution(
            "approval-candidate-" + str(index), request_id, target, instrument,
            timeframe, "buy", int(stamp.timestamp()), signature)
        ai_supervisor.record_demo_trade(
            "approval-deal-" + str(index), target, instrument, timeframe, "buy",
            -1.0 if strength == 1 else 2.0, "USD", stamp.isoformat(), True,
            evidence={"details": {"client_request_id": request_id}},
        )

    client = TestClient(main.app)
    headers = {"X-Admin-Token": "p" * 40}
    proposal_response = client.post("/ai/supervisor/optimization/proposals", headers=headers)
    assert proposal_response.status_code == 200, proposal_response.text
    proposal = proposal_response.json()
    assert proposal["status"] == "pending"
    parameter_row = next(row for row in proposal["evidence"]["strategy_parameter_suggestions"]
                         if row["strategy_key"] == target)
    assert parameter_row["action"] == "suggest_minimum_strength_increase"
    assert strategy_config_store.get_config()["strategies"][target]["minimum_strength"] == 1

    decision_response = client.post("/ai/supervisor/optimization/decision", headers=headers,
        json={"proposal_id": proposal["proposal_id"], "confirm": True, "note": "approved"})
    assert decision_response.status_code == 200, decision_response.text
    decision = decision_response.json()
    assert decision["status"] == "approved"
    assert decision["orders_sent"] is False
    assert decision["real_trading_enabled"] is False
    assert strategy_config_store.get_config()["strategies"][target]["minimum_strength"] == 2
