from fastapi.testclient import TestClient
from main import app


def test_ai_supervisor_status_is_read_only_and_secret_free(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_JOURNAL_PATH", str(tmp_path / "ai.sqlite3"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    response = TestClient(app).get("/ai/supervisor/status")
    assert response.status_code == 200
    data = response.json()
    assert data["supervisor"] == "available"
    assert data["execution"] == "monitoring_only_no_broker_orders"
    assert data["exness_profiles"]["demo"]["configured"] is False
    assert data["learning_journal"]["ready"] is True
    assert "api_key" not in str(data).lower()


def test_supervisor_observe_requires_admin_token(monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "x" * 40)
    response = TestClient(app).post("/ai/supervisor/observe")
    assert response.status_code == 403


def test_learning_api_stores_unverified_only(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_JOURNAL_PATH", str(tmp_path / "ai.sqlite3"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "x" * 40)
    client = TestClient(app)
    payload = {
        "account_mode": "demo", "strategy_key": "ema-rsi-v1",
        "symbol": "EURUSD", "timeframe": "5m", "direction": "buy",
        "net_pnl": 1.25, "fees": 0.05, "context": {"regime": "trending"}
    }
    saved = client.post("/ai/learning/observations", json=payload,
                        headers={"X-Admin-Token": "x" * 40})
    assert saved.status_code == 200
    assert saved.json()["observation"]["broker_verified"] is False
    summary = client.get("/ai/learning/summary?account_mode=demo").json()
    assert summary["observations_total"] == 1
    assert summary["broker_verified_observations"] == 0
    assert summary["strategies"] == []
