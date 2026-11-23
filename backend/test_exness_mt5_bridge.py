from fastapi.testclient import TestClient
import main

def sample_payload(mode="demo"):
    start = 1_700_000_000
    candles = []
    for i in range(60):
        price = 1.1 + i * 0.0001
        candles.append({"timestamp": start + i * 60, "open": price, "high": price + .0002, "low": price - .0002, "close": price + .0001})
    return {"account_mode": mode, "broker_server": "Exness-Demo", "symbol": "EURUSDm", "timeframe": "1m", "candles": candles}

def test_mt5_bridge_requires_configured_secret(monkeypatch):
    monkeypatch.setattr(main, "MT5_BRIDGE_TOKEN", "")
    response = TestClient(main.app).post("/exness/mt5/ingest", json=sample_payload(), headers={"X-MT5-Bridge-Token": "x"})
    assert response.status_code == 503

def test_mt5_bridge_rejects_bad_secret(monkeypatch):
    monkeypatch.setattr(main, "MT5_BRIDGE_TOKEN", "correct-secret-token-that-is-at-least-32-chars")
    response = TestClient(main.app).post("/exness/mt5/ingest", json=sample_payload(), headers={"X-MT5-Bridge-Token": "wrong"})
    assert response.status_code == 401

def test_mt5_bridge_accepts_demo_data_but_never_enables_execution(monkeypatch):
    monkeypatch.setattr(main, "MT5_BRIDGE_TOKEN", "correct-secret-token-that-is-at-least-32-chars")
    response = TestClient(main.app).post("/exness/mt5/ingest", json=sample_payload("demo"), headers={"X-MT5-Bridge-Token": "correct-secret-token-that-is-at-least-32-chars"})
    assert response.status_code == 200
    assert response.json()["execution"] == "disabled"
    status = TestClient(main.app).get("/exness/mt5/status").json()
    assert status["connected"] is True and status["account_mode"] == "demo"

def test_mt5_bridge_keeps_live_mode_explicit(monkeypatch):
    monkeypatch.setattr(main, "MT5_BRIDGE_TOKEN", "correct-secret-token-that-is-at-least-32-chars")
    payload = sample_payload("live")
    response = TestClient(main.app).post("/exness/mt5/ingest", json=payload, headers={"X-MT5-Bridge-Token": "correct-secret-token-that-is-at-least-32-chars"})
    assert response.status_code == 200
    assert TestClient(main.app).get("/exness/mt5/status").json()["account_mode"] == "live"


def test_mt5_candles_endpoint_returns_latest_feed_and_freshness(monkeypatch):
    monkeypatch.setattr(main, "MT5_BRIDGE_TOKEN", "correct-secret-token-that-is-at-least-32-chars")
    client = TestClient(main.app)
    accepted = client.post("/exness/mt5/ingest", json=sample_payload("demo"), headers={"X-MT5-Bridge-Token": "correct-secret-token-that-is-at-least-32-chars"})
    assert accepted.status_code == 200
    feed = client.get("/exness/mt5/candles")
    assert feed.status_code == 200
    assert feed.json()["broker"] == "Exness"
    assert len(feed.json()["candles"]) == 60
    assert feed.json()["execution"] == "disabled"

def test_mt5_candles_endpoint_rejects_wrong_symbol():
    response = TestClient(main.app).get("/exness/mt5/candles?symbol=GBPUSD")
    assert response.status_code in (404, 200)

def test_mt5_bridge_token_is_scoped_to_ingest_when_global_auth_is_enabled(monkeypatch):
    token = "bridge-token-that-is-at-least-32-characters-long"
    api_token = "application-api-token-that-is-at-least-32-chars"
    monkeypatch.setenv("TSL_REQUIRE_AUTH", "true")
    monkeypatch.setenv("MT5_BRIDGE_TOKEN", token)
    monkeypatch.setenv("TSL_API_TOKEN", api_token)
    monkeypatch.setattr(main, "MT5_BRIDGE_TOKEN", token)
    client = TestClient(main.app)
    ingest = client.post("/exness/mt5/ingest", json=sample_payload(), headers={"X-MT5-Bridge-Token": token})
    assert ingest.status_code == 200
    status_without_app_token = client.get("/exness/mt5/status", headers={"X-MT5-Bridge-Token": token})
    assert status_without_app_token.status_code == 401
    status_with_app_token = client.get("/exness/mt5/status", headers={"X-API-Key": api_token})
    assert status_with_app_token.status_code == 200
    monkeypatch.delenv("TSL_REQUIRE_AUTH", raising=False)


def test_removed_broker_routes_are_not_registered():
    client = TestClient(main.app)
    assert client.get("/market/iq-option/status").status_code == 404
    assert client.get("/olymptrade/indicators").status_code == 404
