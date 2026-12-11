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
    monkeypatch.delenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", raising=False)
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


def test_demo_close_is_not_learned_until_exness_cost_semantics_are_verified(tmp_path, monkeypatch):
    import main

    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "ai.sqlite3"))
    item = {"event_time": "2026-01-01T00:10:00Z", "deal": {
        "deal_id": "10002", "position_id": "90001", "type": "close",
        "instrument": "EURUSD", "volume": "0.01",
        "profit": {"amount": "2.00", "currency": "USD"},
        "commission": "0.10", "swap": "0.00", "fee": "0.00"
    }}
    first = main._ingest_demo_closed_deals([item])
    second = main._ingest_demo_closed_deals([item])
    assert first["closed_deals_observed"] == 1
    assert first["outcomes_imported"] == 0
    assert first["outcomes_skipped"] == 1
    assert first["net_pnl_enabled"] is False
    assert first["blocker"] == "broker_cost_sign_and_currency_semantics_unverified"
    assert second["outcomes_imported"] == 0
    assert ai_supervisor.strategy_metrics("ens8six-v1-5m-a1b2c3d4")["closed_demo_trades"] == 0
    events = ai_supervisor.recent_events("demo")
    assert any(event["payload"].get("status") == "closed_cost_semantics_unverified" for event in events)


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


def test_demo_history_sync_reads_demo_only_and_resumes_pages(tmp_path, monkeypatch):
    import main
    import demo_history_sync

    monkeypatch.setenv("TSL_DEMO_HISTORY_DB_PATH", str(tmp_path / "demo-history.sqlite3"))
    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": True}})
    calls = []
    class FakeClient:
        account_id = "123456"
        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()
        def read_account(self):
            return {"account_id": self.account_id}
        def read_limits(self):
            return {"limits": {"rest": {"methods": [{
                "api_operation_id": "getDealsHistory",
                "rate_limit": {"limit": 1000, "window_seconds": 1},
                "limits": {"history_age_days": 30, "history_range_days": 30}
            }, {
                "api_operation_id": "getOrdersHistory",
                "rate_limit": {"limit": 1000, "window_seconds": 1},
                "limits": {"history_age_days": 30, "history_range_days": 30}
            }], "global_account_rate": {"limit": 1000, "window_seconds": 1}}}}
        def read_orders(self, from_time=None, to_time=None, cursor=None, limit=200):
            return {"items": [{"event_time": "2026-01-01T00:11:00Z", "order": {
                "order_id": "501", "position_id": "10", "order_type": "market",
                "state": "filled", "direction": "buy", "instrument": "EURUSD",
                "price": "1.1000", "volume": "0.01",
                "create_time": "2026-01-01T00:10:00Z"}}], "has_more": False}
        def read_deals(self, from_time=None, to_time=None, cursor=None, limit=200):
            calls.append({"from_time": from_time, "to_time": to_time, "cursor": cursor, "limit": limit})
            if cursor is None:
                return {"items": [
                    {"event_time": "2026-01-01T00:00:00Z", "deal": {"deal_id": "1", "type": "open"}},
                    {"event_time": "2026-01-01T00:05:00Z", "deal": {"deal_id": "2", "type": "close"}}
                ], "has_more": True, "next_cursor": "next-1"}
            assert cursor == "next-1"
            return {"items": [
                {"event_time": "2026-01-01T00:10:00Z", "deal": {"deal_id": "3", "type": "balance"}}
            ], "has_more": False}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    imported = {}
    def fake_ingest(items):
        imported["items"] = items
        return {"closed_deals_observed": len(items), "outcomes_imported": 0, "outcomes_skipped": len(items)}
    monkeypatch.setattr(main, "_ingest_demo_closed_deals", fake_ingest)

    result = main._sync_demo_learning_history()
    assert result["pages_read"] == 2
    assert result["items_scanned"] == 3
    assert len(calls) == 2
    assert calls[0]["from_time"] and calls[0]["to_time"]
    assert calls[1]["cursor"] == "next-1"
    assert len(imported["items"]) == 1
    ledger = demo_history_sync.status("123456")
    assert ledger["deals_stored"] == 3
    assert ledger["deal_types"] == {"balance": 1, "close": 1, "open": 1}
    assert result["pagination_resumable"] is True


def test_demo_history_sync_rejects_missing_pagination_cursor(tmp_path, monkeypatch):
    import main
    monkeypatch.setenv("TSL_DEMO_HISTORY_DB_PATH", str(tmp_path / "demo-history.sqlite3"))
    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": True}})
    class FakeClient:
        account_id = "123456"
        @classmethod
        def from_profile(cls, mode):
            return cls()
        def read_account(self):
            return {"account_id": self.account_id}
        def read_limits(self):
            return {"limits": {"rest": {"methods": [{
                "api_operation_id": "getDealsHistory",
                "rate_limit": {"limit": 1000, "window_seconds": 1},
                "limits": {"history_age_days": 30, "history_range_days": 30}
            }], "global_account_rate": {"limit": 1000, "window_seconds": 1}}}}
        def read_deals(self, **kwargs):
            return {"items": [], "has_more": True, "next_cursor": None}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    with pytest.raises(ValueError, match="pagination_cursor_missing"):
        main._sync_demo_learning_history()


def test_supervisor_review_prefers_zai_and_uses_sequential_fallback(tmp_path, monkeypatch):
    import main
    from fastapi.testclient import TestClient

    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "dual.sqlite3"))
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "z" * 40)
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key-not-real")
    monkeypatch.setenv("ZAI_API_KEY", "test-zai-key-not-real")
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "gemini,zai")
    calls = []

    async def fake_review(provider, snapshot, system_prompt=None):
        calls.append(provider)
        assert system_prompt is not None and "read-only production reliability supervisor" in system_prompt
        if provider == "zai":
            return {"provider": provider, "configured": True, "status": "provider_error",
                    "http_status": 429, "message": "quota limited"}
        return {"provider": provider, "configured": True, "status": "ok",
                "review": {"bias": "neutral", "risk_level": "low", "red_flags": [],
                           "missing_data": [], "summary": "Supervisor fallback succeeded"},
                "usage": {"input_tokens": 20, "output_tokens": 10},
                "execution": "advisory_only"}

    monkeypatch.setattr(main, "review_with_provider", fake_review)
    client = TestClient(main.app)
    response = client.post("/ai/supervisor/review", headers={"X-Admin-Token": "z" * 40})
    assert response.status_code == 200
    data = response.json()
    assert calls == ["zai", "gemini"]
    assert data["zai"]["http_status"] == 429
    assert data["gemini"]["status"] == "ok"
    assert data["selected_provider"] == "gemini"
    assert data["can_execute_orders"] is False
    assert data["can_change_settings"] is False
    assert data["can_enable_real_trading"] is False
    assert len(main.ai_supervisor.recent_events("system")) == 2


def test_supervisor_status_reports_both_provider_configurations(monkeypatch):
    from main import ai_supervisor_status

    monkeypatch.setenv("APP_CONFIG_TOKEN", "s" * 40)
    monkeypatch.setenv("ZAI_API_KEY", "test-zai-key-not-real")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key-not-real")
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "gemini,zai")
    result = ai_supervisor_status(x_admin_token="s" * 40)
    assert result["zai"]["configured"] is True
    assert result["gemini"]["configured"] is True
    assert result["automatic_review"]["enabled"] is True
    assert result["automatic_review"]["mode"] == "independent_all_eligible_providers_quota_aware"
    assert result["automatic_review"]["primary_provider"] == "local"
    assert result["automatic_review"]["coordination_mode"] == "local_primary_coordinator_with_quota_aware_external_advisory_fallback"
    assert set(result["automatic_review"]["providers"]) == {"gemini", "zai"}
    assert result["real_trading_enabled_by_ai"] is False


def test_demo_trade_learning_accepts_all_supported_timeframes(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "journal.sqlite3"))
    for index, timeframe in enumerate(("1m", "5m", "15m", "30m", "1h", "4h")):
        result = ai_supervisor.record_demo_trade(
            f"frame-deal-{index}", "frame-strategy", "EURUSD", timeframe,
            "buy", 1.0, "USD", f"2026-01-01T00:0{index}:00Z", True
        )
        assert result["recorded"] is True


def test_error_diagnosis_uses_deterministic_journal_evidence_without_fake_tool_claims(monkeypatch):
    import main
    from fastapi.testclient import TestClient

    token = "diagnosis-test-token-" + ("x" * 32)
    monkeypatch.setenv("APP_CONFIG_TOKEN", token)
    events = [{
        "event_id": "test-event-429",
        "account_mode": "demo",
        "event_type": "risk_gate",
        "occurred_at": "2026-12-05T20:00:00Z",
        "payload": {
            "component": "auto_live_cycle",
            "reason": "exness_market_data_rate_limited_retry_in_120s",
            "instrument": "EURUSD",
            "timeframe": "5m",
        },
    }]

    monkeypatch.setattr(main.ai_supervisor, "recent_events", lambda limit=50: events)
    monkeypatch.setattr(main.ai_supervisor, "record_event", lambda **kwargs: True)

    response = TestClient(main.app).post(
        "/ai/supervisor/diagnose-errors",
        headers={"X-Admin-Token": token},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["source_events"][0]["event_id"] == "test-event-429"
    assert body["provider"] == "server_rules"
    assert body["diagnoses"][0]["type"] == "exness_rate_limit"
    assert body["diagnoses"][0]["evidence"]["retry_after_seconds"] == 120
    assert "get_recent_errors" not in body["reply"]
    assert body["orders_sent"] is False
    assert body["settings_changed"] is False


def test_event_journal_keeps_full_safe_diagnostic_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "diagnostics.sqlite3"))
    summary = "تفاصيل تشخيصية " * 45
    ai_supervisor.record_event(
        "http-5xx-diagnostic", "system", "exception",
        {
            "component": "/ai/providers",
            "request_method": "GET",
            "request_path": "/ai/providers",
            "error_type": "RuntimeError",
            "http_status": 500,
            "reason": "server_returned_http_5xx",
            "details": {
                "summary": summary,
                "source_event_ids": ["event-1", "event-2"],
                "private_key": "must-not-persist",
            },
        },
    )
    event = ai_supervisor.recent_events("system", 10)[0]
    payload = event["payload"]
    assert payload["request_method"] == "GET"
    assert payload["request_path"] == "/ai/providers"
    assert len(payload["details"]["summary"]) == len(summary)
    assert payload["details"]["source_event_ids"] == ["event-1", "event-2"]
    assert "private_key" not in json.dumps(payload)
    assert "must-not-persist" not in json.dumps(payload)


def test_error_diagnosis_includes_normalized_http_error_events(monkeypatch):
    import main
    from fastapi.testclient import TestClient

    token = "diagnosis-http-error-token-" + ("q" * 32)
    monkeypatch.setenv("APP_CONFIG_TOKEN", token)
    events = [{
        "event_id": "http-error:demo-deals-502",
        "account_mode": "demo",
        "event_type": "http_error",
        "occurred_at": "2026-12-06T08:02:00Z",
        "payload": {
            "request_method": "GET",
            "request_path": "/exness/accounts/demo/deals",
            "http_status": 502,
            "error_type": "http_5xx_response",
            "evidence": {"method": "GET", "path": "/exness/accounts/demo/deals",
                         "http_status": 502, "error_type": "http_5xx_response"},
        },
    }]
    monkeypatch.setattr(main.ai_supervisor, "recent_events", lambda limit=50: events)
    monkeypatch.setattr(main.ai_supervisor, "record_event", lambda **kwargs: True)

    response = TestClient(main.app).post(
        "/ai/supervisor/diagnose-errors",
        headers={"X-Admin-Token": token},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["source_events"][0]["event_id"] == "http-error:demo-deals-502"
    assert body["diagnoses"][0]["type"] == "server_5xx"
    assert body["diagnoses"][0]["evidence"]["http_status"] == 502
    assert body["diagnoses"][0]["evidence"]["path"] == "/exness/accounts/demo/deals"


def test_server_error_diagnostics_are_retained_without_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "journal.sqlite3"))
    assert ai_supervisor.record_event("http-error-test", "demo", "exception", {
        "component": "exness_deals",
        "error_type": "ExnessAPIError",
        "http_status": 502,
        "request_method": "GET",
        "request_path": "/exness/accounts/demo/deals",
        "stack_signature": "main.py:exness_account_deals:123|exness_api.py:_get_json:456",
        "diagnostic_summary": "Exness deals pipeline failed during deals_history",
        "api_key": "must-not-persist",
    })
    payload = ai_supervisor.recent_events("demo")[0]["payload"]
    assert payload["stack_signature"].startswith("main.py:")
    assert "deals_history" in payload["diagnostic_summary"]
    assert "api_key" not in json.dumps(payload)
    assert "must-not-persist" not in json.dumps(payload)


def test_operational_ai_review_excludes_real_account_event_details(monkeypatch):
    import asyncio
    import main

    captured = {}
    providers = ["gemini", "groq", "cloudflare", "zai"]
    monkeypatch.setattr(main, "_require_supervisor_admin", lambda token: None)
    monkeypatch.setattr(main, "ai_provider_status", lambda: {
        name: {"configured": True} for name in providers
    })
    monkeypatch.setattr(main.ai_provider_router, "available_providers", lambda configured: providers)
    monkeypatch.setattr(main.ai_supervisor, "status", lambda: {"enabled": True})
    monkeypatch.setattr(main.ai_supervisor, "list_strategies", lambda: [])
    monkeypatch.setattr(main.ai_supervisor, "recent_events", lambda mode, limit: [
        {"account_mode": mode, "event_type": "server_health", "payload": {"status": "ok"}}
    ] if mode != "real" else [
        {"account_mode": "real", "event_type": "execution_status",
         "payload": {"instrument": "EURUSD", "account_balance": "must-not-be-shared"}}
    ])

    async def fake_review(snapshot, operational=False, preferred_provider=None):
        captured.update(snapshot)
        return {
            "attempts": {name: {"status": "ok", "review": {"severity": "low"}}
                         for name in providers},
            "selected_provider": "zai",
            "provider_router": {},
            "fallback_exhausted": False,
        }

    monkeypatch.setattr(main, "_run_routed_ai_review", fake_review)
    monkeypatch.setattr(main.ai_supervisor, "record_event", lambda **kwargs: True)
    result = asyncio.run(main.ai_supervisor_review(x_admin_token="test-admin"))

    assert "recent_real_events" not in captured
    assert captured["real_account_event_details_shared"] is False
    assert "must-not-be-shared" not in json.dumps(captured)
    assert set(providers).issubset(result)
    assert result["execution"] == "advisory_only"
    assert result["can_execute_orders"] is False
    assert result["can_enable_real_trading"] is False



def test_real_history_without_optional_profile_does_not_create_alert(monkeypatch):
    import main

    recorded = []
    monkeypatch.setattr(main.ai_supervisor, "record_event",
                        lambda **kwargs: recorded.append(kwargs) or True)

    assert main._record_real_history_poll_event({
        "status": "skipped_no_real_profile", "account_mode": "real",
        "pages_read": 0, "items_scanned": 0,
    }) is False
    assert recorded == []


def test_real_history_progress_is_still_recorded(monkeypatch):
    import main

    recorded = []
    monkeypatch.setattr(main.ai_supervisor, "record_event",
                        lambda **kwargs: recorded.append(kwargs) or True)

    assert main._record_real_history_poll_event({
        "status": "completed", "pages_read": 2, "items_scanned": 4,
        "outcomes_imported": 0, "outcomes_skipped": 0,
    }) is True
    assert len(recorded) == 1
    assert recorded[0]["account_mode"] == "real"
    assert recorded[0]["payload"]["status"] == "completed"


def test_exception_stack_signature_contains_source_location_not_exception_text():
    import main

    try:
        raise RuntimeError("private token must never be persisted")
    except RuntimeError as exc:
        signature = main._exception_stack_signature(exc)

    assert "test_ai_supervisor.py" in signature
    assert "RuntimeError" not in signature
    assert "private token" not in signature
