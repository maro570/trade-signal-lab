import json
import time

import auto_live
import main
from fastapi.testclient import TestClient


def test_pending_candidate_is_visible_and_rejectable(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    candidate = {
        "candidate_id": "demo-EURUSD-5m-123-BUY",
        "expires_at": int(time.time()) + 120,
        "instrument": "EURUSD",
        "side": "buy",
    }
    auto_live.set_state(armed="1", pending_candidate=json.dumps(candidate),
                        pending_expires_at=candidate["expires_at"],
                        pending_candidate_id=candidate["candidate_id"])
    client = TestClient(main.app)
    response = client.get("/exness/live/auto/pending")
    assert response.status_code == 200
    assert response.json()["pending"] is True
    rejected = client.post("/exness/live/auto/reject", json={"candidate_id": candidate["candidate_id"]})
    assert rejected.status_code == 200
    assert rejected.json()["decision"] == "REJECTED"
    assert client.get("/exness/live/auto/pending").json()["pending"] is False


def test_auto_live_approval_requires_explicit_confirmation(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "x" * 40)
    candidate = {"candidate_id": "demo-EURUSD-5m-123-BUY", "expires_at": int(time.time()) + 120}
    auto_live.set_state(armed="1", pending_candidate=json.dumps(candidate),
                        pending_candidate_id=candidate["candidate_id"])
    client = TestClient(main.app)
    response = client.post("/exness/live/auto/approve", json={"candidate_id": candidate["candidate_id"]},
                           headers={"X-Live-Trade-Confirm": "wrong"})
    assert response.status_code == 403


def test_real_account_cannot_disable_trade_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "x" * 40)
    candidate = {
        "candidate_id": "real-EURUSD-5m-123-BUY",
        "expires_at": int(time.time()) + 120,
    }
    auto_live.set_state(
        armed="1",
        account_mode="real",
        require_trade_approval="1",
        pending_candidate=json.dumps(candidate),
        pending_expires_at=candidate["expires_at"],
        pending_candidate_id=candidate["candidate_id"],
    )
    client = TestClient(main.app)
    response = client.post(
        "/exness/live/auto/approval-mode",
        json={"require_trade_approval": False},
        headers={"X-Live-Trade-Confirm": "x" * 40},
    )
    assert response.status_code == 423
    state = auto_live.get_state()
    assert state["require_trade_approval"] == "1"
    assert state["pending_candidate_id"] == candidate["candidate_id"]


def test_server_restart_disarms_new_entries(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    candidate = {
        "candidate_id": "real-EURUSD-5m-123-BUY",
        "expires_at": int(time.time()) + 120,
    }
    auto_live.set_state(
        armed="1",
        account_mode="real",
        pending_candidate=json.dumps(candidate),
        pending_expires_at=candidate["expires_at"],
        pending_candidate_id=candidate["candidate_id"],
    )
    with TestClient(main.app):
        pass
    state = auto_live.get_state()
    assert state["armed"] == "0"
    assert state["halted_reason"] == "server_restarted_disarmed"
    assert state["pending_candidate"] == ""
    assert state["pending_candidate_id"] == ""
