"""Admin delegation is opt-in, needs a server-side admin token, and never covers live approval."""
from __future__ import annotations

import pytest

import auth_tokens


ADMIN = "a" * 40


def test_matching_admin_token_still_authorizes(monkeypatch):
    monkeypatch.setenv("TSL_ADMIN_TOKEN", ADMIN)
    monkeypatch.delenv("TSL_APP_DELEGATED_ADMIN", raising=False)
    assert auth_tokens.admin_authorized(ADMIN) is True


def test_unknown_token_is_rejected_when_delegation_is_off(monkeypatch):
    monkeypatch.setenv("TSL_ADMIN_TOKEN", ADMIN)
    monkeypatch.delenv("TSL_APP_DELEGATED_ADMIN", raising=False)
    assert auth_tokens.admin_authorized("") is False
    assert auth_tokens.admin_authorized("b" * 40) is False


def test_delegation_lets_the_server_use_its_own_admin_token(monkeypatch):
    monkeypatch.setenv("TSL_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("TSL_APP_DELEGATED_ADMIN", "true")
    assert auth_tokens.admin_authorized("") is True


def test_delegation_without_a_server_admin_token_authorizes_nothing(monkeypatch):
    monkeypatch.delenv("TSL_ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("APP_CONFIG_TOKEN", raising=False)
    monkeypatch.setenv("TSL_APP_DELEGATED_ADMIN", "true")
    assert auth_tokens.admin_authorized("") is False


def test_live_confirmation_is_never_delegated(monkeypatch):
    """The live-confirmation token keeps its own guard; no flag delegates it."""
    monkeypatch.setenv("TSL_LIVE_CONFIRMATION_TOKEN", "c" * 40)
    monkeypatch.setenv("TSL_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("TSL_APP_DELEGATED_ADMIN", "true")
    assert auth_tokens.live_confirmation_matches("") is False
    assert auth_tokens.live_confirmation_matches("c" * 40) is True


def _client():
    from fastapi.testclient import TestClient
    from main import app
    return TestClient(app)


def test_admin_route_rejects_a_missing_token_when_delegation_is_off(monkeypatch):
    monkeypatch.setenv("TSL_ADMIN_TOKEN", ADMIN)
    monkeypatch.delenv("TSL_APP_DELEGATED_ADMIN", raising=False)
    response = _client().get("/research/engine-config")
    assert response.status_code in {401, 403}


def test_admin_route_accepts_app_key_when_delegation_is_on(monkeypatch):
    monkeypatch.setenv("TSL_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("TSL_APP_DELEGATED_ADMIN", "true")
    response = _client().get("/research/engine-config")
    assert response.status_code == 200


EXCLUDED_ROUTES = (
    ("post", "/exness/api/configure", {}),
    ("post", "/exness/accounts/demo/configure", {}),
    ("post", "/ai/configure", {}),
    ("post", "/ai/supervisor/workflows/run-1/approval", {}),
    ("post", "/ai/supervisor/optimization/decision", {"proposal_id": "p" * 32, "confirm": True}),
    ("put", "/research/engine-config", {}),
    ("post", "/research/engine-config/rollback", {}),
    ("put", "/research/strategy-config", {}),
    ("post", "/research/strategy-config/rollback", {}),
)


@pytest.mark.parametrize("method,path,body", EXCLUDED_ROUTES)
def test_delegated_caller_is_refused_on_credential_key_weight_and_approval_routes(monkeypatch, method, path, body):
    """The app key ships in every APK; it must never become admin over these."""
    monkeypatch.setenv("TSL_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("TSL_APP_DELEGATED_ADMIN", "true")
    response = getattr(_client(), method)(path, json=body)
    assert response.status_code in {401, 403}, f"{method.upper()} {path} accepted a delegated caller: {response.status_code}"


def test_the_server_admin_token_still_reaches_excluded_routes(monkeypatch):
    monkeypatch.setenv("TSL_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("TSL_APP_DELEGATED_ADMIN", "true")
    response = _client().post("/exness/api/configure", json={}, headers={"X-Admin-Token": ADMIN})
    assert response.status_code not in {401, 403}


def test_capabilities_name_the_excluded_routes(monkeypatch):
    monkeypatch.setenv("TSL_APP_DELEGATED_ADMIN", "true")
    capabilities = _client().get("/app/config").json()["capabilities"]
    assert capabilities["server_admin_delegation"] is True
    excludes = capabilities["server_admin_delegation_excludes"]
    assert "POST /exness/api/configure" in excludes
    assert "POST /ai/configure" in excludes
    assert "PUT /research/engine-config" in excludes
    assert "PUT /research/strategy-config" in excludes
    assert "POST /research/engine-config/rollback" in excludes
    assert "POST /research/strategy-config/rollback" in excludes
