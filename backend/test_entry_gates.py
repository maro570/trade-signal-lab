"""The gates can only remove an entry, and an unmeasured gate abstains."""
import pytest

import entry_gates


def _candles(closes, start=1_700_000_000, step=3600, spread=0.001):
    rows = []
    for index, close in enumerate(closes):
        rows.append({"timestamp": start + index * step, "open": close,
                     "high": close * (1 + spread), "low": close * (1 - spread), "close": close})
    return rows


def _rising(count=120, start=1.0, step=0.001):
    return [start + index * step for index in range(count)]


def test_daily_closes_reduce_a_series_to_one_close_per_utc_day():
    midnight = 1_699_920_000  # 2023-11-14T00:00:00Z, so a 6h step stays inside a day
    candles = _candles([1.0, 1.1, 1.2, 1.3], start=midnight, step=6 * 3600)
    assert entry_gates.daily_closes(candles) == [1.3]
    candles = _candles([1.0, 1.1, 1.2, 1.3], start=midnight, step=24 * 3600)
    assert entry_gates.daily_closes(candles) == [1.0, 1.1, 1.2, 1.3]


def test_an_up_trend_allows_a_buy_and_blocks_a_sell():
    closes = _rising()
    up = entry_gates.trend_gate("BUY", closes)
    assert up["measured"] is True and up["trend"] == "up" and up["blocked"] is False
    down_side = entry_gates.trend_gate("SELL", closes)
    assert down_side["blocked"] is True and "daily_trend" in down_side["gate"]


def test_a_falling_series_is_a_down_trend():
    closes = list(reversed(_rising()))
    assert entry_gates.trend_state(closes)["trend"] == "down"


def test_short_history_abstains_instead_of_blocking():
    gate = entry_gates.trend_gate("BUY", _rising(20))
    assert gate["measured"] is False and gate["allowed"] is True and gate["blocked"] is False


def test_the_volatility_tail_blocks_both_ends_and_abstains_when_short():
    rising_vol = [0.01] * 100 + [0.05]
    top = entry_gates.volatility_tail_gate(rising_vol)
    assert top["blocked"] is True and top["reason"] == "volatility_top_tail"
    falling_vol = [0.05] * 100 + [0.01]
    bottom = entry_gates.volatility_tail_gate(falling_vol)
    assert bottom["blocked"] is True and bottom["reason"] == "volatility_bottom_tail"
    middle_series = [0.01 + (index % 5) * 0.001 for index in range(200)]
    middle_series[-1] = 0.012
    middle = entry_gates.volatility_tail_gate(middle_series)
    assert middle["blocked"] is False
    short = entry_gates.volatility_tail_gate([0.01] * 10)
    assert short["measured"] is False and short["allowed"] is True


def test_the_spread_gate_blocks_above_the_instruments_own_ninetieth_percentile():
    samples = [0.001 + index * 0.00001 for index in range(300)]
    wide = entry_gates.spread_gate(samples[-1] * 5, samples)
    assert wide["blocked"] is True and wide["measured"] is True
    normal = entry_gates.spread_gate(samples[10], samples)
    assert normal["blocked"] is False


def test_the_spread_gate_abstains_on_too_few_samples_or_an_unknown_spread():
    assert entry_gates.spread_gate(0.5, [0.01] * 10)["measured"] is False
    assert entry_gates.spread_gate(0.5, [0.01] * 10)["allowed"] is True
    unknown = entry_gates.spread_gate(None, [0.01] * 300)
    assert unknown["measured"] is False and unknown["reason"] == "spread_unobserved"


def test_the_rollover_window_blocks_inside_and_is_configurable():
    stamp = 1_700_000_000 - (1_700_000_000 % 86400) + 21 * 3600 + 60
    assert entry_gates.rollover_gate(stamp)["blocked"] is True
    outside = stamp - 5 * 3600
    assert entry_gates.rollover_gate(outside)["blocked"] is False
    assert entry_gates.rollover_gate(stamp, (20, 23))["blocked"] is True
    with pytest.raises(ValueError):
        entry_gates.rollover_window("nine-ten")
    with pytest.raises(ValueError):
        entry_gates.rollover_window("22-22")


def test_evaluate_gathers_the_blocked_reasons_and_never_touches_the_decision():
    candles = _candles(_rising(300), step=24 * 3600)
    result = entry_gates.evaluate("SELL", candles, spread_pct=0.02,
                                  recent_spreads=[0.001] * 300)
    assert result["affects"] == "entry_only"
    assert "direction" not in result
    assert "daily_trend" in result["blocked"]
    assert "spread" in result["blocked"]
    allowed = entry_gates.evaluate("BUY", candles, spread_pct=0.001,
                                   recent_spreads=[0.001] * 300)
    assert "daily_trend" not in allowed["blocked"]


def test_the_stop_floor_refuses_a_stop_inside_eight_round_trip_costs():
    # 0.05% of price of stop against a measured 0.0131% spread: less than four spreads away.
    wide = entry_gates.stop_distance_floor(0.05, 0.0131)
    assert wide["measured"] is True and wide["blocked"] is True
    assert wide["allowed"] is False
    assert wide["required_stop_pct"] == pytest.approx(8 * 0.0131, rel=1e-6)
    assert wide["reason"] == "stop_distance_below_8x_round_trip_cost"
    clear = entry_gates.stop_distance_floor(0.46, 0.0131)
    assert clear["blocked"] is False and clear["multiple_of_cost"] > 8


def test_the_stop_floor_abstains_when_either_side_is_unmeasured():
    for stop, cost in ((None, 0.0131), (0.05, None), (0.0, 0.0131), (0.05, 0.0)):
        gate = entry_gates.stop_distance_floor(stop, cost)
        assert gate["measured"] is False
        assert gate["allowed"] is True and gate["blocked"] is False
        assert gate["reason"] == "stop_distance_or_cost_unobserved"


def test_the_stop_floor_multiple_is_configurable_and_validated(monkeypatch):
    assert entry_gates.stop_distance_floor(0.06, 0.0131)["blocked"] is True
    monkeypatch.setenv("TSL_STOP_FLOOR_K", "4")
    assert entry_gates.stop_distance_floor(0.06, 0.0131)["blocked"] is False
    monkeypatch.setenv("TSL_STOP_FLOOR_K", "0")
    with pytest.raises(ValueError):
        entry_gates.stop_floor_k()
    monkeypatch.setenv("TSL_STOP_FLOOR_K", "eight")
    with pytest.raises(ValueError):
        entry_gates.stop_floor_k()


def test_stop_distance_is_measured_from_the_entry_price():
    assert entry_gates.stop_distance_pct(1.0850, 1.0800) == pytest.approx(0.460829, abs=1e-6)
    assert entry_gates.stop_distance_pct(1.0, 1.0) is None
    assert entry_gates.stop_distance_pct(None, 1.0) is None


def test_evaluate_carries_the_stop_floor_and_it_can_only_block():
    candles = _candles(_rising(300), step=24 * 3600)
    blocked = entry_gates.evaluate("BUY", candles, spread_pct=0.001,
                                   recent_spreads=[0.001] * 300, stop_pct=0.05,
                                   round_trip_cost_pct=0.0131)
    assert "stop_distance_floor" in blocked["blocked"]
    assert blocked["affects"] == "entry_only"
    allowed = entry_gates.evaluate("BUY", candles, spread_pct=0.001,
                                   recent_spreads=[0.001] * 300, stop_pct=0.46,
                                   round_trip_cost_pct=0.0131)
    assert "stop_distance_floor" not in allowed["blocked"]
    unmeasured = entry_gates.evaluate("BUY", candles, spread_pct=0.001,
                                      recent_spreads=[0.001] * 300)
    assert unmeasured["gates"]["stop_distance_floor"]["measured"] is False
