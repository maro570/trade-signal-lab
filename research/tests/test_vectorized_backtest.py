import math

import pytest

from research.vectorized_backtest import evaluate_position_series


def test_vectorized_backtest_compounds_next_bar_returns_without_costs():
    report = evaluate_position_series(
        [0.01, 0.01, 0.01], [1.0, 1.0, 1.0], round_trip_cost_bps=0
    )
    assert report["bars"] == 3
    assert report["total_return_pct"] == pytest.approx(((1.01 ** 3) - 1) * 100)
    assert report["orders_sent"] is False


def test_vectorized_backtest_charges_entry_and_exit_turnover():
    report = evaluate_position_series(
        [0.0, 0.0], [1.0, 0.0], round_trip_cost_bps=10
    )
    assert report["turnover"] == pytest.approx(2.0)
    assert report["total_cost_bps"] == pytest.approx(20.0)
    assert report["total_return_pct"] < 0


def test_vectorized_backtest_rejects_non_finite_or_unbounded_inputs():
    with pytest.raises(ValueError, match="finite"):
        evaluate_position_series([0.01, math.nan], [1.0, 1.0], round_trip_cost_bps=1)
    with pytest.raises(ValueError, match="positions_must_be_between"):
        evaluate_position_series([0.01], [1.5], round_trip_cost_bps=1)
