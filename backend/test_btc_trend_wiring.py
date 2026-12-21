"""The journal's two endpoints: a read-only summary, and a tick that refuses anything but demo."""
import os

import main


def _client(tmp_path, monkeypatch, mode):
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    monkeypatch.setenv("TSL_API_TOKEN", "wiring-test-api-token-0000000000000001")
    monkeypatch.setenv("TSL_ADMIN_TOKEN", "wiring-test-admin-token-00000000000001")
    monkeypatch.setenv("TSL_BTC_TREND_PAPER", "1")
    import auto_live
    auto_live.select_account(mode)
    auto_live.set_state(account_mode=mode, armed="0")
    from fastapi.testclient import TestClient
    return TestClient(main.app)


def test_the_summary_is_readable_and_says_it_sends_nothing(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, "demo")
    response = client.get("/demo/btc-trend/summary",
                          headers={"X-API-Key": os.environ["TSL_API_TOKEN"]})
    assert response.status_code == 200
    body = response.json()
    assert body["execution"] == "paper_only_no_orders_sent"
    assert body["summary"]["instrument"] == "BTCUSD"
    assert "weekly_reads" in body["summary"]


def test_a_tick_requires_admin_and_refuses_a_real_account(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, "real")
    headers = {"X-API-Key": os.environ["TSL_API_TOKEN"]}
    assert client.post("/demo/btc-trend/tick", headers=headers).status_code == 403
    response = client.post("/demo/btc-trend/tick",
                           headers={**headers, "X-Admin-Token": os.environ["TSL_ADMIN_TOKEN"]})
    assert response.status_code == 200
    assert response.json()["skipped"] == "disabled"
