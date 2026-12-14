import pytest

import demo_history_sync


def _limits(age=9, span=3):
    return {"limits": {"rest": {"methods": [{
        "api_operation_id": "getDealsHistory",
        "rate_limit": {"limit": 1000, "window_seconds": 1},
        "limits": {"history_age_days": age, "history_range_days": span}
    }, {
        "api_operation_id": "getOrdersHistory",
        "rate_limit": {"limit": 1000, "window_seconds": 1},
        "limits": {"history_age_days": age, "history_range_days": span}
    }], "global_account_rate": {"limit": 1000, "window_seconds": 1}}}}


def test_history_limits_must_be_explicit_and_account_specific():
    assert demo_history_sync.extract_deal_history_limits(_limits()) == (9, 3)
    with pytest.raises(ValueError, match="not_published"):
        demo_history_sync.extract_deal_history_limits({
            "limits": {"rest": {"methods": [{
                "api_operation_id": "getDealsHistory", "limits": {"history_age_days": 9}
            }]}}
        })


def test_pages_are_persisted_with_cursor_and_resume_after_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DEMO_HISTORY_DB_PATH", str(tmp_path / "history.sqlite3"))
    calls = []
    first_page = {
        "items": [
            {"event_time": "2026-01-01T00:00:00Z", "deal": {"deal_id": "101", "type": "open"}},
            {"event_time": "2026-01-01T00:01:00Z", "deal": {"deal_id": "102", "type": "close"}},
            {"event_time": "2026-01-01T00:02:00Z", "deal": {"deal_id": "103", "type": "balance"}},
        ],
        "has_more": True, "next_cursor": "opaque-next"
    }
    second_page = {
        "items": [{"event_time": "2026-01-01T00:03:00Z",
                   "deal": {"deal_id": "104", "type": "swap_fee"}}],
        "has_more": False
    }
    imported = []
    def ingest(items):
        imported.extend(items)
        return {"closed_deals_observed": len(items), "outcomes_imported": 0,
                "outcomes_skipped": len(items)}

    def read_first(**kwargs):
        calls.append(kwargs)
        return first_page

    first = demo_history_sync.sync("123456", _limits(age=1, span=1),
                                   read_first, ingest, max_pages=1)
    assert first["completed"] is False
    assert first["pages_read"] == 1
    assert calls[0]["from_time"] and calls[0]["to_time"]
    assert demo_history_sync.status("123456")["deals_stored"] == 3

    def read_after_restart(**kwargs):
        calls.append(kwargs)
        return second_page

    second = demo_history_sync.sync("123456", _limits(age=1, span=1),
                                    read_after_restart, ingest, max_pages=1)
    assert calls[1] == {"cursor": "opaque-next", "limit": 200}
    assert second["completed"] is True
    report = demo_history_sync.status("123456")
    assert report["deals_stored"] == 4
    assert report["deal_types"] == {"balance": 1, "close": 1, "open": 1, "swap_fee": 1}
    assert report["api_allowed_window_complete"] is True
    assert report["account_lifetime_complete"] is False
    assert len(imported) == 1


def test_invalid_deal_or_event_time_does_not_advance_checkpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DEMO_HISTORY_DB_PATH", str(tmp_path / "history.sqlite3"))
    def read_bad(**kwargs):
        return {"items": [{"event_time": "not-a-date",
                           "deal": {"deal_id": "105", "type": "close"}}],
                "has_more": False}
    with pytest.raises(ValueError, match="event_time_invalid"):
        demo_history_sync.sync("654321", _limits(age=2, span=1), read_bad,
                               lambda items: {"outcomes_imported": 0}, max_pages=1)
    report = demo_history_sync.status("654321")
    assert report["deals_stored"] == 0
    assert report["sync_state"]["completed"] is False


def test_duplicate_pages_do_not_duplicate_broker_deals(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DEMO_HISTORY_DB_PATH", str(tmp_path / "history.sqlite3"))
    payload = {"items": [{"event_time": "2026-01-01T00:00:00Z",
                          "deal": {"deal_id": "106", "type": "balance"}}],
               "has_more": False}
    for _ in range(2):
        demo_history_sync.sync("789012", _limits(age=1, span=1),
                               lambda **kwargs: payload,
                               lambda items: {"outcomes_imported": 0}, max_pages=1)
    assert demo_history_sync.status("789012")["deals_stored"] == 1

def test_demo_history_admin_endpoints_are_protected_and_read_only(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("TSL_DEMO_HISTORY_DB_PATH", str(tmp_path / "history.sqlite3"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "h" * 40)
    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": False}})
    client = TestClient(main.app)
    assert client.get("/ai/supervisor/demo-history/status").status_code == 403
    response = client.get("/ai/supervisor/demo-history/status",
                          headers={"X-Admin-Token": "h" * 40})
    assert response.status_code == 200
    assert response.json()["status"] == "skipped_no_demo_profile"
    assert client.post("/ai/supervisor/demo-history/sync",
                       headers={"X-Admin-Token": "wrong"}).status_code == 403


def test_evidence_report_aggregates_without_exposing_raw_deal_ids(tmp_path, monkeypatch):
    import json

    monkeypatch.setenv("TSL_DEMO_HISTORY_DB_PATH", str(tmp_path / "history.sqlite3"))
    page = {"items": [
        {"event_time": "2026-01-01T00:00:00Z", "deal": {
            "deal_id": "201", "order_id": "900", "type": "open", "instrument": "EURUSD", "position_id": "p1"}},
        {"event_time": "2026-01-01T00:10:00Z", "deal": {
            "deal_id": "202", "order_id": "901", "type": "close", "instrument": "EURUSD", "position_id": "p1",
            "volume": "0.01", "commission": "-0.10",
            "profit": {"amount": "2.50", "currency": "USD"}}},
        {"event_time": "2026-01-01T00:11:00Z", "deal": {
            "deal_id": "203", "type": "swap_fee", "instrument": "EURUSD",
            "profit": {"amount": "-0.02", "currency": "USD"}}},
    ], "has_more": False}
    demo_history_sync.sync("123456", _limits(age=1, span=1),
                           lambda **kwargs: page,
                           lambda items: {"outcomes_imported": 0}, max_pages=1)
    import demo_order_history_sync
    demo_order_history_sync.sync(
        "123456", _limits(),
        lambda **kwargs: {"items": [{"event_time": "2026-01-01T00:12:00Z",
            "order": {"order_id": "901", "position_id": "p1", "order_type": "market",
                      "state": "filled", "direction": "buy", "instrument": "EURUSD",
                      "price": "1.1000", "volume": "0.01",
                      "create_time": "2026-01-01T00:10:00Z"}}], "has_more": False},
        max_pages=1)
    report = demo_history_sync.evidence_report("123456")
    encoded = json.dumps(report)
    assert report["deals_total"] == 3
    assert report["deal_type_counts"] == {"close": 1, "open": 1, "swap_fee": 1}
    assert report["gross_close_profit_by_currency"] == {"USD": "2.50"}
    assert report["gross_profit_is_not_net_pnl"] is True
    assert report["historical_closed_orders_total"] == 1
    assert report["order_deal_linkage"]["deal_order_id_count"] == 2
    assert report["order_deal_linkage"]["closed_order_id_count"] == 1
    assert report["order_deal_linkage"]["matched_order_id_count"] == 1
    assert report["order_deal_linkage"]["unmatched_deal_order_id_count"] == 1
    assert report["order_deal_linkage"]["matched_position_id_count"] == 1
    assert report["order_deal_linkage"]["raw_identifiers_exposed"] is False
    assert report["position_lifecycle_summary"]["net_pnl_calculated"] is False
    assert report["raw_deals_and_identifiers_sent_to_ai"] is False
    assert '"deal_id"' not in encoded and '"position_id"' not in encoded and '"order_id"' not in encoded


def test_demo_history_review_calls_all_four_eligible_agents_without_side_effects(tmp_path, monkeypatch):
    import main
    from fastapi.testclient import TestClient

    monkeypatch.setenv("APP_CONFIG_TOKEN", "r" * 40)
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "learning.sqlite3"))
    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": True}})

    class FakeClient:
        account_id = "123456"
        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()
        def read_account(self):
            return {"account_id": self.account_id}
        def read_snapshot(self):
            return {
                "orders": [{"order_id": "7001", "state": "placed", "order_type": "limit",
                            "instrument": "EURUSD", "direction": "buy", "position_id": "8001"}],
                "positions": [{"position_id": "8001", "state": "open",
                               "instrument": "EURUSD", "direction": "buy"}],
                "account_state": {"balance": "500.00", "equity": "501.00"},
            }

    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    monkeypatch.setattr(main.demo_history_sync, "evidence_report",
                        lambda account_id: {"account_mode": "demo", "deals_total": 12,
                                            "coverage": {"api_allowed_window_complete": True,
                                                        "account_lifetime_complete": False},
                                            "order_history_api_window_complete": True,
                                            "raw_deals_and_identifiers_sent_to_ai": False})
    monkeypatch.setattr(main.ai_supervisor, "strategy_family_metrics",
                        lambda: {"account_mode": "demo", "results": []})
    monkeypatch.setattr(main.strategy_config_store, "get_config",
                        lambda: {"revision": 1, "strategies": {"s1": {"weight": 1.0, "enabled": True}}})
    monkeypatch.setattr(main.engine_config_store, "get_config",
                        lambda: {"revision": 2, "engines": {"e1": {"weight": 1.0, "enabled": True}}})
    monkeypatch.setattr(main, "ai_provider_status",
                        lambda: {name: {"configured": True} for name in ("gemini", "groq", "cloudflare", "zai")})
    monkeypatch.setattr(main.ai_provider_router, "available_providers",
                        lambda configured: ["gemini", "groq", "cloudflare", "zai"])
    monkeypatch.setattr(main.ai_provider_router, "reserve_request", lambda provider, tokens: True)
    monkeypatch.setattr(main.ai_provider_router, "record_result", lambda *args, **kwargs: None)
    monkeypatch.setattr(main.ai_provider_router, "status", lambda: {})
    monkeypatch.setattr(main.ai_supervisor, "record_event", lambda **kwargs: True)
    calls = []

    async def fake_review(provider, snapshot, system_prompt=None):
        calls.append(provider)
        assert snapshot["account_mode"] == "demo"
        assert snapshot["review_constraints"]["may_change_settings"] is False
        assert "raw_deals_and_identifiers_sent_to_ai" in snapshot["demo_history_evidence"]
        current = snapshot["demo_history_evidence"]["current_snapshot_summary"]
        assert current["pending_orders_count"] == 1
        assert current["open_positions_count"] == 1
        assert current["account_balances_or_equity_sent_to_ai"] is False
        assert current["raw_order_or_position_ids_sent_to_ai"] is False
        assert system_prompt and "Exness Demo evidence" in system_prompt
        return {"provider": provider, "status": "ok",
                "review": {"bias": "neutral", "risk_level": "low",
                           "red_flags": [], "missing_data": [], "summary": "Audited"},
                "usage": {"input_tokens": 10, "output_tokens": 10}}

    monkeypatch.setattr(main, "review_with_provider", fake_review)
    client = TestClient(main.app)
    response = client.post("/ai/supervisor/demo-history/review",
                           headers={"X-Admin-Token": "r" * 40})
    assert response.status_code == 200
    data = response.json()
    assert calls == ["gemini", "groq", "cloudflare", "zai"]
    assert data["all_four_reviewers_succeeded"] is True
    assert data["settings_changed"] is False
    assert data["orders_sent"] is False
    assert data["real_trading_enabled_by_ai"] is False


def test_current_demo_snapshot_is_summarized_without_ids_or_balances():
    import json
    import main

    summary = main._summarize_demo_current_snapshot({
        "orders": [
            {"order_id": "9001", "position_id": "8001", "state": "placed",
             "order_type": "limit", "instrument": "EURUSD", "direction": "buy"},
            {"order_id": "9002", "state": "filled", "order_type": "market",
             "instrument": "GBPUSD", "direction": "sell"},
        ],
        "positions": [
            {"position_id": "8001", "state": "open", "instrument": "EURUSD", "direction": "buy"},
        ],
        "account_state": {"balance": "500.00", "equity": "501.00"},
    })
    encoded = json.dumps(summary)
    assert summary["active_orders_count"] == 2
    assert summary["pending_orders_count"] == 1
    assert summary["open_positions_count"] == 1
    assert summary["orders_by_state"] == {"filled": 1, "placed": 1}
    assert summary["account_state_available"] is True
    assert summary["account_balances_or_equity_sent_to_ai"] is False
    assert "9001" not in encoded and "8001" not in encoded
    assert "500.00" not in encoded and "501.00" not in encoded


def test_cost_blocked_close_events_remain_pending_for_future_reprocessing(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DEMO_HISTORY_DB_PATH", str(tmp_path / "history.sqlite3"))
    page = {"items": [{"event_time": "2026-01-01T00:01:00Z",
                       "deal": {"deal_id": "8801", "type": "close"}}],
            "has_more": False}
    calls = []

    def deferred(items):
        calls.append("deferred")
        return {"closed_deals_observed": len(items), "outcomes_imported": 0,
                "outcomes_skipped": len(items), "deferred": True}

    first = demo_history_sync.sync("880088", _limits(age=1, span=1),
                                   lambda **kwargs: page, deferred, max_pages=1)
    assert first["learning_deferred"] is True
    assert demo_history_sync.status("880088")["close_deals_pending_learning"] == 1
    assert calls == ["deferred"]

    def resolved(items):
        calls.append("resolved")
        return {"closed_deals_observed": len(items), "outcomes_imported": len(items),
                "outcomes_skipped": 0}

    second = demo_history_sync.sync("880088", _limits(age=1, span=1),
                                    lambda **kwargs: {"items": [], "has_more": False},
                                    resolved, max_pages=1)
    assert second["outcomes_imported"] == 1
    assert second["learning_deferred"] is False
    assert demo_history_sync.status("880088")["close_deals_pending_learning"] == 0
    assert calls == ["deferred", "resolved"]


def test_missing_deal_history_completion_flag_does_not_advance_checkpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DEMO_HISTORY_DB_PATH", str(tmp_path / "history.sqlite3"))
    with pytest.raises(ValueError, match="completion_unknown"):
        demo_history_sync.sync(
            "654322", _limits(age=2, span=1),
            lambda **kwargs: {"items": []},
            lambda items: {"outcomes_imported": 0}, max_pages=1)
    assert demo_history_sync.status("654322")["sync_state"]["completed"] is False

def test_empty_demo_history_is_a_normal_completed_state(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DEMO_HISTORY_DB_PATH", str(tmp_path / "empty-history.sqlite3"))

    result = demo_history_sync.sync(
        "456789", _limits(age=1, span=1),
        lambda **kwargs: {"items": [], "has_more": False},
        lambda items: {"outcomes_imported": 0, "outcomes_skipped": 0,
                       "closed_deals_observed": 0},
        max_pages=1,
    )

    assert result["completed"] is True
    assert result["status"] == "completed"
    assert result["history_state"] == "no_history_yet"
    assert result["no_deals_found"] is True
    assert result["no_closed_trades"] is True
    assert result["items_scanned"] == 0
    assert result["pagination_resumable"] is True

    state = demo_history_sync.status("456789")
    assert state["history_state"] == "no_history_yet"
    assert state["no_deals_found"] is True
    assert state["deals_stored"] == 0


def test_demo_history_with_only_non_close_deals_is_not_an_empty_history(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DEMO_HISTORY_DB_PATH", str(tmp_path / "non-close-history.sqlite3"))
    result = demo_history_sync.sync(
        "456790", _limits(age=1, span=1),
        lambda **kwargs: {"items": [{
            "event_time": "2026-01-01T00:00:00Z",
            "deal": {"deal_id": "301", "type": "balance"},
        }], "has_more": False},
        lambda items: {"outcomes_imported": 0, "outcomes_skipped": 0,
                       "closed_deals_observed": 0},
        max_pages=1,
    )
    assert result["history_state"] == "history_without_closed_trades"
    assert result["no_deals_found"] is False
    assert result["no_closed_trades"] is True
