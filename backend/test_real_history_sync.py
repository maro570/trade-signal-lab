import pytest
import real_history_sync
import real_order_history_sync


def _limits():
    return {"limits": {"rest": {"methods": [
        {"api_operation_id": "getDealsHistory",
         "rate_limit": {"limit": 1000, "window_seconds": 1},
         "limits": {"history_age_days": 1, "history_range_days": 1}},
        {"api_operation_id": "getOrdersHistory",
         "rate_limit": {"limit": 1000, "window_seconds": 1},
         "limits": {"history_age_days": 1, "history_range_days": 1}},
    ], "global_account_rate": {"limit": 1000, "window_seconds": 1}}}}


def test_real_history_is_separate_and_never_claims_lifetime_or_net_pnl(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_REAL_HISTORY_DB_PATH", str(tmp_path / "real.sqlite3"))
    monkeypatch.setenv("TSL_DEMO_HISTORY_DB_PATH", str(tmp_path / "demo.sqlite3"))
    observed = []
    result = real_history_sync.sync(
        "987654", _limits(),
        lambda **kwargs: {"items": [
            {"event_time": "2026-01-01T00:00:00Z",
             "deal": {"deal_id": "501", "type": "close", "instrument": "EURUSD",
                      "profit": {"amount": "4.20", "currency": "USD"}}}
        ], "has_more": False},
        lambda items: observed.extend(items) or {
            "closed_deals_observed": len(items), "outcomes_imported": 0,
            "outcomes_skipped": len(items), "net_pnl_enabled": False},
        max_pages=1,
    )
    assert result["account_lifetime_complete"] is False
    assert result["outcomes_imported"] == 0
    assert real_history_sync.status("987654")["account_mode"] == "real"
    assert real_history_sync.status("987654")["deals_stored"] == 1
    assert observed
    assert real_history_sync.status("123456")["deals_stored"] == 0


def test_real_and_demo_ledgers_use_different_database_files(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_REAL_HISTORY_DB_PATH", str(tmp_path / "real.sqlite3"))
    monkeypatch.setenv("TSL_DEMO_HISTORY_DB_PATH", str(tmp_path / "demo.sqlite3"))
    real_history_sync.status("987654")
    assert (tmp_path / "real.sqlite3").exists()
    assert not (tmp_path / "demo.sqlite3").exists()


def test_real_order_history_status_is_marked_real(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_REAL_HISTORY_DB_PATH", str(tmp_path / "real.sqlite3"))
    status = real_order_history_sync.status("987654")
    assert status["account_mode"] == "real"
    assert status["account_lifetime_complete"] is False
    assert status["execution"] == "read_only_order_history_no_orders_sent"


def test_missing_real_deal_history_completion_flag_does_not_advance_checkpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_REAL_HISTORY_DB_PATH", str(tmp_path / "real.sqlite3"))
    with pytest.raises(ValueError, match="completion_unknown"):
        real_history_sync.sync(
            "987655", _limits(),
            lambda **kwargs: {"items": []},
            lambda items: {"outcomes_imported": 0}, max_pages=1)
    assert real_history_sync.status("987655")["sync_state"]["completed"] is False
