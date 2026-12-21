"""The cross-asset harness, tested on made-up numbers before it is pointed at a model.

These tests exist because every function here can be wrong in a way that flatters the
experiment: an alignment that keeps a bar only one series has, a window split that overlaps, an
evaluation step that double-counts a three-bar forecast, a paired comparison that silently
drops the bars one arm missed, or a verdict that adopts an arm on the strength of the search
window.
"""
from __future__ import annotations

import pytest

from research import cross_asset_covariates as harness


def _bar(timestamp: int, close: float = 1.0) -> dict:
    return {"timestamp": timestamp, "open": close, "high": close, "low": close,
            "close": close, "volume": 1.0}


def test_alignment_keeps_only_bars_every_series_has():
    series = {
        "EURUSD": [_bar(1), _bar(2), _bar(3)],
        "USDX": [_bar(2), _bar(3), _bar(4)],
    }
    aligned = harness.align(series)
    assert [row["timestamp"] for row in aligned["EURUSD"]] == [2, 3]
    assert [row["timestamp"] for row in aligned["USDX"]] == [2, 3]


def test_alignment_with_no_common_bar_is_empty_not_shifted():
    aligned = harness.align({"a": [_bar(1)], "b": [_bar(2)]})
    assert aligned["a"] == [] and aligned["b"] == []


def test_the_windows_are_contiguous_and_cover_the_whole_range():
    bounds = harness.split_windows(100)
    assert bounds["search"][0] == 0
    assert bounds["search"][1] == bounds["confirm"][0]
    assert bounds["confirm"][1] == bounds["validate"][0]
    assert bounds["validate"][1] == 100


def test_a_window_too_short_to_split_is_refused_rather_than_shrunk():
    assert harness.split_windows(20) == {"search": (0, 0), "confirm": (0, 0),
                                         "validate": (0, 0)}


def test_evaluation_bars_never_overlap():
    indices = harness.evaluation_indices(0, 60)
    assert indices == list(range(0, 60, harness.STEP_BARS))


def test_the_cap_thins_the_step_instead_of_taking_a_prefix():
    indices = harness.evaluation_indices(0, 10_000)
    assert len(indices) <= harness.MAX_EVALUATION_BARS
    assert indices[-1] > 9_000, "the cap must still cover the end of the window"


def test_scoring_against_the_driftless_baseline():
    pairs = [(1.0, 1.0), (-1.0, -1.0), (0.0, 2.0)]
    out = harness.score(pairs)
    assert out["samples"] == 3
    assert out["mae"] == pytest.approx((0 + 0 + 2) / 3)
    assert out["baseline_mae"] == pytest.approx((1 + 1 + 2) / 3)
    assert out["skill"] == pytest.approx(1 - 2 / 3 / (4 / 3))
    assert out["direction_accuracy"] == pytest.approx(2 / 3, abs=1e-4)


def test_scoring_an_empty_arm_reports_nothing_rather_than_zero():
    out = harness.score([])
    assert out["samples"] == 0 and out["skill"] is None


def test_comparison_puts_the_better_arm_in_front():
    a = [(0.5, 1.0), (0.5, 1.0), (0.5, 1.0), (0.5, 1.0)]
    b = [(1.0, 1.0), (1.0, 1.0), (1.0, 1.0), (1.0, 1.0)]
    out = harness.compare(a, b)
    assert out["better_arm"] == "B"
    assert out["mean_difference"] < 0


def test_comparison_refuses_unpaired_arms():
    with pytest.raises(ValueError):
        harness.compare([(0.1, 0.1)], [(0.1, 0.1), (0.2, 0.2)])


def _row(skill_a: float, skill_b: float, t_stat: float) -> dict:
    return {"a": {"skill": skill_a}, "b": {"skill": skill_b},
            "compare": {"t_stat": t_stat, "better_arm": "B" if t_stat < 0 else "A"}}


def test_the_verdict_adopts_only_when_every_declared_target_clears_the_rule():
    good = {"confirm": _row(0.0, 0.2, -3.0), "validate": _row(0.0, 0.15, -2.5)}
    out = harness.verdict({"EURUSD": good, "GBPUSD": good})
    assert out["adopt_cross_asset"] is True
    assert len(out["checks"]) == 4


def test_the_verdict_refuses_a_win_that_only_shows_in_the_search_window():
    rows = {"search": _row(0.0, 0.3, -4.0),
            "confirm": _row(0.0, 0.05, -1.0),
            "validate": _row(0.0, 0.04, -0.5)}
    out = harness.verdict({"EURUSD": rows, "GBPUSD": rows})
    assert out["adopt_cross_asset"] is False
    assert out["verdict"] == "cross_asset_covariates_do_not_help"


def test_the_verdict_refuses_a_second_target_that_does_not_replicate():
    good = {"confirm": _row(0.0, 0.2, -3.0), "validate": _row(0.0, 0.15, -2.5)}
    bad = {"confirm": _row(0.0, -0.1, -3.0), "validate": _row(0.0, 0.2, -2.5)}
    out = harness.verdict({"EURUSD": good, "GBPUSD": bad})
    assert out["adopt_cross_asset"] is False


def test_the_verdict_refuses_an_arm_that_beats_the_other_but_not_doing_nothing():
    rows = {"confirm": _row(-0.5, -0.2, -3.0), "validate": _row(-0.5, -0.1, -2.5)}
    out = harness.verdict({"EURUSD": rows, "GBPUSD": rows})
    assert out["adopt_cross_asset"] is False
