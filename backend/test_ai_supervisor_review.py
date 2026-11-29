from fastapi.testclient import TestClient
from main import app


def test_ai_supervisor_review_requires_admin_and_never_authorizes_orders(monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "y" * 40)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    client = TestClient(app)
    denied = client.post("/ai/supervisor/review", json={"provider": "openai"})
    assert denied.status_code == 403
    allowed = client.post("/ai/supervisor/review", json={"provider": "openai"},
                          headers={"X-Admin-Token": "y" * 40})
    assert allowed.status_code == 200
    data = allowed.json()
    assert data["provider_result"]["status"] == "skipped_no_api_key"
    assert data["secrets_sent"] is False
    assert data["execution"] == "diagnostic_only_no_broker_orders"
