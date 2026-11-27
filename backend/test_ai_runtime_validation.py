from fastapi.testclient import TestClient
from main import app, AutoLiveStartRequest, AutoLiveStartRequest, AutoLiveStartRequest
from ai_runtime_validation import run_ai_runtime_validation


def test_runtime_validation_uses_no_network_and_reports_real_local_state():
    report = run_ai_runtime_validation()
    assert report["network_access"] is False
    assert report["package_installation"] is False
    assert report["checkpoint_downloads"] is False
    assert report["external_provider_calls"] is False
    assert report["fixture"] == "deterministic_synthetic_ohlc_only"
    assert report["counts"]["failed"] == 0
    sklearn = next(x for x in report["results"] if x["id"] == "scikit_learn_ensemble")
    assert sklearn["status"] == "passed"
    assert set(sklearn["models_executed"]) == {
        "logistic_regression", "random_forest", "hist_gradient_boosting"
    }


def test_runtime_validation_endpoint_is_available():
    response = TestClient(app).post("/research/ai-runtime-validation")
    assert response.status_code == 200
    data = response.json()
    assert data["execution"] == "paper_only"
    assert data["network_access"] is False


def test_openapi_and_version_are_updated():
    schema = app.openapi()
    assert schema["info"]["version"] == "1.34.18"
    assert "/exness/api/status" in schema["paths"]
    assert "/exness/api/configure" in schema["paths"]
    assert "/exness/api/test-connection" in schema["paths"]
    assert "/exness/api/analyze" in schema["paths"]
    assert "/research/ai-runtime-validation" in schema["paths"]
    assert "/exness/live/auto/research/start" in schema["paths"]
    assert "/vision/reconstruct-candles" in schema["paths"]


def test_auto_live_start_defaults_to_demo_account():
    assert AutoLiveStartRequest().account_mode == "demo"
