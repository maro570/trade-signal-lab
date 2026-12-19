"""The reference-rate series and its features: one source, no lookahead, 20 inputs."""
import math

from research import own_model_v3 as v3


def _ecb_rows(count):
    rows = []
    for index in range(count):
        stamp = 915_148_800 + index * 86400  # 1999-01-04 onwards, one row a day
        euro_usd = 1.10 + 0.02 * math.sin(index / 30.0)
        rows.append({"t": stamp, "USD": euro_usd, "GBP": 0.80 + 0.01 * math.cos(index / 25.0),
                     "JPY": 130.0 + 3.0 * math.sin(index / 40.0),
                     "AUD": 1.60 + 0.02 * math.cos(index / 33.0)})
    return rows


def test_crosses_are_derived_from_the_same_rows():
    series = v3.build_series(_ecb_rows(10))
    for index, row in enumerate(_ecb_rows(10)):
        assert series["EURUSD"][index]["c"] == row["USD"]
        assert series["GBPUSD"][index]["c"] == row["USD"] / row["GBP"]
        assert series["USDJPY"][index]["c"] == row["JPY"] / row["USD"]
        assert series["AUDUSD"][index]["c"] == row["USD"] / row["AUD"]


def test_features_are_the_frozen_set_and_finite():
    rows = v3.build_features(v3.build_series(_ecb_rows(400)))
    series = rows["EURUSD"]
    assert series
    assert set(series[-1]["features"]) == set(v3.FEATURES)
    for value in series[-1]["features"].values():
        assert value is not None and math.isfinite(value)


def test_appending_future_rows_does_not_change_a_row():
    rows = _ecb_rows(400)
    full = {row["t"]: row for row in v3.build_features(v3.build_series(rows))["EURUSD"]}
    short = {row["t"]: row for row in v3.build_features(v3.build_series(rows[:350]))["EURUSD"]}
    shared = [stamp for stamp in short if stamp in full]
    assert len(shared) > 10
    for stamp in shared:
        assert short[stamp]["features"] == full[stamp]["features"]


def test_the_risk_unit_is_horizon_scaled_volatility():
    rows = v3.add_forward(v3.build_features(v3.build_series(_ecb_rows(400)))["EURUSD"], 3)
    row = rows[0]
    assert row["risk"] == v3.STOP_ATR * row["close"] * row["sigma_20"] * math.sqrt(3)
    assert row["y"] == row["fwd_ret"] / (row["risk"] / row["close"])
