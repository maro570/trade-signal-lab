import json
from datetime import datetime, timezone, timedelta

import pytest

import ai_supervisor


def test_event_journal_is_idempotent_and_strips_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "journal.sqlite3"))
    assert ai_supervisor.record_event("evt-1", "demo", "analysis", {
        "symbol": "EURUSD", "direction": "BUY", "api_key": "must-not-persist",
        "details": {"status": "ok", "private_key": "never"}
    })
    assert not ai_supervisor.record_event("evt-1", "demo", "analysis", {"symbol": "GBPUSD"})
    event = ai_supervisor.recent_events("demo")[0]
    encoded = json.dumps(event)
    assert "must-not-persist" not in encoded
    assert "never" not in encoded
    assert event["payload"]["symbol"] == "EURUSD"


def test_only_cost_inclusive_demo_closed_deals_can_be_learned(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "journal.sqlite3"))
    with pytest.raises(ValueError, match="execution_costs"):
        ai_supervisor.record_demo_trade("d0", "s1", "EURUSD", "5m", "buy", 1, "USD",
            "2026-01-01T00:00:00Z", False)
    with pytest.raises(ValueError, match="invalid_direction"):
        ai_supervisor.record_demo_trade("d1", "s1", "EURUSD", "5m", "BUY", 1, "USD",
            "2026-01-01T00:00:00Z", True)
    with pytest.raises(ValueError, match="invalid"):
        ai_supervisor.record_demo_trade("d2", "s1", "EURUSD", "5m", "buy", float("nan"), "USD",
            "2026-01-01T00:00:00Z", True)


def test_strategy_requires_minimum_sample_days_and_positive_cost_inclusive_metrics(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "journal.sqlite3"))
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for i in range(30):
        stamp = (start + timedelta(days=i // 4)).isoformat()
        ai_supervisor.record_demo_trade(
            f"deal-{i}", "trend-pullback-v1", "EURUSD", "5m", "buy",
            2.0 if i % 3 else -1.0, "USD", stamp, True
        )
    metrics = ai_supervisor.strategy_metrics("trend-pullback-v1")
    assert metrics["closed_demo_trades"] == 30
    assert metrics["execution_costs_included"] is True
    assert metrics["eligible_for_real_review"] is True
    assert metrics["account_mode"] == "demo"


def test_duplicate_deal_does_not_double_count(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "journal.sqlite3"))
    args = ("deal-1", "s1", "EURUSD", "1m", "sell", 1.0, "USD", "2026-01-01T00:00:00Z", True)
    assert ai_supervisor.record_demo_trade(*args)["recorded"] is True
    assert ai_supervisor.record_demo_trade(*args)["recorded"] is False
    assert ai_supervisor.strategy_metrics("s1")["closed_demo_trades"] == 1


def test_status_never_claims_unconfirmed_persistence(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "journal.sqlite3"))
    monkeypatch.delenv("TSL_AI_LEARNING_PERSISTENT", raising=False)
    report = ai_supervisor.status()
    assert report["durability_confirmed"] is False
    assert report["real_account_data_used_for_learning"] is False
