import pytest
from fastapi.testclient import TestClient

import main


def _headers():
    return {"X-Admin-Token": "w" * 40}


def _start_demo(client):
    response = client.post(
        "/ai/supervisor/workflows",
        headers=_headers(),
        json={"account_mode": "demo", "instrument": "EURUSD", "timeframe": "5m"},
    )
    assert response.status_code == 200
    return response.json()["run"]["run_id"]


def test_workflow_api_requires_admin_token(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "w" * 40)
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "workflow.sqlite3"))
    response = TestClient(main.app).get("/ai/supervisor/workflows")
    assert response.status_code == 403


def test_workflow_api_exposes_progress_and_explicit_approval(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "w" * 40)
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "workflow.sqlite3"))
    client = TestClient(main.app)
    run_id = _start_demo(client)

    for _ in range(6):
        response = client.post(
            f"/ai/supervisor/workflows/{run_id}/step",
            headers=_headers(), json={"outcome": "completed"},
        )
        assert response.status_code == 200

    snapshot = client.get(f"/ai/supervisor/workflows/{run_id}", headers=_headers())
    assert snapshot.status_code == 200
    assert snapshot.json()["run"]["status"] == "awaiting_approval"
    assert snapshot.json()["events"][-1]["stage"] == "awaiting_approval"

    response = client.post(
        f"/ai/supervisor/workflows/{run_id}/approval",
        headers=_headers(), json={"decision": "approved"},
    )
    assert response.status_code == 200
    assert response.json()["run"]["status"] == "completed"
    assert response.json()["broker_execution"] is False


def test_workflow_api_cannot_approve_real_account(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "w" * 40)
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "workflow.sqlite3"))
    client = TestClient(main.app)
    response = client.post(
        "/ai/supervisor/workflows",
        headers=_headers(),
        json={"account_mode": "real", "instrument": "EURUSD", "timeframe": "15m"},
    )
    run_id = response.json()["run"]["run_id"]
    for _ in range(6):
        step = client.post(
            f"/ai/supervisor/workflows/{run_id}/step",
            headers=_headers(), json={"outcome": "completed"},
        )
        assert step.status_code == 200
    approval = client.post(
        f"/ai/supervisor/workflows/{run_id}/approval",
        headers=_headers(), json={"decision": "approved"},
    )
    assert approval.status_code == 409
    assert "real_account_execution_disabled" in approval.text
    state = client.get(f"/ai/supervisor/workflows/{run_id}", headers=_headers()).json()
    assert state["run"]["status"] == "awaiting_approval"
    assert state["real_trading_enabled"] is False


def test_workflow_api_rejects_daily_timeframe(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "w" * 40)
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "workflow.sqlite3"))
    response = TestClient(main.app).post(
        "/ai/supervisor/workflows",
        headers=_headers(),
        json={"account_mode": "demo", "instrument": "EURUSD", "timeframe": "1d"},
    )
    assert response.status_code == 422


def test_central_controller_endpoint_is_admin_protected_and_read_only(monkeypatch, tmp_path):
    import central_ai_controller

    monkeypatch.setenv("APP_CONFIG_TOKEN", "w" * 40)
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "workflow.sqlite3"))
    monkeypatch.setattr(central_ai_controller, "status", lambda account_mode="demo": {
        "controller": "central_ai_supervisor", "engine_count": 7, "strategy_count": 6,
        "broker_execution": False, "real_trading_enabled": False,
    })
    client = TestClient(main.app)
    assert client.get("/ai/supervisor/central-controller").status_code == 403
    response = client.get("/ai/supervisor/central-controller", headers=_headers())
    assert response.status_code == 200
    assert response.json()["engine_count"] == 7
    assert response.json()["strategy_count"] == 6
    assert response.json()["broker_execution"] is False
    assert response.json()["real_trading_enabled"] is False
