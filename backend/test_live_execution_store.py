import pytest
from live_execution_store import reserve_request, update_request, recent_requests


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


def test_live_journal_daily_cap(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "live.sqlite3"))
    reserve_request("live-test-003", {"instrument": "EURUSD", "side": "buy", "volume": "0.01"}, 1)
    with pytest.raises(ValueError, match="Daily live request limit"):
        reserve_request("live-test-004", {"instrument": "GBPUSD", "side": "sell", "volume": "0.01"}, 1)
