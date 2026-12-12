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
    assert data["walk_forward_window_count"] == 3
    for result in data["results"]:
        assert len(result["walk_forward_windows"]) == 3
        assert sum(window["bars"] for window in result["walk_forward_windows"]) == data["out_of_sample_bars"]
        assert all("longest_losing_streak" in window for window in result["walk_forward_windows"])


def test_walk_forward_api_rejects_implicit_cost_assumption(monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "w" * 40)
    payload = {"symbol": "EURUSD", "timeframe": "5m", "market": "forex", "candles": _candles()}
    response = TestClient(main.app).post("/research/walk-forward",
        headers={"X-Admin-Token": "w" * 40}, json=payload)
    assert response.status_code == 422
    assert "cost must be supplied explicitly" in response.text


def test_walk_forward_metrics_report_longest_losing_streak():
    from historical_validation import _metrics
    metrics = _metrics([-1.0, -2.0, 0.5, -3.0, -4.0, -5.0, 2.0], 2.5)
    assert metrics["longest_losing_streak"] == 3


def test_monte_carlo_endpoint_is_admin_only_demo_only_and_fixed_seed(monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "m" * 40)
    client = TestClient(main.app)
    payload = {
        "account_mode": "demo",
        "trade_returns": [10.0, -5.0, -5.0, 12.0],
        "simulations": 100,
    }
    assert client.post("/research/monte-carlo-risk", json=payload).status_code == 403
    response = client.post(
        "/research/monte-carlo-risk",
        headers={"X-Admin-Token": "m" * 40},
        json=payload,
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["account_mode"] == "demo"
    assert data["simulations"] == 100
    assert data["seed"] == 42
    assert data["execution"] == "research_only_no_orders_sent"
    assert data["live_eligible"] is False
    assert data["promotion_eligible"] is False
    assert data["data_provenance"] == "caller_supplied_demo_returns_not_broker_verified"
    assert data["costs_verified"] is False

    real_payload = {**payload, "account_mode": "real"}
    rejected = client.post(
        "/research/monte-carlo-risk",
        headers={"X-Admin-Token": "m" * 40},
        json=real_payload,
    )
    assert rejected.status_code == 422

    over_limit = {**payload, "simulations": 5001}
    rejected_limit = client.post(
        "/research/monte-carlo-risk",
        headers={"X-Admin-Token": "m" * 40},
        json=over_limit,
    )
    assert rejected_limit.status_code == 422
