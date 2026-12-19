"""The second design's frame and features: one day's trading, and nothing from the future."""
import math

import pytest

from research import own_model_v2 as v2


def _hourly(count, start=1_699_920_000, price=1.10):  # a UTC midnight, so days line up
    bars = []
    for index in range(count):
        drift = 0.0001 * math.sin(index / 11.0)
        open_price = price
        close = price * (1.0 + drift)
        bars.append({"t": start + index * 3600, "o": open_price,
                     "h": max(open_price, close) * 1.0003,
                     "l": min(open_price, close) * 0.9997, "c": close})
        price = close
    return bars


def test_aggregated_daily_bars_are_one_utc_day_each():
    hourly = _hourly(24 * 5)
    daily = v2.aggregate_daily(hourly)
    assert len(daily) == 5
    assert all(bar["hours"] == 24 for bar in daily)
    first = daily[0]
    assert first["o"] == hourly[0]["o"]
    assert first["c"] == hourly[23]["c"]
    assert first["h"] == max(bar["h"] for bar in hourly[:24])
    assert first["l"] == min(bar["l"] for bar in hourly[:24])


def test_features_are_the_frozen_set_and_finite():
    bars = {"EURUSD": _hourly(24 * 300)}
    rows = v2.build_features(bars, v2.FRAME_DAILY)
    series = rows["EURUSD"]
    assert series
    names = v2.feature_names("EURUSD", v2.FRAME_DAILY)
    assert len(names) == 36
    assert set(series[-1]["features"]) == set(names)
    for value in series[-1]["features"].values():
        assert value is not None and math.isfinite(value)


def test_appending_future_bars_does_not_change_a_row():
    hourly = _hourly(24 * 300)
    full = {row["t"]: row for row in v2.build_features({"EURUSD": hourly}, v2.FRAME_DAILY)["EURUSD"]}
    short = {row["t"]: row for row in
             v2.build_features({"EURUSD": hourly[:24 * 280]}, v2.FRAME_DAILY)["EURUSD"]}
    shared = [stamp for stamp in short if stamp in full]
    assert len(shared) > 10
    for stamp in shared:
        assert short[stamp]["features"] == full[stamp]["features"]


def test_rank_target_is_monotone_and_bounded():
    rows = [{"fwd_ret": value} for value in (0.003, -0.001, 0.002, -0.004, 0.0)]
    target = v2.rank_target(rows)
    assert target.min() > -1.0 and target.max() < 1.0
    order = sorted(range(len(rows)), key=lambda index: rows[index]["fwd_ret"])
    assert list(target[order]) == sorted(target)


def test_fold_schedule_purges_at_the_seam():
    axis = list(range(600))
    for horizon in (1, 3):
        for fold in v2.fold_schedule(axis, train_size=250, block=50, horizon=horizon):
            assert fold["train_hi"] - 1 + horizon < fold["predict_lo"]
            assert fold["predict_hi"] - fold["predict_lo"] == 50


def test_pinball_loss_matches_its_definition():
    actual = [1.0, 2.0, 3.0]
    predicted = [0.0, 2.0, 5.0]
    quantile = 0.9
    expected = sum(max(quantile * (a - p), (quantile - 1.0) * (a - p))
                   for a, p in zip(actual, predicted)) / 3
    assert v2._pinball(__import__("numpy").asarray(actual), __import__("numpy").asarray(predicted),
                       quantile) == pytest.approx(expected)
