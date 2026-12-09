from datetime import datetime, timezone, timedelta

import ai_supervisor
import strategy_config_store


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
