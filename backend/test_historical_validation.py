import pytest
from historical_validation import walk_forward_evaluate


def candles(n=180):
    return [{"timestamp": 1700000000 + i * 300,
        "open": 1.1 + i * 0.00005,
        "high": 1.1006 + i * 0.00005,
        "low": 1.0996 + i * 0.00005,
        "close": 1.1 + i * 0.00005 + (0.0001 if i % 3 else -0.00005)}
        for i in range(n)]


def test_walk_forward_is_chronological_cost_inclusive_and_research_only():
    result = walk_forward_evaluate(candles(), "EURUSD", "5m", round_trip_cost_bps=2.5)
    assert result["validation"] == "chronological_walk_forward_holdout"
    assert result["warmup_bars"] == 108
    assert result["out_of_sample_bars"] == 72
    assert result["execution"] == "research_only_no_orders_sent"
    assert result["live_eligible"] is False
    assert result["promotion_eligible"] is False
    assert len(result["results"]) == 6
    assert all(item["costs_included"] for item in result["results"])


def test_walk_forward_rejects_insufficient_and_non_chronological_data():
    with pytest.raises(ValueError, match="120_to_2000"):
        walk_forward_evaluate(candles(100), "EURUSD", "1m")
    broken = candles()
    broken[-1]["timestamp"] = broken[-2]["timestamp"]
    with pytest.raises(ValueError, match="strictly_increasing"):
        walk_forward_evaluate(broken, "EURUSD", "1m")


def test_walk_forward_rejects_unrealistic_cost_and_timeframe():
    with pytest.raises(ValueError, match="round_trip_cost"):
        walk_forward_evaluate(candles(), "EURUSD", "5m", round_trip_cost_bps=900)
    with pytest.raises(ValueError, match="timeframe"):
        walk_forward_evaluate(candles(), "EURUSD", "D1")
