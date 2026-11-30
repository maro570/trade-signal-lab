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
    with pytest.raises(ValueError, match="net_pnl"):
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


def test_supervisor_endpoints_require_admin_and_never_enable_execution(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from main import app

    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "journal.sqlite3"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "x" * 40)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", raising=False)
    monkeypatch.delenv("TSL_AI_OPENAI_FREE_TIER_CONFIRMED", raising=False)
    client = TestClient(app)

    assert client.get("/ai/supervisor/status").status_code == 403
    response = client.get("/ai/supervisor/status", headers={"X-Admin-Token": "x" * 40})
    assert response.status_code == 200
    data = response.json()
    assert data["real_trading_enabled_by_ai"] is False
    assert data["supervisor"]["real_account_data_used_for_learning"] is False

    review = client.post("/ai/supervisor/review", headers={"X-Admin-Token": "x" * 40})
    assert review.status_code == 200
    assert review.json()["status"] == "skipped_no_eligible_provider"
    assert review.json()["execution"] == "advisory_only"


def test_supervisor_event_endpoint_validates_and_deduplicates(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from main import app

    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "journal.sqlite3"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "y" * 40)
    client = TestClient(app)
    headers = {"X-Admin-Token": "y" * 40}
    payload = {"event_id": "server-health-test", "account_mode": "system",
               "event_type": "server_health", "payload": {"status": "ok", "token": "secret"}}
    first = client.post("/ai/supervisor/events", headers=headers, json=payload)
    second = client.post("/ai/supervisor/events", headers=headers, json=payload)
    assert first.status_code == 200 and first.json()["recorded"] is True
    assert second.status_code == 200 and second.json()["duplicate"] is True
    events = client.get("/ai/supervisor/events?account_mode=system", headers=headers).json()["items"]
    assert len(events) == 1
    assert "secret" not in json.dumps(events)


def test_supervisor_interval_is_bounded_and_invalid_values_fall_back(monkeypatch):
    from main import _ai_supervisor_interval_seconds

    monkeypatch.setenv("TSL_AI_SUPERVISOR_INTERVAL_SECONDS", "1")
    assert _ai_supervisor_interval_seconds() == 300
    monkeypatch.setenv("TSL_AI_SUPERVISOR_INTERVAL_SECONDS", "99999")
    assert _ai_supervisor_interval_seconds() == 3600
    monkeypatch.setenv("TSL_AI_SUPERVISOR_INTERVAL_SECONDS", "invalid")
    assert _ai_supervisor_interval_seconds() == 900


def test_broker_confirmed_demo_close_is_attributed_and_imported_once(tmp_path, monkeypatch):
    import main
    from live_execution_store import record_execution_quote, record_execution_fill

    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "ai.sqlite3"))
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "live.sqlite3"))
    assert ai_supervisor.record_candidate_attribution(
        "candidate-1", "tsl-candidate-1", "ens8six-v1-5m-a1b2c3d4",
        "EURUSD", "5m", "buy", 1767225600,
        {"pipeline": "eight_engine_six_strategy_v1",
         "market_regime": "trend",
         "strategy_signals": [{"strategy": "ema_directional_efficiency_trend",
                               "direction": "BUY", "strength": 2}]}
    )
    record_execution_quote(
        account_mode="demo", client_request_id="tsl-candidate-1",
        instrument="EURUSD", action="open", bid=1.1, ask=1.1001,
        quote_timestamp="2026-01-01T00:00:00Z", point_digits=5
    )
    record_execution_fill(
        account_mode="demo", client_request_id="tsl-candidate-1",
        deal_id="10001", position_id="90001", instrument="EURUSD",
        direction="buy", fill_price=1.1001,
        fill_timestamp="2026-01-01T00:00:01Z", volume="0.01",
        commission=0.10, swap=0.0, fee=0.0
    )
    item = {"event_time": "2026-01-01T00:10:00Z", "deal": {
        "deal_id": "10002", "position_id": "90001", "type": "close",
        "instrument": "EURUSD", "volume": "0.01", "profit": {"amount": "2.00", "currency": "USD"},
        "commission": "0.10", "swap": "0.00", "fee": "0.00"
    }}
    first = main._ingest_demo_closed_deals([item])
    second = main._ingest_demo_closed_deals([item])
    assert first["outcomes_imported"] == 1
    assert second["outcomes_imported"] == 0
    metrics = ai_supervisor.strategy_metrics("ens8six-v1-5m-a1b2c3d4")
    assert metrics["closed_demo_trades"] == 1
    assert metrics["net_profit"] == 1.8
    assert metrics["eligible_for_real_review"] is False
    family_report = ai_supervisor.strategy_family_metrics()
    trend = next(item for item in family_report["results"]
                 if item["strategy_key"] == "ema_directional_efficiency_trend")
    assert trend["closed_demo_trades"] == 1
    assert trend["by_instrument_timeframe"][0]["instrument_timeframe"] == "EURUSD|5m"
    assert trend["eligible_for_adjustment"] is False
    assert family_report["real_account_data_used"] is False
    assert metrics["strategy_signatures"][0]["market_regime"] == "trend"
    assert metrics["strategy_signatures"][0]["strategy_signals"][0]["strategy"] == "ema_directional_efficiency_trend"


def test_demo_close_without_complete_broker_costs_is_not_learned(tmp_path, monkeypatch):
    import main
    from live_execution_store import record_execution_quote, record_execution_fill

    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "ai.sqlite3"))
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "live.sqlite3"))
    ai_supervisor.record_candidate_attribution(
        "candidate-2", "tsl-candidate-2", "ens8six-v1-5m-b2c3d4e5",
        "GBPUSD", "5m", "sell", 1767225600
    )
    record_execution_quote(
        account_mode="demo", client_request_id="tsl-candidate-2",
        instrument="GBPUSD", action="open", bid=1.2, ask=1.2001,
        quote_timestamp="2026-01-01T00:00:00Z", point_digits=5
    )
    record_execution_fill(
        account_mode="demo", client_request_id="tsl-candidate-2",
        deal_id="10003", position_id="90002", instrument="GBPUSD",
        direction="sell", fill_price=1.2,
        fill_timestamp="2026-01-01T00:00:01Z", volume="0.01"
    )
    item = {"event_time": "2026-01-01T00:10:00Z", "deal": {
        "deal_id": "10004", "position_id": "90002", "type": "close",
        "instrument": "GBPUSD", "profit": {"amount": "2.00", "currency": "USD"},
        "commission": "-0.10"
    }}
    result = main._ingest_demo_closed_deals([item])
    assert result["outcomes_imported"] == 0
    assert ai_supervisor.strategy_metrics("ens8six-v1-5m-b2c3d4e5")["closed_demo_trades"] == 0


def test_demo_history_sync_reads_demo_only_and_resumes_pages(monkeypatch):
    import main

    calls = []
    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": True}})
    class FakeClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()
        def read_deals(self, from_time=None, cursor=None, limit=200):
            calls.append({"from_time": from_time, "cursor": cursor, "limit": limit})
            if cursor is None:
                return {"items": [{"deal": {"deal_id": "1"}}], "has_more": True, "next_cursor": "next-1"}
            assert cursor == "next-1"
            return {"items": [{"deal": {"deal_id": "2"}}], "has_more": False}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    imported = {}
    def fake_ingest(items):
        imported["items"] = items
        return {"closed_deals_observed": 0, "outcomes_imported": 0, "outcomes_skipped": 0}
    monkeypatch.setattr(main, "_ingest_demo_closed_deals", fake_ingest)
    monkeypatch.setattr(main, "_AI_DEMO_SYNC_LAST_AT", None)
    monkeypatch.setattr(main, "_AI_DEMO_SYNC_CURSOR", None)

    result = main._sync_demo_learning_history()
    assert result["pages_read"] == 2
    assert result["items_scanned"] == 2
    assert len(calls) == 2
    assert calls[0]["from_time"] is not None
    assert calls[1]["cursor"] == "next-1"
    assert len(imported["items"]) == 2


def test_demo_history_sync_rejects_missing_pagination_cursor(monkeypatch):
    import main

    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": True}})
    class FakeClient:
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_deals(self, from_time=None, cursor=None, limit=200):
            return {"items": [], "has_more": True, "next_cursor": None}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    monkeypatch.setattr(main, "_AI_DEMO_SYNC_LAST_AT", None)
    monkeypatch.setattr(main, "_AI_DEMO_SYNC_CURSOR", None)
    with pytest.raises(ValueError, match="pagination_cursor_missing"):
        main._sync_demo_learning_history()


def test_supervisor_review_uses_sequential_fallback_not_parallel_fanout(tmp_path, monkeypatch):
    import main
    from fastapi.testclient import TestClient

    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "dual.sqlite3"))
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "z" * 40)
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key-not-real")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key-not-real")
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "gemini")
    monkeypatch.setenv("TSL_AI_OPENAI_FREE_TIER_CONFIRMED", "true")
    calls = []

    async def fake_openai(snapshot):
        calls.append("openai")
        return {"configured": True, "status": "reviewed", "review": {
            "severity": "warning", "summary": "OpenAI fallback", "findings": [],
            "recommended_checks": [], "strategy_observations": []},
            "execution": "advisory_only"}

    async def fake_gemini(provider, snapshot, system_prompt=None):
        calls.append(provider)
        assert system_prompt is not None and "read-only production reliability supervisor" in system_prompt
        return {"provider": "gemini", "configured": True, "status": "provider_error",
                "http_status": 429, "message": "quota limited"}

    monkeypatch.setattr(main.ai_supervisor, "review_operational_snapshot", fake_openai)
    monkeypatch.setattr(main, "review_with_provider", fake_gemini)
    client = TestClient(main.app)
    response = client.post("/ai/supervisor/review", headers={"X-Admin-Token": "z" * 40})
    assert response.status_code == 200
    data = response.json()
    assert calls == ["gemini", "openai"]
    assert data["gemini"]["http_status"] == 429
    assert data["openai"]["status"] == "reviewed"
    assert data["selected_provider"] == "openai"
    assert data["can_execute_orders"] is False
    assert data["can_change_settings"] is False
    assert data["can_enable_real_trading"] is False
    assert len(main.ai_supervisor.recent_events("system")) == 2


def test_supervisor_status_reports_both_provider_configurations(monkeypatch):
    from main import ai_supervisor_status

    monkeypatch.setenv("APP_CONFIG_TOKEN", "s" * 40)
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key-not-real")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key-not-real")
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "gemini")
    monkeypatch.delenv("TSL_AI_OPENAI_FREE_TIER_CONFIRMED", raising=False)
    result = ai_supervisor_status(x_admin_token="s" * 40)
    assert result["openai"]["configured"] is True
    assert result["gemini"]["configured"] is True
    assert result["automatic_review"]["enabled"] is True
    assert result["automatic_review"]["mode"] == "scheduled_single_provider_quota_aware_review"
    assert "openai" not in result["automatic_review"]["providers"]
    assert result["real_trading_enabled_by_ai"] is False
