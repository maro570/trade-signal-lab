"""The weekly grid and the signal arithmetic, on series small enough to check by hand."""
import datetime
import math

from research import slow_trend_daily as study


def _stamp(year, month, day):
    return int(datetime.datetime(year, month, day, tzinfo=datetime.timezone.utc).timestamp())


def test_the_grid_lands_on_weekdays_only():
    # A Friday, its Saturday and its Sunday, then the next Monday.
    dates = [_stamp(2026, 12, 18), _stamp(2026, 12, 19), _stamp(2026, 12, 20),
             _stamp(2026, 12, 21)]
    assert study.weekly_grid(dates) == [_stamp(2026, 12, 18), _stamp(2026, 12, 21)]


def test_a_weekend_rebalance_reads_the_last_friday_bar():
    friday, sunday = _stamp(2026, 12, 18), _stamp(2026, 12, 20)
    stamps = [friday - 86400, friday]
    assert study.last_index_at_or_before(stamps, sunday) == 1
    # A series that stopped more than a week ago is not a price for this rebalance.
    assert study.last_index_at_or_before([friday - 30 * 86400], sunday) is None


def test_momentum_direction_is_the_sign_of_the_average_lookback():
    rising = [1.0 * (1.001 ** index) for index in range(300)]
    falling = list(reversed(rising))
    assert study.tsm_direction(rising, 299) == 1
    assert study.tsm_direction(falling, 299) == -1
    assert study.tsm_direction(rising, 100) == 0  # not enough history to say anything


def test_weights_are_gross_one_and_capped():
    series = {"A": [1.0 * (1.001 ** index) for index in range(300)],
              "B": [1.0 * (1.002 ** index) for index in range(300)]}
    index_of = {name: {index: index for index in range(300)} for name in series}
    stamps = {name: list(range(300)) for name in series}
    weights = study.weights_for(299, series, index_of, "tsm", {}, stamps)
    assert math.isclose(sum(abs(value) for value in weights.values()), 1.0, rel_tol=1e-9)
    assert all(abs(value) <= study.POSITION_CAP_MULTIPLE / len(weights) + 1e-9
               for value in weights.values())


def test_the_donchian_state_enters_on_a_breakout_and_exits_on_the_opposite_extreme():
    flat = [1.0 + 0.0001 * index for index in range(60)]
    breakout = flat + [1.2]
    assert study.donchian_state(breakout, len(breakout) - 1, 0) == 1
    breakdown = flat + [0.8]
    assert study.donchian_state(breakdown, len(breakdown) - 1, 0) == -1
    # A long position exits to flat when the close falls under the 20-day low.
    fading = flat + [1.0]
    fading[-1] = min(fading[-21:-1]) - 0.01
    assert study.donchian_state(fading, len(fading) - 1, 1) == 0
