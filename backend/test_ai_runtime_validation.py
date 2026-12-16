from fastapi.testclient import TestClient
from main import app, AutoLiveStartRequest
from app_version import API_VERSION, ANDROID_VERSION_NAME, ANDROID_VERSION_CODE
from ai_runtime_validation import run_ai_runtime_validation


def test_runtime_validation_uses_no_network_and_reports_real_local_state():
    report = run_ai_runtime_validation()
    assert report["network_access"] is False
    assert report["package_installation"] is False
    assert report["checkpoint_downloads"] is False
    assert report["external_provider_calls"] is False
    assert report["fixture"] == "deterministic_synthetic_ohlc_only"
    assert report["counts"]["failed"] == 0
    assert all(item["status"] in {"passed", "blocked_missing_packages", "blocked_weights_not_cached"}
               for item in report["results"])


def test_runtime_validation_endpoint_is_available():
    response = TestClient(app).post("/research/ai-runtime-validation")
    assert response.status_code == 200
    data = response.json()
    assert data["execution"] == "research_only_no_broker_orders"
    assert data["network_access"] is False


def test_openapi_and_version_are_updated():
    schema = app.openapi()
    assert schema["info"]["version"] == API_VERSION
    assert API_VERSION == ANDROID_VERSION_NAME
    assert ANDROID_VERSION_CODE >= 1
    assert "/exness/api/status" in schema["paths"]
    assert "/exness/api/configure" in schema["paths"]
    assert "/exness/api/test-connection" in schema["paths"]
    assert "/exness/api/analyze" in schema["paths"]
    assert "/research/ai-runtime-validation" in schema["paths"]
    assert "/exness/live/auto/research/start" in schema["paths"]
    assert "/vision/reconstruct-candles" in schema["paths"]


def test_auto_live_start_defaults_to_demo_account():
    # confirm is required with no default; the account_mode default is what this asserts.
    assert AutoLiveStartRequest(confirm=True).account_mode == "demo"
    assert "account_mode" not in AutoLiveStartRequest(confirm=True).model_fields_set

def test_active_eight_engine_registry_has_explicit_weight_licenses():
    from model_registry import ACTIVE_EIGHT_ENGINES

    assert len(ACTIVE_EIGHT_ENGINES) == 8
    assert all(item.get("license") and item.get("license_source") for item in ACTIVE_EIGHT_ENGINES)
    tirex = next(item for item in ACTIVE_EIGHT_ENGINES if item["id"] == "tirex")
    assert "Community" in tirex["license"]
