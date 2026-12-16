from fastapi.testclient import TestClient
import main


def _candles(count=512):
    return [
        {"timestamp": 1_700_000_000 + i * 60, "open": 1.1, "high": 1.101,
         "low": 1.099, "close": 1.1 + i * 0.000001}
        for i in range(count)
    ]


def test_eight_engine_research_endpoint_requires_admin_token(monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "a" * 40)
    response = TestClient(main.app).post("/research/eight-engine-ensemble", json={
        "symbol": "EURUSD", "timeframe": "1m", "mode": "forex", "candles": _candles()
    })
    assert response.status_code == 403


def test_eight_engine_research_endpoint_requires_512_candles(monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "a" * 40)
    response = TestClient(main.app).post("/research/eight-engine-ensemble",
        headers={"X-Admin-Token": "a" * 40}, json={
        "symbol": "EURUSD", "timeframe": "1m", "mode": "forex", "candles": _candles(511)
    })
    assert response.status_code == 422
    assert "512" in response.text


def test_eight_engine_research_endpoint_never_claims_execution(monkeypatch):
    captured = {}

    def fake_run(candles, timeframe, prediction_length, engine_config=None):
        captured.update(count=len(candles), timeframe=timeframe, horizon=prediction_length)
        return {"complete": True, "engines_succeeded": 7, "live_eligible": False,
                "research_direction": "WAIT", "execution": "research_only_no_orders_sent"}

    monkeypatch.setenv("APP_CONFIG_TOKEN", "b" * 40)
    monkeypatch.setattr("eight_engine_runtime.run_eight_engine_ensemble", fake_run)
    response = TestClient(main.app).post("/research/eight-engine-ensemble",
        headers={"X-Admin-Token": "b" * 40}, json={
        "symbol": "EURUSD", "timeframe": "5m", "mode": "forex", "candles": _candles()
    })
    assert response.status_code == 200, response.text
    assert captured == {"count": 512, "timeframe": "5m", "horizon": 3}
    assert response.json()["execution"] == "research_only_no_orders_sent"
    assert response.json()["ensemble"]["live_eligible"] is False
