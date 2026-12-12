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
    assert result["validation"] == "three_window_chronological_walk_forward_holdout"
    assert result["walk_forward_window_count"] == 3
    assert result["warmup_bars"] == 108
    assert result["out_of_sample_bars"] == 72
    assert result["execution"] == "research_only_no_orders_sent"
    assert result["live_eligible"] is False
    assert result["promotion_eligible"] is False
    assert len(result["results"]) == 6
    assert all(item["costs_included"] for item in result["results"])
    for item in result["results"]:
        assert len(item["walk_forward_windows"]) == 3
        assert sum(window["bars"] for window in item["walk_forward_windows"]) == 72
        assert all("longest_losing_streak" in window for window in item["walk_forward_windows"])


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


def test_walk_forward_requires_explicit_cost_instead_of_assuming_a_spread():
    with pytest.raises(ValueError, match="round_trip_cost_required"):
        walk_forward_evaluate(candles(), "EURUSD", "5m")


def test_walk_forward_reports_interval_gaps_without_calling_them_verified_missing_ticks():
    rows = candles()
    rows[90]["timestamp"] += 300
    for index in range(91, len(rows)):
        rows[index]["timestamp"] += 300
    result = walk_forward_evaluate(rows, "EURUSD", "5m", round_trip_cost_bps=2.5)
    assert result["data_quality"]["gap_count"] == 1
    assert result["data_quality"]["estimated_missing_intervals"] == 1
    assert result["data_quality"]["promotion_blocked"] is True


def test_walk_forward_rejects_candle_cadence_shorter_than_requested_timeframe():
    rows = candles()
    for index, row in enumerate(rows):
        row["timestamp"] = 1700000000 + index * 60
    with pytest.raises(ValueError, match="timeframe_interval_mismatch"):
        walk_forward_evaluate(rows, "EURUSD", "5m", round_trip_cost_bps=2.5)


def test_walk_forward_rejects_non_integer_timestamps_and_invalid_volume():
    fractional = candles()
    fractional[0]["timestamp"] += 0.5
    with pytest.raises(ValueError, match="integer_seconds"):
        walk_forward_evaluate(fractional, "EURUSD", "5m", round_trip_cost_bps=2.5)
    invalid_volume = candles()
    invalid_volume[10]["volume"] = float("nan")
    with pytest.raises(ValueError, match="volume_invalid"):
        walk_forward_evaluate(invalid_volume, "EURUSD", "5m", round_trip_cost_bps=2.5)
