"""The study's arithmetic, on a small synthetic series it can be checked against."""
import math
import os

import pytest

from research import horizon_cost_study as study


def _write_bars(path, bars):
    with open(path, "w", encoding="utf-8") as handle:
        for bar in bars:
            handle.write("%d,%.6f,%.6f,%.6f,%.6f\n" % bar)


def _series(count=200, start=1.0, step=0.0005, amplitude=0.002):
    bars = []
    price = start
    for index in range(count):
        price += step
        high = price * (1 + amplitude)
        low = price * (1 - amplitude)
        bars.append((1_699_920_000 + index * 86400, price, high, low, price))
    return bars


def test_aggregate_merges_bars_into_the_span():
    bars = [{"t": 1, "o": 1.0, "h": 1.1, "l": 0.9, "c": 1.05},
            {"t": 2, "o": 1.05, "h": 1.2, "l": 1.0, "c": 1.15},
            {"t": 3, "o": 1.15, "h": 1.3, "l": 1.1, "c": 1.25}]
    merged = study.aggregate(bars, 3)
    assert len(merged) == 1
    assert merged[0]["o"] == 1.0 and merged[0]["c"] == 1.25
    assert merged[0]["h"] == 1.3 and merged[0]["l"] == 0.9


def test_atr_percent_is_positive_and_scale_free():
    bars = [{"t": index, "o": price, "h": price * 1.01, "l": price * 0.99, "c": price}
            for index, price in enumerate([1.0 + 0.001 * index for index in range(100)])]
    atr = study.atr_percent(bars)
    assert atr is not None and 0.005 < atr < 0.05


def test_forward_returns_are_non_overlapping():
    bars = [{"t": index, "o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0 + 0.01 * index}
            for index in range(20)]
    values = study.forward_returns(bars, 3, 3)
    assert len(values) == 6
    assert values[0][1] == pytest.approx(1.03 / 1.0 - 1.0)


def _frames(tmp_path):
    """An hourly series whose bars are small and a daily series whose bars are not, so the
    risk of a trade grows with the frame the way it does in the market."""
    _write_bars(os.path.join(tmp_path, "bars_EURUSD_1h.csv"), _series(400, amplitude=0.0005))
    _write_bars(os.path.join(tmp_path, "bars_EURUSD_1d.csv"), _series(400, amplitude=0.004))


def test_cost_by_horizon_falls_as_the_horizon_widens(tmp_path):
    _frames(tmp_path)
    table = study.cost_by_horizon(str(tmp_path))
    assert "EURUSD" in table
    hourly = table["EURUSD"]["horizons"]["1h"]["cost_per_r"]
    daily = table["EURUSD"]["horizons"]["1d"]["cost_per_r"]
    three_day = table["EURUSD"]["horizons"]["3d"]["cost_per_r"]
    assert hourly > daily > three_day
    assert table["EURUSD"]["horizons"]["3d"]["trades_per_year"] == pytest.approx(84.0)


def test_the_swap_breakeven_is_positive_for_a_wider_horizon(tmp_path):
    _frames(tmp_path)
    table = study.cost_by_horizon(str(tmp_path))
    breakeven = study.swap_breakeven(table)
    assert breakeven["EURUSD"]["3d"] > 0


def test_a_missing_instrument_is_skipped_rather_than_faked(tmp_path):
    assert study.cost_by_horizon(str(tmp_path)) == {}
    assert study.limit_entry_information(str(tmp_path), {})["attempts"] == 0
    assert study.mean([]) is None
