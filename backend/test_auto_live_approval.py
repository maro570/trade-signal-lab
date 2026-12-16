import json
import time

import auto_live
import main
from fastapi.testclient import TestClient


def test_pending_candidate_is_visible_and_rejectable(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    candidate = {
        "candidate_id": "demo-EURUSD-5m-123-BUY",
        "account_mode": "demo",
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
    rejected = client.post("/exness/live/auto/reject", json={"candidate_id": candidate["candidate_id"], "account_mode": "demo", "confirm": True})
    assert rejected.status_code == 200
    assert rejected.json()["decision"] == "REJECTED"
    assert client.get("/exness/live/auto/pending").json()["pending"] is False


def test_auto_live_approval_requires_an_explicit_confirm(tmp_path, monkeypatch):
    """The confirm field is required, so a decision cannot be made by omission."""
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "x" * 40)
    candidate = {"candidate_id": "demo-EURUSD-5m-123-BUY", "account_mode": "demo", "expires_at": int(time.time()) + 120}
    auto_live.set_state(armed="1", pending_candidate=json.dumps(candidate),
                        pending_candidate_id=candidate["candidate_id"])
    client = TestClient(main.app)
    response = client.post("/exness/live/auto/approve", json={"candidate_id": candidate["candidate_id"], "account_mode": "demo"},
                           headers={"X-Live-Trade-Confirm": "wrong"})
    assert response.status_code == 422
    assert auto_live.get_state("demo")["pending_candidate_id"] == candidate["candidate_id"]


def test_unattended_execution_cannot_be_enabled_without_backend_gate(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "x" * 40)
    monkeypatch.setenv("LIVE_AUTO_UNATTENDED_ORDERS_ENABLED", "false")
    auto_live.set_state(armed="1", account_mode="demo", lifecycle_status="healthy",
                        lifecycle_last_check_at=main.datetime.now(main.timezone.utc).isoformat())
    response = TestClient(main.app).post(
        "/exness/live/auto/approval-mode",
        json={"require_trade_approval": False, "account_mode": "demo", "confirm": True},
        headers={"X-Live-Trade-Confirm": "x" * 40},
    )
    assert response.status_code == 423
    assert auto_live.get_state()["require_trade_approval"] == "1"


def test_trade_decision_rejects_requested_profile_mismatch(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "profile-mismatch.db"))
    candidate = {"candidate_id": "demo-EURUSD-5m-123-BUY", "account_mode": "demo", "expires_at": int(time.time()) + 120}
    auto_live.set_state(armed="1", account_mode="demo", pending_candidate=json.dumps(candidate),
                        pending_candidate_id=candidate["candidate_id"], pending_expires_at=str(candidate["expires_at"]))
    client = TestClient(main.app)
    rejected = client.post("/exness/live/auto/reject", json={"candidate_id": candidate["candidate_id"], "account_mode": "real", "confirm": True})
    assert rejected.status_code == 409
    assert auto_live.get_state("demo")["pending_candidate_id"] == candidate["candidate_id"]
    assert auto_live.get_state("demo")["last_decision"] != "USER_REJECTED"

def test_approval_rejects_requested_profile_mismatch_before_any_execution(tmp_path, monkeypatch):
    token = "test-confirmation-token-with-sufficient-length"
    monkeypatch.setenv("APP_CONFIG_TOKEN", token)
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "approval-profile-mismatch.db"))
    candidate = {"candidate_id": "demo-EURUSD-5m-123-BUY", "account_mode": "demo", "expires_at": int(time.time()) + 120}
    auto_live.set_state(armed="1", account_mode="demo", pending_candidate=json.dumps(candidate),
                        pending_candidate_id=candidate["candidate_id"], pending_expires_at=str(candidate["expires_at"]))
    response = TestClient(main.app).post("/exness/live/auto/approve",
        json={"candidate_id": candidate["candidate_id"], "account_mode": "real", "confirm": True},
        headers={"X-Live-Trade-Confirm": token})
    assert response.status_code == 409
    assert "Requested account does not match" in response.json()["detail"]
    assert auto_live.get_state("demo")["pending_candidate_id"] == candidate["candidate_id"]


def test_trade_decision_requires_account_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "missing-profile.db"))
    response = TestClient(main.app).post("/exness/live/auto/reject", json={"candidate_id": "candidate-123456"})
    assert response.status_code == 422
