import pytest
from live_execution_store import reserve_request, update_request, recent_requests
from main import _live_daily_open_limit


def test_live_journal_reserves_once_and_blocks_reuse(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "live.sqlite3"))
    payload = {"instrument": "EURUSD", "side": "buy", "volume": "0.01"}
    result = reserve_request("live-test-001", payload, 3)
    assert result["reserved"] is True
    assert result["daily_requests_used"] == 1
    with pytest.raises(ValueError, match="already been used"):
        reserve_request("live-test-001", payload, 3)
    update_request("live-test-001", "accepted", "12345", "ACK")
    rows = recent_requests()
    assert rows[0]["status"] == "accepted"
    assert rows[0]["operation_id"] == "12345"


def test_live_journal_rejects_key_reuse_with_different_payload(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "live.sqlite3"))
    reserve_request("live-test-002", {"instrument": "EURUSD", "side": "buy", "volume": "0.01"}, 3)
    with pytest.raises(ValueError, match="different request"):
        reserve_request("live-test-002", {"instrument": "GBPUSD", "side": "sell", "volume": "0.01"}, 3)


def test_live_journal_enforces_three_daily_opening_requests(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "live.sqlite3"))
    for index in range(1, 4):
        result = reserve_request(
            f"daily-cap-open-{index}",
            {"instrument": "EURUSD", "side": "buy", "volume": "0.01"},
            3,
        )
        assert result["reserved"] is True
        assert result["daily_requests_used"] == index
        assert result["daily_limit"] == 3
    with pytest.raises(ValueError, match="Daily live request limit"):
        reserve_request(
            "daily-cap-open-004",
            {"instrument": "GBPUSD", "side": "sell", "volume": "0.01"},
            3,
        )


def test_live_journal_daily_cap(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "live.sqlite3"))
    reserve_request("live-test-003", {"instrument": "EURUSD", "side": "buy", "volume": "0.01"}, 1)
    with pytest.raises(ValueError, match="Daily live request limit"):
        reserve_request("live-test-004", {"instrument": "GBPUSD", "side": "sell", "volume": "0.01"}, 1)

def test_close_requests_are_journaled_but_do_not_consume_open_trade_limit(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "live.sqlite3"))
    reserve_request("open-cap-001", {"instrument": "EURUSD", "side": "buy", "volume": "0.01"}, 1)
    closed = reserve_request("close-cap-001", {
        "action": "close", "instrument": "EURUSD", "side": "buy",
        "volume": "0.01", "position_id": "12345"}, 1)
    assert closed["reserved"] is True
    assert closed["daily_requests_used"] == 1
    with pytest.raises(ValueError, match="Daily live request limit"):
        reserve_request("open-cap-002", {"instrument": "GBPUSD", "side": "sell", "volume": "0.01"}, 1)
    update_request("close-cap-001", "accepted", "90002", "close ACK")
    row = next(x for x in recent_requests() if x["idempotency_key"] == "close-cap-001")
    assert row["action"] == "close"
    assert row["status"] == "accepted"


def test_position_lookup_returns_only_correlated_open_fill(monkeypatch, tmp_path):
    from live_execution_store import (
        record_execution_quote, record_execution_fill, execution_fill_for_position
    )
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "live.sqlite3"))
    record_execution_quote(
        account_mode="demo", client_request_id="open-request",
        instrument="EURUSD", action="open", bid=1.1, ask=1.1001,
        quote_timestamp="2026-01-01T00:00:00Z", point_digits=5
    )
    record_execution_fill(
        account_mode="demo", client_request_id="open-request", deal_id="12301",
        position_id="90001", instrument="EURUSD", direction="buy",
        fill_price=1.1001, fill_timestamp="2026-01-01T00:00:01Z", volume="0.01"
    )
    record_execution_quote(
        account_mode="demo", client_request_id="close-request",
        instrument="EURUSD", action="close", bid=1.101, ask=1.1011,
        quote_timestamp="2026-01-01T00:10:00Z", point_digits=5
    )
    record_execution_fill(
        account_mode="demo", client_request_id="close-request", deal_id="12302",
        position_id="90001", instrument="EURUSD", direction="sell",
        fill_price=1.101, fill_timestamp="2026-01-01T00:10:01Z", volume="0.01"
    )
    found = execution_fill_for_position("demo", "90001")
    assert found["client_request_id"] == "open-request"
    assert found["deal_id"] == "12301"
    assert execution_fill_for_position("real", "90001") is None


def test_application_daily_open_limit_is_three_and_cannot_be_disabled_or_raised(monkeypatch):
    monkeypatch.delenv("LIVE_TRADING_MAX_DAILY_TRADES", raising=False)
    assert _live_daily_open_limit() == 3
    monkeypatch.setenv("LIVE_TRADING_MAX_DAILY_TRADES", "2")
    assert _live_daily_open_limit() == 2
    monkeypatch.setenv("LIVE_TRADING_MAX_DAILY_TRADES", "0")
    assert _live_daily_open_limit() == 1
    monkeypatch.setenv("LIVE_TRADING_MAX_DAILY_TRADES", "99")
    assert _live_daily_open_limit() == 3
    monkeypatch.setenv("LIVE_TRADING_MAX_DAILY_TRADES", "invalid")
    assert _live_daily_open_limit() == 3


def test_execution_cost_observations_include_broker_commission_and_fees(monkeypatch, tmp_path):
    from live_execution_store import record_execution_quote, record_execution_fill, execution_cost_observations
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "live-cost.sqlite3"))
    record_execution_quote(
        account_mode="demo", client_request_id="cost-request", instrument="EURUSD",
        action="open", bid=1.1, ask=1.1001, quote_timestamp="2026-01-01T00:00:00Z", point_digits=5
    )
    record_execution_fill(
        account_mode="demo", client_request_id="cost-request", deal_id="123456789",
        position_id="cost-position", instrument="EURUSD", direction="buy",
        fill_price=1.1002, fill_timestamp="2026-01-01T00:00:01Z", volume="0.01",
        commission=0.12, swap=0.01, fee=0.02
    )
    rows = execution_cost_observations("demo")
    assert len(rows) == 1
    assert rows[0]["commission"] == pytest.approx(0.12)
    assert rows[0]["swap"] == pytest.approx(0.01)
    assert rows[0]["fee"] == pytest.approx(0.02)
