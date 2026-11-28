from types import SimpleNamespace
import pytest
from signal_intelligence import evaluate_signal_intelligence


def base(direction="BUY", quality="accepted", score=70):
    return SimpleNamespace(direction=direction, quality=quality, score=score)


def test_trending_accepted_candidate_is_preserved_as_research_signal():
    result = evaluate_signal_intelligence(base(), {"regime": "trend", "atr_relative": 0.01})
    assert result["direction"] == "BUY"
    assert result["decision"] == "RESEARCH_SIGNAL"
    assert result["can_upgrade_base_signal"] is False


@pytest.mark.parametrize("regime", ["high_volatility", "unstable", "unknown"])
def test_unsafe_or_unknown_regime_downgrades_to_wait(regime):
    result = evaluate_signal_intelligence(base(), {"regime": regime})
    assert result["direction"] == "WAIT"
    assert result["decision"] == "WAIT"


def test_range_requires_stronger_confluence():
    assert evaluate_signal_intelligence(base(score=59), {"regime": "range"})["direction"] == "WAIT"
    assert evaluate_signal_intelligence(base(score=60), {"regime": "range"})["direction"] == "BUY"


def test_rejected_or_wait_base_signal_is_never_upgraded():
    assert evaluate_signal_intelligence(base(quality="caution"), {"regime": "trend"})["direction"] == "WAIT"
    assert evaluate_signal_intelligence(base(direction="WAIT"), {"regime": "trend"})["direction"] == "WAIT"


def test_invalid_minimum_samples_rejected():
    with pytest.raises(ValueError):
        evaluate_signal_intelligence(base(), {"regime": "trend"}, min_samples=0)


def test_signal_intelligence_api_smoke():
    from fastapi.testclient import TestClient
    from main import app
    candles = []
    for i in range(80):
        close = 100 + i * 0.03 + (0.15 if i % 2 else -0.15)
        candles.append({"timestamp": 1700000000 + i * 60, "open": close - 0.02,
                        "high": close + 0.12, "low": close - 0.12,
                        "close": close, "volume": 100 + i})
    response = TestClient(app).post("/analysis/signal-intelligence", json={
        "symbol": "TEST", "timeframe": "1m", "mode": "forex", "candles": candles})
    assert response.status_code == 200
    body = response.json()
    assert body["execution"] == "analysis_only"
    assert body["signal_intelligence"]["can_upgrade_base_signal"] is False
    assert body["signal_intelligence"]["decision"] in {"WAIT", "RESEARCH_SIGNAL"}
