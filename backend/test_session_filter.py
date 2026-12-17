"""A dead market is skipped with a reason, not traded because a candle closed."""
from datetime import datetime, timezone

import session_filter


def _candles(ranges):
    return [{"high": 1.0 + r, "low": 1.0} for r in ranges]


def _at(weekday_offset_from_monday, hour):
    """A fixed UTC moment: 2026-12-14 is a Monday."""
    return datetime(2026, 12, 14 + weekday_offset_from_monday, hour, 30, tzinfo=timezone.utc)


def test_a_weekend_is_closed():
    assert session_filter.session_state(_at(5, 12))["reason"] == "market_closed_weekend"   # Saturday
    assert session_filter.session_state(_at(6, 9))["open"] is False                        # Sunday morning
    assert session_filter.session_state(_at(6, 22))["open"] is True                        # Sunday reopen


def test_the_friday_close_is_refused_before_the_weekend_gap():
    assert session_filter.session_state(_at(4, 20))["reason"] == "market_closed_weekend_gap_risk"
    assert session_filter.session_state(_at(4, 15))["open"] is True


def test_the_daily_rollover_is_refused_whatever_the_day():
    for day in (0, 1, 2, 3):
        state = session_filter.session_state(_at(day, 21))
        assert state["open"] is False
        assert state["reason"] == "market_rollover_widest_spread"
    assert session_filter.session_state(_at(0, 20))["open"] is True
    assert session_filter.session_state(_at(0, 22))["open"] is True


def test_the_session_is_named_when_it_is_open():
    assert session_filter.session_state(_at(0, 9))["session"] == "london"
    assert session_filter.session_state(_at(0, 13))["session"] == "london_new_york_overlap"
    assert session_filter.session_state(_at(0, 17))["session"] == "new_york"
    assert session_filter.session_state(_at(0, 3))["session"] == "asia_pacific"


def test_a_range_less_than_half_its_average_is_flat():
    wide = [0.0010] * 96
    state = session_filter.liquidity_state(_candles(wide[:-14] + [0.0002] * 14))
    assert state["liquid"] is False
    assert state["ratio"] < 0.5


def test_a_normal_range_passes():
    state = session_filter.liquidity_state(_candles([0.0010] * 96))
    assert state["liquid"] is True and state["ratio"] == 1.0


def test_too_few_candles_is_unknown_rather_than_a_refusal():
    state = session_filter.liquidity_state(_candles([0.0010] * 3))
    assert state["liquid"] is None
    assert session_filter.allow(_at(0, 9), _candles([0.0010] * 3))["allowed"] is True


def test_a_closed_session_refuses_even_a_lively_market():
    verdict = session_filter.allow(_at(5, 12), _candles([0.0010] * 96))
    assert verdict["allowed"] is False
    assert verdict["reason"] == "market_closed_weekend"


def test_an_open_session_with_a_dead_range_is_refused_with_its_reason():
    verdict = session_filter.allow(_at(0, 9), _candles([0.0010] * 82 + [0.0001] * 14))
    assert verdict["allowed"] is False
    assert verdict["reason"] == "market_range_below_half_its_average"
    assert verdict["liquidity_ratio"] < 0.5
