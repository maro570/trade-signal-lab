import pytest

import demo_history_sync


def _limits(age=9, span=3):
    return {"limits": {"rest": {"methods": [{
        "api_operation_id": "getDealsHistory",
        "rate_limit": {"limit": 1000, "window_seconds": 1},
        "limits": {"history_age_days": age, "history_range_days": span}
    }], "global_account_rate": {"limit": 1000, "window_seconds": 1}}}}}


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
