import math
from fastapi.testclient import TestClient

from main import Candle, app
from signal_robustness import evaluate_signal_robustness


def candles(n=125):
    out = []
    price = 1.1
    for i in range(n):
        previous = price
        price = 1.1 + i * 0.000012 + math.sin(i / 3.7) * 0.00022
        out.append(Candle(timestamp=1_700_000_000 + i * 60,
                          open=previous, high=max(previous, price) + 0.00008,
                          low=min(previous, price) - 0.00008, close=price,
                          volume=100 + (i % 17)))
    return out


def test_multi_horizon_robustness_report_is_chronological_and_paper_only():
    report = evaluate_signal_robustness(candles(), "EUR/USD", "1m", "fixed_time", [1, 2, 4], 12, 5)
    assert report["execution"] == "paper_only"
    assert report["research_only"] is True
    assert report["origins_tested"] <= 12
    assert list(report["horizons_in_candles"]) == ["1", "2", "4"]
    assert all(a < b for a, b in zip(report["origin_indices"], report["origin_indices"][1:]))
    assert report["signal_abstention"]["signals_emitted"] + report["signal_abstention"]["waits"] == report["origins_tested"]
    assert "wilson" in report["interpretation"]["confidence_interval"].lower()


def test_robustness_endpoint_returns_regime_and_horizon_breakdowns():
    client = TestClient(app)
    response = client.post("/research/signal-robustness", json={
        "symbol": "EUR/USD", "timeframe": "1m", "mode": "fixed_time",
        "candles": [c.model_dump() for c in candles(120)],
        "horizons": [1, 3], "max_origins": 10, "minimum_samples": 5,
    })
    assert response.status_code == 200, response.text
    data = response.json()
    assert "1" in data["horizons_in_candles"]
    assert "by_market_regime" in data
    assert data["execution"] == "paper_only"


def test_robustness_rejects_duplicate_or_out_of_range_horizons():
    import pytest
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        evaluate_signal_robustness(candles(), "EUR/USD", "1m", "fixed_time", [1, 1], 10, 5)
    with pytest.raises(HTTPException):
        evaluate_signal_robustness(candles(), "EUR/USD", "1m", "fixed_time", [13], 10, 5)


def test_engine_info_advertises_current_version_and_endpoint():
    client = TestClient(app)
    info = client.get("/engine/info").json()
    assert info["version"] == "1.34.21"
    assert "POST /research/signal-robustness" in info["research_endpoints"]
