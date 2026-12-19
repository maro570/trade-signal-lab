"""The information coefficient is a rank correlation with its sample size attached."""
import math
import sqlite3

import pytest

from research import forecast_ic


def test_spearman_is_one_for_a_monotone_series_and_minus_one_for_its_reverse():
    xs = [1.0, 2.0, 3.0, 4.0]
    assert forecast_ic.spearman(xs, [10.0, 20.0, 30.0, 40.0]) == pytest.approx(1.0)
    assert forecast_ic.spearman(xs, [40.0, 30.0, 20.0, 10.0]) == pytest.approx(-1.0)


def test_ties_do_not_depend_on_arrival_order():
    forward = forecast_ic.spearman([1, 2, 2, 3], [1, 2, 3, 4])
    backward = forecast_ic.spearman([3, 2, 2, 1], [4, 3, 2, 1])
    assert forward == pytest.approx(backward)


def test_a_constant_series_is_undefined_rather_than_zero():
    assert forecast_ic.spearman([1, 1, 1, 1], [1, 2, 3, 4]) is None


def test_the_interval_widens_as_the_sample_shrinks():
    wide = forecast_ic.fisher_interval(0.1, 40)
    narrow = forecast_ic.fisher_interval(0.1, 4000)
    assert wide[1] - wide[0] > narrow[1] - narrow[0]
    assert forecast_ic.fisher_interval(0.1, 2) == (None, None)


def test_the_sample_needed_for_a_ten_point_interval_is_about_three_hundred_and_eighty():
    assert 380 <= forecast_ic.samples_for_half_width(0.10) <= 395
    with pytest.raises(ValueError):
        forecast_ic.samples_for_half_width(0)


def test_a_cell_below_the_minimum_sample_is_reported_as_insufficient():
    cell = forecast_ic.information_coefficient([(0.1, 0.2)] * 5, minimum_samples=30)
    assert cell["status"] == "insufficient_samples" and cell["ic"] is None


def test_the_report_groups_by_instrument_and_pools_by_horizon():
    rows = []
    for index in range(60):
        move = 0.001 * index
        rows.append({"symbol": "EURUSD", "timeframe": "1h", "horizon_candles": 3,
                     "forecast_return": move, "realised_return": move})
        rows.append({"symbol": "GBPUSD", "timeframe": "1h", "horizon_candles": 3,
                     "forecast_return": move, "realised_return": move})
    result = forecast_ic.report(rows, minimum_samples=30)
    assert len(result["cells"]) == 2
    assert result["pooled_by_horizon"]["3"]["n"] == 120
    assert result["cells_with_positive_ic"] == 2
    assert result["pooled_by_horizon"]["3"]["ic"] == pytest.approx(1.0)


def test_the_store_is_read_as_forecast_and_realised_returns(tmp_path):
    path = tmp_path / "forecast.sqlite3"
    connection = sqlite3.connect(path)
    connection.execute("""CREATE TABLE forecast_observations (
        id INTEGER PRIMARY KEY, symbol TEXT, timeframe TEXT, horizon_candles INTEGER,
        origin_close REAL, forecast_close REAL, actual_close REAL, model TEXT, record_kind TEXT)""")
    connection.execute("INSERT INTO forecast_observations VALUES (1,'EURUSD','1h',3,100.0,101.0,100.5,'chronos_3_mini','single_engine')")
    connection.execute("INSERT INTO forecast_observations VALUES (2,'EURUSD','1h',3,100.0,101.0,NULL,'chronos_3_mini','single_engine')")
    connection.commit()
    connection.close()
    rows = forecast_ic.rows_from_store(str(path))
    assert len(rows) == 1
    assert rows[0]["forecast_return"] == pytest.approx(0.01)
    assert rows[0]["realised_return"] == pytest.approx(0.005)
    assert math.isclose(rows[0]["forecast_return"] - rows[0]["realised_return"], 0.005)
