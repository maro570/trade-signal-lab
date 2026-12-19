"""A limit one spread inside the market, with the misses counted."""
import limit_entry


def test_the_limit_sits_one_spread_inside_the_market():
    assert limit_entry.limit_price("BUY", 100.0, 0.02) == 99.98
    assert limit_entry.limit_price("SELL", 100.0, 0.02) == 100.02
    assert limit_entry.limit_price("BUY", 100.0, None) is None
    assert limit_entry.limit_price("BUY", 0.0, 0.02) is None


def test_a_fill_needs_the_bar_to_reach_the_limit():
    assert limit_entry.fills("BUY", 99.98, {"low": 99.90, "high": 100.10}) is True
    assert limit_entry.fills("BUY", 99.98, {"low": 99.99, "high": 100.10}) is False
    assert limit_entry.fills("SELL", 100.02, {"low": 99.90, "high": 100.10}) is True
    assert limit_entry.fills("SELL", 100.02, {"low": 99.90, "high": 100.00}) is False
    assert limit_entry.fills("BUY", 99.98, {}) is None


def test_the_improvement_is_the_spread_that_was_avoided():
    assert limit_entry.improvement_pct("BUY", 99.98, 100.0) == 0.02
    assert limit_entry.improvement_pct("SELL", 100.02, 100.0) == 0.02


def test_measure_counts_fills_misses_and_unreadable_attempts_separately():
    report = limit_entry.measure([
        {"filled": True, "improvement_pct": 0.02},
        {"filled": True, "improvement_pct": 0.02},
        {"filled": False, "missed_move_pct": 0.9},
        {"filled": None},
    ])
    assert report["attempts"] == 4
    assert report["filled"] == 2 and report["missed"] == 1 and report["unmeasured"] == 1
    assert report["fill_rate_pct"] == 66.67
    assert report["mean_improvement_pct"] == 0.02
    assert report["mean_missed_move_pct"] == 0.9
