import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from security import install_security


def make_client(monkeypatch):
    app = FastAPI()
    install_security(app)

    @app.get('/health')
    def health():
        return {'ok': True}

    @app.post('/protected')
    def protected():
        return {'ok': True}

    return TestClient(app)


def test_auth_rejects_missing_or_wrong_token(monkeypatch):
    monkeypatch.setenv('TSL_REQUIRE_AUTH', 'true')
    monkeypatch.setenv('TSL_API_TOKEN', 'x' * 40)
    client = make_client(monkeypatch)
    assert client.post('/protected').status_code == 401
    assert client.post('/protected', headers={'Authorization': 'Bearer ' + 'y' * 40}).status_code == 401
    assert client.post('/protected', headers={'Authorization': 'Bearer ' + 'x' * 40}).status_code == 200


def test_auth_misconfiguration_fails_closed_but_health_stays_public(monkeypatch):
    monkeypatch.setenv('TSL_REQUIRE_AUTH', 'true')
    monkeypatch.setenv('TSL_API_TOKEN', 'too-short')
    client = make_client(monkeypatch)
    assert client.get('/health').status_code == 200
    assert client.post('/protected').status_code == 503


def test_invalid_security_numeric_settings_fall_back_safely(monkeypatch):
    monkeypatch.setenv('TSL_ALLOW_INSECURE_LOCAL_DEV', 'true')
    monkeypatch.setenv('TSL_MAX_REQUEST_BYTES', 'not-a-number')
    monkeypatch.setenv('TSL_RATE_LIMIT_PER_MINUTE', 'not-a-number')
    client = make_client(monkeypatch)
    assert client.post('/protected', json={'small': 'body'}).status_code == 200


def test_request_body_limit_rejects_oversized_content_length(monkeypatch):
    monkeypatch.delenv('TSL_REQUIRE_AUTH', raising=False)
    monkeypatch.setenv('TSL_MAX_REQUEST_BYTES', '1024')
    client = make_client(monkeypatch)
    response = client.post('/protected', content=b'x' * 2048,
                           headers={'Content-Type': 'application/octet-stream'})
    assert response.status_code == 413


def test_exness_websocket_requires_bearer_token_when_auth_enabled(monkeypatch):
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    import main

    token = "s" * 48
    monkeypatch.setenv("TSL_REQUIRE_AUTH", "true")
    monkeypatch.delenv("TSL_ALLOW_INSECURE_LOCAL_DEV", raising=False)
    monkeypatch.setenv("TSL_API_TOKEN", token)
    client = TestClient(main.app)

    with client.websocket_connect("/exness/api/stream/ticks/EURUSD") as denied_ws:
        with pytest.raises(WebSocketDisconnect) as denied:
            denied_ws.receive_text()
    assert denied.value.code == 4401

    # A valid token passes the perimeter; the endpoint then fails closed because
    # no Exness credentials are configured in this isolated test environment.
    for name in ("EXN_API_KEY", "EXN_PRIVATE_KEY", "EXN_ACCOUNT_ID", "EXN_DISCOVERY_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    with client.websocket_connect("/exness/api/stream/ticks/EURUSD", headers={"Authorization": f"Bearer {token}"}) as allowed_ws:
        with pytest.raises(WebSocketDisconnect) as allowed:
            allowed_ws.receive_text()
    assert allowed.value.code != 4401


def test_auth_is_required_by_default_and_only_health_is_public(monkeypatch):
    monkeypatch.delenv("TSL_ALLOW_INSECURE_LOCAL_DEV", raising=False)
    monkeypatch.setenv("TSL_API_TOKEN", "d" * 40)
    client = make_client(monkeypatch)
    assert client.get("/health").status_code == 200
    assert client.post("/protected").status_code == 401
    assert client.post("/protected", headers={"Authorization": "Bearer " + "d" * 40}).status_code == 200


def test_docs_and_openapi_are_not_public_by_default(monkeypatch):
    monkeypatch.delenv("TSL_ALLOW_INSECURE_LOCAL_DEV", raising=False)
    monkeypatch.setenv("TSL_API_TOKEN", "d" * 40)
    app = FastAPI()
    install_security(app)
    client = TestClient(app)
    assert client.get("/docs").status_code == 401
    assert client.get("/openapi.json").status_code == 401


def test_forwarded_https_requires_shared_edge_secret(monkeypatch):
    import main
    from starlette.requests import Request

    def request(headers):
        scope = {"type": "http", "http_version": "1.1", "method": "POST",
                 "scheme": "http", "path": "/", "raw_path": b"/",
                 "query_string": b"", "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
                 "server": ("test", 80), "client": ("127.0.0.1", 1)}
        return Request(scope)

    monkeypatch.setenv("TSL_TRUST_PROXY_HEADERS", "true")
    monkeypatch.setenv("TSL_EDGE_ORIGIN_SECRET", "e" * 40)
    assert main._request_uses_https(request({"x-forwarded-proto": "https"})) is False
    assert main._request_uses_https(request({"x-forwarded-proto": "https", "x-tsl-edge-secret": "wrong"})) is False
    assert main._request_uses_https(request({"x-forwarded-proto": "https", "x-tsl-edge-secret": "e" * 40})) is True
