from fastapi.testclient import TestClient
import main


def _candles(n=180):
    return [{"timestamp": 1700000000 + i * 300,
        "open": 1.1 + i * 0.00005,
        "high": 1.1006 + i * 0.00005,
        "low": 1.0996 + i * 0.00005,
        "close": 1.1 + i * 0.00005 + (0.0001 if i % 3 else -0.00005)}
        for i in range(n)]


def test_walk_forward_api_is_authenticated_and_never_live(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "w" * 40)
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "strategy.sqlite3"))
    client = TestClient(main.app)
    payload = {"symbol": "EURUSD", "timeframe": "5m", "market": "forex",
        "candles": _candles(), "split_ratio": 0.6, "round_trip_cost_bps": 2.5}
    assert client.post("/research/walk-forward", json=payload).status_code == 403
    response = client.post("/research/walk-forward",
        headers={"X-Admin-Token": "w" * 40}, json=payload)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["data_provenance"] == "caller_supplied_ohlc_not_broker_verified"
    assert data["promotion_eligible"] is False
    assert data["live_eligible"] is False
    assert data["execution"] == "research_only_no_orders_sent"
    assert len(data["results"]) == 6


def test_walk_forward_api_rejects_implicit_cost_assumption(monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "w" * 40)
    payload = {"symbol": "EURUSD", "timeframe": "5m", "market": "forex", "candles": _candles()}
    response = TestClient(main.app).post("/research/walk-forward",
        headers={"X-Admin-Token": "w" * 40}, json=payload)
    assert response.status_code == 422
    assert "cost must be supplied explicitly" in response.text
