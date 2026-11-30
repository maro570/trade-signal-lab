from fastapi.testclient import TestClient
import main
import strategy_config_store


def _payload(config):
    return {"global": config["global"], "strategies": config["strategies"]}


def test_strategy_control_api_requires_admin_and_supports_versioned_rollback(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "strategy.sqlite3"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "s" * 40)
    client = TestClient(main.app)
    assert client.get("/research/strategy-config").status_code == 403
    headers = {"X-Admin-Token": "s" * 40}
    initial = client.get("/research/strategy-config", headers=headers)
    assert initial.status_code == 200
    config = initial.json()
    body = _payload(config)
    body["strategies"]["donchian_atr_breakout"]["enabled"] = False
    saved = client.put("/research/strategy-config", headers=headers,
        json={**body, "expected_revision": 0, "reason": "disable breakout"})
    assert saved.status_code == 200
    assert saved.json()["revision"] == 1
    assert saved.json()["execution"] == "research_only"
    conflict = client.put("/research/strategy-config", headers=headers,
        json={**body, "expected_revision": 0})
    assert conflict.status_code == 409
    rolled = client.post("/research/strategy-config/rollback", headers=headers,
        json={"revision": 0, "expected_revision": 1})
    assert rolled.status_code == 200
    assert rolled.json()["revision"] == 2
    assert rolled.json()["strategies"]["donchian_atr_breakout"]["enabled"] is True
    history = client.get("/research/strategy-config/history", headers=headers)
    assert [x["revision"] for x in history.json()["items"]] == [2, 1, 0]


def test_saved_strategy_disable_is_applied_to_research_endpoint_only(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "strategy.sqlite3"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "t" * 40)
    client = TestClient(main.app)
    headers = {"X-Admin-Token": "t" * 40}
    config = client.get("/research/strategy-config", headers=headers).json()
    body = _payload(config)
    for item in body["strategies"].values():
        item["enabled"] = False
    saved = client.put("/research/strategy-config", headers=headers,
        json={**body, "expected_revision": 0})
    assert saved.status_code == 200
    candles = [{"timestamp": 1700000000 + i * 300, "open": 1.1 + i * .0001,
        "high": 1.1005 + i * .0001, "low": 1.0995 + i * .0001,
        "close": 1.1 + i * .0001} for i in range(80)]
    result = client.post("/research/strategy-ensemble", json={
        "symbol": "EURUSDm", "timeframe": "5m", "mode": "forex", "candles": candles
    })
    assert result.status_code == 200
    data = result.json()
    assert data["strategy_config_revision"] == 1
    assert data["market"] == "forex"
    assert data["research"]["direction"] == "WAIT"
    assert all(item["enabled"] is False for item in data["research"]["strategy_signals"])
    assert data["research"]["live_eligible"] is False
