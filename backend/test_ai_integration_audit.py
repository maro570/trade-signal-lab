from fastapi.testclient import TestClient
from main import app


def test_ai_integration_audit_is_honest_and_secret_free():
    report = TestClient(app).get("/research/ai-integration-audit")
    assert report.status_code == 200
    data = report.json()
    assert data["execution"] == "research_only_no_broker_orders"
    assert data["secrets_exposed"] is False
    assert data["counts"]["foundation_models_with_verified_weights"] == 0
    assert data["counts"]["foundation_models_inference_tested_by_this_audit"] == 0
    assert any(x["id"] == "chronos2" for x in data["components"])
    assert any(x["id"] == "granite_ttm" for x in data["components"])
    for provider in data["providers"]:
        assert "api_key" not in provider and "secret" not in provider


def test_ai_audit_endpoint_is_in_openapi():
    paths = app.openapi()["paths"]
    assert "/research/ai-integration-audit" in paths
    assert "get" in paths["/research/ai-integration-audit"]
