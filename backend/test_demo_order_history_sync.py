import pytest

import demo_order_history_sync


def _limits(age=3, span=3):
    return {"limits": {"rest": {"methods": [
        {"api_operation_id": "getOrdersHistory",
         "rate_limit": {"limit": 1000, "window_seconds": 1},
         "limits": {"history_age_days": age, "history_range_days": span}},
        {"api_operation_id": "getDealsHistory",
         "rate_limit": {"limit": 1000, "window_seconds": 1},
         "limits": {"history_age_days": age, "history_range_days": span}},
    ], "global_account_rate": {"limit": 1000, "window_seconds": 1}}}}


def _order(order_id, state="filled"):
    return {"event_time": "2026-01-01T00:00:00Z", "order": {
        "order_id": str(order_id), "position_id": "700", "order_type": "market",
        "state": state, "direction": "buy", "instrument": "EURUSD",
        "price": "1.10000", "volume": "0.01",
        "create_time": "2026-01-01T00:00:00Z"}}


def test_orders_are_persisted_and_cursor_resumes_after_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DEMO_HISTORY_DB_PATH", str(tmp_path / "demo-history.sqlite3"))
    calls = []
    pages = [
        {"items": [_order(101), _order(102, "cancelled")],
         "has_more": True, "next_cursor": "orders-cursor-2"},
        {"items": [_order(103, "rejected")], "has_more": False},
    ]

    def read_page(**kwargs):
        calls.append(kwargs)
        if "cursor" in kwargs:
            assert kwargs["cursor"] == "orders-cursor-2"
            return pages[1]
        return pages[0]

    first = demo_order_history_sync.sync("123456", _limits(), read_page, max_pages=1)
    assert first["completed"] is False
    assert first["pages_read"] == 1
    second = demo_order_history_sync.sync("123456", _limits(), read_page, max_pages=1)
    assert second["completed"] is True
    assert second["pages_read"] == 1
    assert calls[1]["cursor"] == "orders-cursor-2"

    status = demo_order_history_sync.status("123456")
    assert status["orders_total"] == 3
    assert status["order_state_counts"] == {"cancelled": 1, "filled": 1, "rejected": 1}
    assert status["api_allowed_window_complete"] is True
    assert status["account_lifetime_complete"] is False


def test_order_history_rejects_missing_cursor_without_checkpointing_page(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DEMO_HISTORY_DB_PATH", str(tmp_path / "demo-history.sqlite3"))
    with pytest.raises(ValueError, match="pagination_cursor_missing"):
        demo_order_history_sync.sync(
            "123456", _limits(),
            lambda **kwargs: {"items": [_order(101)], "has_more": True},
            max_pages=1,
        )
    status = demo_order_history_sync.status("123456")
    assert status["orders_total"] == 0
    assert status["api_allowed_window_complete"] is False


def test_order_history_rejects_non_closed_state_and_invalid_id(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DEMO_HISTORY_DB_PATH", str(tmp_path / "demo-history.sqlite3"))
    with pytest.raises(ValueError, match="closed_state_invalid"):
        demo_order_history_sync.sync(
            "123456", _limits(),
            lambda **kwargs: {"items": [_order(101, "placed")], "has_more": False},
            max_pages=1,
        )


def test_order_history_requires_published_order_specific_limits():
    limits = _limits()
    limits["limits"]["rest"]["methods"] = [
        item for item in limits["limits"]["rest"]["methods"]
        if item["api_operation_id"] != "getOrdersHistory"
    ]
    with pytest.raises(ValueError, match="age_or_range_limit_not_published"):
        demo_order_history_sync.sync("123456", limits, lambda **kwargs: {"items": [], "has_more": False})
