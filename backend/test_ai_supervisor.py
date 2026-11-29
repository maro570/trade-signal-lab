import pytest
from ai_supervisor import (
    learning_summary, record_event, recent_events,
    record_unverified_observation, record_broker_verified_observation,
)


def test_unverified_client_observation_never_counts_for_promotion(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_JOURNAL_PATH", str(tmp_path / "ai.sqlite3"))
    saved = record_unverified_observation(
        account_mode="demo", strategy_key="ema-rsi-v1", symbol="EURUSD",
        timeframe="5m", direction="buy", net_pnl=4.5, fees=0.5,
        context={"regime": "trending"})
    assert saved["broker_verified"] is False
    summary = learning_summary("demo")
    assert summary["observations_total"] == 1
    assert summary["broker_verified_observations"] == 0
    assert summary["strategies"] == []


def test_broker_verified_records_are_deduplicated_and_need_sample_size(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_JOURNAL_PATH", str(tmp_path / "ai.sqlite3"))
    args = dict(account_mode="demo", strategy_key="breakout-v2", symbol="EURUSD",
                timeframe="15m", direction="buy", net_pnl=2.0, fees=0.1,
                broker_deal_id="123456")
    assert record_broker_verified_observation(**args) is True
    assert record_broker_verified_observation(**args) is False
    report = learning_summary("demo")
    assert report["broker_verified_observations"] == 1
    assert report["strategies"][0]["candidate_for_forward_validation"] is False
    assert report["strategies"][0]["approved_for_real"] is False


def test_real_and_demo_learning_are_isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_JOURNAL_PATH", str(tmp_path / "ai.sqlite3"))
    record_unverified_observation(account_mode="real", strategy_key="x", symbol="EURUSD",
        timeframe="1m", direction="sell", net_pnl=3)
    assert learning_summary("demo")["observations_total"] == 0
    assert learning_summary("real")["observations_total"] == 1


def test_supervisor_events_are_persistent_and_bounded(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_JOURNAL_PATH", str(tmp_path / "ai.sqlite3"))
    record_event("health_check", "warning", "Demo profile not configured", {"configured": False})
    rows = recent_events()
    assert rows[0]["event_type"] == "health_check"
    assert rows[0]["details"]["configured"] is False
    with pytest.raises(ValueError):
        record_event("bad", "urgent", "invalid severity")
