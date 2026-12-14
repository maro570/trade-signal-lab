import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import control_bridge


TOKEN = "control-bridge-test-token-" + "x" * 40


def make_client(monkeypatch):
    app = FastAPI()
    app.include_router(control_bridge.router)
    monkeypatch.setenv("TSL_CONTROL_TOKEN", TOKEN)
    return TestClient(app)


def test_control_bridge_requires_dedicated_token(monkeypatch):
    app = FastAPI()
    app.include_router(control_bridge.router)
    monkeypatch.setenv("TSL_CONTROL_TOKEN", TOKEN)
    client = TestClient(app)

    assert client.get("/__tsl/control/health").status_code == 401
    assert client.get(
        "/__tsl/control/health",
        headers={"X-TSL-Control-Token": "wrong-token"},
    ).status_code == 401


def test_control_bridge_fails_closed_when_secret_missing(monkeypatch):
    app = FastAPI()
    app.include_router(control_bridge.router)
    monkeypatch.delenv("TSL_CONTROL_TOKEN", raising=False)
    client = TestClient(app)

    response = client.get(
        "/__tsl/control/health",
        headers={"X-TSL-Control-Token": TOKEN},
    )
    assert response.status_code == 503


def test_health_is_read_only_and_does_not_expose_configuration(monkeypatch):
    client = make_client(monkeypatch)
    response = client.get(
        "/__tsl/control/health",
        headers={"X-TSL-Control-Token": TOKEN},
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "trade-signal-lab-api",
        "execution": "analysis_only",
        "read_only": True,
    }


def test_supervisor_response_whitelists_provider_fields(monkeypatch):
    client = make_client(monkeypatch)

    monkeypatch.setattr(control_bridge.ai_supervisor, "status", lambda: {"events": 7})
    monkeypatch.setattr(
        control_bridge,
        "ai_provider_status",
        lambda: {
            "gemini": {
                "configured": True,
                "ready": True,
                "model": "test-model",
                "api_key": "must-not-leak",
                "secret": "must-not-leak",
            }
        },
    )

    async def fake_readiness():
        return {
            "enabled": True,
            "ready": False,
            "reason": "not_ready",
            "endpoint": "http://127.0.0.1:8088",
            "memory": {"available": 123},
            "model_path": "/private/model.gguf",
        }

    monkeypatch.setattr(control_bridge.local_ai_runtime, "readiness", fake_readiness)
    response = client.get(
        "/__tsl/control/supervisor",
        headers={"X-TSL-Control-Token": TOKEN},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["providers"]["gemini"] == {
        "configured": True,
        "ready": True,
        "model": "test-model",
    }
    assert data["local_ai"] == {
        "enabled": True,
        "ready": False,
        "reason": "not_ready",
    }
    assert "api_key" not in response.text
    assert "must-not-leak" not in response.text
    assert "model_path" not in response.text
    assert data["permissions"]["can_execute_orders"] is False
    assert data["permissions"]["can_enable_real_trading"] is False


def test_events_allow_only_system_or_demo_and_bound_limit(monkeypatch):
    client = make_client(monkeypatch)
    calls = []
    monkeypatch.setattr(
        control_bridge.ai_supervisor,
        "recent_events",
        lambda mode, limit: calls.append((mode, limit)) or [
            {
                "event_id": "safe-event",
                "account_mode": mode,
                "event_type": "analysis_completed",
                "occurred_at": "2026-12-13T00:00:00Z",
                "payload": {
                    "api_key": "must-not-leak",
                    "account_id": "sensitive-account-id",
                    "details": "private payload",
                },
            }
        ],
    )
    headers = {"X-TSL-Control-Token": TOKEN}

    assert client.get(
        "/__tsl/control/events?account_mode=real",
        headers=headers,
    ).status_code == 422
    assert client.get(
        "/__tsl/control/events?limit=51",
        headers=headers,
    ).status_code == 422

    response = client.get(
        "/__tsl/control/events?account_mode=demo&limit=10",
        headers=headers,
    )
    assert response.status_code == 200
    assert calls == [("demo", 10)]
    data = response.json()
    assert data["real_account_details_included"] is False
    assert data["items"] == [{
        "event_id": "safe-event",
        "account_mode": "demo",
        "event_type": "analysis_completed",
        "occurred_at": "2026-12-13T00:00:00Z",
    }]
    assert "must-not-leak" not in response.text
    assert "sensitive-account-id" not in response.text
    assert "private payload" not in response.text


def test_app_api_token_is_not_a_control_token_fallback(monkeypatch):
    app = FastAPI()
    app.include_router(control_bridge.router)
    monkeypatch.delenv("TSL_CONTROL_TOKEN", raising=False)
    monkeypatch.setenv("TSL_API_TOKEN", TOKEN)
    client = TestClient(app)
    response = client.get(
        "/__tsl/control/health",
        headers={"X-TSL-Control-Token": TOKEN},
    )
    assert response.status_code == 503


def test_short_control_secret_fails_closed(monkeypatch):
    app = FastAPI()
    app.include_router(control_bridge.router)
    monkeypatch.setenv("TSL_CONTROL_TOKEN", "too-short")
    client = TestClient(app)
    response = client.get(
        "/__tsl/control/health",
        headers={"X-TSL-Control-Token": "too-short"},
    )
    assert response.status_code == 503


def test_control_router_is_mounted_on_the_real_fastapi_app(monkeypatch):
    import main

    monkeypatch.setenv("TSL_CONTROL_TOKEN", TOKEN)
    response = TestClient(main.app).get(
        "/__tsl/control/health",
        headers={"X-TSL-Control-Token": TOKEN},
    )
    assert response.status_code == 200
    assert response.json()["read_only"] is True


def test_non_ascii_control_token_is_a_401_not_a_server_error(monkeypatch):
    from starlette.requests import Request
    from fastapi import HTTPException

    monkeypatch.setenv("TSL_CONTROL_TOKEN", TOKEN)
    request = Request({"type": "http", "method": "GET", "path": "/__tsl/control/health",
                       "headers": [], "query_string": b"", "server": ("test", 80),
                       "client": ("test", 1234), "scheme": "http"})
    with pytest.raises(HTTPException) as error:
        control_bridge._authorize("\u00e9", request, "test")
    assert error.value.status_code == 401


def test_rejected_control_token_attempt_is_audited_without_token_value(monkeypatch, caplog):
    import logging
    client = make_client(monkeypatch)
    with caplog.at_level(logging.WARNING, logger="tsl.control_bridge"):
        response = client.get("/__tsl/control/health",
                              headers={"X-TSL-Control-Token": "wrong-token"})
    assert response.status_code == 401
    assert "control_bridge_auth_rejected" in caplog.text
    assert "wrong-token" not in caplog.text


def test_backend_token_comparison_uses_fixed_length_padded_bytes(monkeypatch):
    from starlette.requests import Request
    monkeypatch.setenv("TSL_CONTROL_TOKEN", TOKEN)
    observed = {}
    original = control_bridge.hmac.compare_digest

    def spy(left, right):
        observed["lengths"] = (len(left), len(right))
        return original(left, right)

    monkeypatch.setattr(control_bridge.hmac, "compare_digest", spy)
    request = Request({"type": "http", "method": "GET", "path": "/__tsl/control/health",
                       "headers": [], "query_string": b"", "server": ("test", 80),
                       "client": ("test", 1234), "scheme": "http"})
    with pytest.raises(control_bridge.HTTPException) as error:
        control_bridge._authorize("x", request, "test")
    assert error.value.status_code == 401
    assert observed["lengths"] == (128, 128)


def test_app_api_token_cannot_be_reused_as_control_token(monkeypatch):
    client = make_client(monkeypatch)
    monkeypatch.setenv("TSL_CONTROL_TOKEN", TOKEN)
    monkeypatch.setenv("TSL_API_TOKEN", TOKEN)
    response = client.get(
        "/__tsl/control/health",
        headers={"X-TSL-Control-Token": TOKEN},
    )
    assert response.status_code == 503
