"""Volatility scaling: the calm trade gets more size, the fast one less, and both stay capped."""
import pytest

import vol_sizing


def _candles(closes, spread=0.001, last_spread=None, tail=14,
             start=1_700_000_000, step=3600):
    """A series whose last `tail` bars can be given a different range than the rest.

    ATR(14) averages fourteen bars, so a change in the last bar alone moves the reading by a
    fourteenth of itself; the tail is what the volatility rule actually sees.
    """
    rows = []
    for index, close in enumerate(closes):
        current = spread
        if last_spread is not None and index >= len(closes) - tail:
            current = last_spread
        rows.append({"timestamp": start + index * step, "open": close,
                     "high": close * (1 + current), "low": close * (1 - current),
                     "close": close})
    return rows


def test_a_steady_series_is_sized_at_the_value_it_started_with():
    plan = vol_sizing.volatility_plan(_candles([1.0 + index * 0.0001 for index in range(300)]), "100")
    assert plan["measured"] is True
    assert plan["multiplier"] == pytest.approx(1.0, abs=0.01)
    assert plan["position_value"] == "100.00"


def test_a_calm_last_bar_is_sized_up_and_a_fast_one_down():
    steady = [1.0 + index * 0.0001 for index in range(300)]
    calm = _candles(steady, spread=0.01, last_spread=0.001)
    fast = _candles(steady, spread=0.001, last_spread=0.01)
    calm_plan = vol_sizing.volatility_plan(calm, "100")
    fast_plan = vol_sizing.volatility_plan(fast, "100")
    assert calm_plan["multiplier"] > 1.0
    assert fast_plan["multiplier"] < 1.0
    assert float(calm_plan["position_value"]) > 100.0
    assert float(fast_plan["position_value"]) < 100.0


def test_the_multiplier_is_capped_at_both_ends():
    steady = [1.0 + index * 0.0001 for index in range(300)]
    tiny = _candles(steady, spread=0.05, last_spread=0.0005)
    huge = _candles(steady, spread=0.001, last_spread=0.5)
    assert vol_sizing.volatility_plan(tiny, "100")["multiplier"] == vol_sizing.MAX_MULTIPLIER
    assert vol_sizing.volatility_plan(tiny, "100")["clamped"] == "cap"
    assert vol_sizing.volatility_plan(huge, "100")["multiplier"] == vol_sizing.MIN_MULTIPLIER
    assert vol_sizing.volatility_plan(huge, "100")["clamped"] == "floor"


def test_dollar_risk_comes_out_the_same_across_instruments():
    """The point of the rule: size x volatility is the target, not the notional."""
    steady = [1.0 + index * 0.0001 for index in range(300)]
    for spread in (0.0005, 0.002, 0.006):
        plan = vol_sizing.volatility_plan(
            _candles(steady, spread=0.004, last_spread=spread), "1000")
        if plan["clamped"] != "none":
            continue
        risk = float(plan["position_value"]) * plan["atr_pct"]
        target = 1000 * plan["target_atr_pct"]
        assert risk == pytest.approx(target, rel=0.02)


def test_short_history_abstains_and_leaves_the_size_alone():
    plan = vol_sizing.volatility_plan(_candles([1.0 + index * 0.0001 for index in range(20)]), "250")
    assert plan["measured"] is False
    assert plan["multiplier"] == 1.0
    assert plan["position_value"] == "250.00"
    assert plan["reason"].startswith("volatility_history_short")


def test_an_approved_multiplier_is_carried_rather_than_re_measured():
    steady = [1.0 + index * 0.0001 for index in range(300)]
    fresh = vol_sizing.volatility_plan(_candles(steady, spread=0.001, last_spread=0.01), "100")
    carried = vol_sizing.volatility_plan(_candles(steady, spread=0.001, last_spread=0.01), "100",
                                         carried=fresh["multiplier"])
    assert carried["basis"] == "carried_from_approval"
    assert carried["multiplier"] == fresh["multiplier"]
    # A carried value is still bounded: an approved candidate cannot carry an uncapped size.
    assert vol_sizing.volatility_plan(_candles(steady, spread=0.001, last_spread=0.01), "100",
                                      carried=50)["multiplier"] == vol_sizing.MAX_MULTIPLIER


def test_a_bad_position_value_is_refused_and_a_junk_carry_is_ignored():
    steady = _candles([1.0 + index * 0.0001 for index in range(300)])
    with pytest.raises(ValueError):
        vol_sizing.volatility_plan(steady, "0")
    with pytest.raises(ValueError):
        vol_sizing.volatility_plan(steady, "not-a-number")
    fallback = vol_sizing.volatility_plan(steady, "100", carried="oops")
    assert fallback["basis"] == "measured"
