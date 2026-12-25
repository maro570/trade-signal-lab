"""The own-model feature builder must not see the future, and must not fill a gap."""
import math

import pytest

from research import own_model_data as data


def _bars(count, start=1_600_000_000, step=86400):
    bars = []
    price = 1.1000
    for index in range(count):
        drift = 0.0002 * math.sin(index / 7.0)
        open_price = price
        close = price * (1.0 + drift)
        bars.append({"t": start + index * step, "o": open_price,
                     "h": max(open_price, close) * 1.0005,
                     "l": min(open_price, close) * 0.9995, "c": close})
        price = close
    return bars


def _by_time(rows):
    return {row["t"]: row for row in rows}


def test_appending_future_bars_does_not_change_an_existing_row():
    bars = _bars(600)
    full = _by_time(data.build_rows(bars, "1d"))
    truncated = _by_time(data.build_rows(bars[:400], "1d"))
    shared = [stamp for stamp in truncated if stamp in full]
    assert len(shared) > 100
    for stamp in shared:
        assert truncated[stamp]["features"] == full[stamp]["features"]


def test_every_feature_is_present_and_finite():
    rows = data.build_rows(_bars(600), "1d")
    data.add_cross_sectional({"EURUSD": rows, "GBPUSD": data.build_rows(_bars(600), "1d")})
    assert rows
    expected = set(data.frame_features("1d"))
    for row in rows:
        assert set(row["features"]) == expected
        for value in row["features"].values():
            assert value is not None and math.isfinite(value)


def test_the_target_is_the_forward_return_and_the_risk_unit_is_the_entry_atr():
    rows = data.build_rows(_bars(600), "1d")
    with_targets = data.add_targets(rows, 3)
    assert len(with_targets) == len(rows) - 3
    for index, row in enumerate(with_targets):
        forward = math.log(rows[index + 3]["close"] / row["close"])
        assert row["t"] == rows[index]["t"]
        assert row["fwd_ret"] == pytest.approx(forward)
        assert row["y"] == pytest.approx(forward / row["features"]["atr14_pct"])


def test_a_missing_bar_removes_the_row_rather_than_being_filled():
    bars = _bars(600)
    holed = bars[:300] + bars[301:]
    rows = _by_time(data.build_rows(holed, "1d"))
    assert bars[300]["t"] not in rows
    # the row right after the hole exists but its 20-bar window now spans it, which is the
    # honest behaviour: the gap is in the data, so the window is shorter, not interpolated.
    assert bars[302]["t"] in rows


def test_cross_sectional_features_use_only_the_same_timestamp():
    frame = "1d"
    bars = _bars(400)
    # Both instruments are truncated at the same bar, so the shared timestamps carry the
    # same cross-section in both sets and only the future has been removed.
    set_a = {"EURUSD": data.build_rows(bars, frame), "GBPUSD": data.build_rows(bars, frame)}
    set_b = {"EURUSD": data.build_rows(bars[:350], frame),
             "GBPUSD": data.build_rows(bars[:350], frame)}
    data.add_cross_sectional(set_a)
    data.add_cross_sectional(set_b)
    a = _by_time(set_a["EURUSD"])
    b = _by_time(set_b["EURUSD"])
    shared = [stamp for stamp in b if stamp in a]
    assert shared
    for stamp in shared:
        assert a[stamp]["features"]["xs_ret_5"] == b[stamp]["features"]["xs_ret_5"]


def test_three_day_frame_keeps_the_open_high_low_close_of_its_span():
    bars = _bars(9)
    blocks = data.three_day_frame(bars)
    assert len(blocks) == 3
    assert blocks[0]["o"] == bars[0]["o"]
    assert blocks[0]["c"] == bars[2]["c"]
    assert blocks[0]["h"] == max(bar["h"] for bar in bars[0:3])
    assert blocks[0]["l"] == min(bar["l"] for bar in bars[0:3])


def test_fold_schedule_purges_every_training_target_at_the_seam():
    from research.own_model_walkforward import fold_schedule

    axis = list(range(1000))
    for horizon in (1, 3):
        folds = fold_schedule(axis, train_size=300, block=50, horizon=horizon)
        assert folds
        for fold in folds:
            # A training row at the last allowed position has its target at most `horizon`
            # bars later, and that must still fall strictly before the first predicted bar.
            assert fold["train_hi"] - 1 + horizon < fold["predict_lo"]
            assert fold["predict_hi"] - fold["predict_lo"] == 50
        # prediction blocks are contiguous and never repeat a bar
        for earlier, later in zip(folds, folds[1:]):
            assert earlier["predict_hi"] == later["predict_lo"]


def test_ridge_recovers_a_known_linear_relation_and_shrinks_the_rest():
    import numpy as np
    from research.own_model_walkforward import fit_ridge, predict

    rng = np.random.default_rng(7)
    features = rng.normal(size=(400, 3))
    target = 2.0 * features[:, 0] - 1.0 * features[:, 1]
    model = fit_ridge(features, target)
    coefficients = model["coefficients"]
    # alpha shrinks every coefficient towards zero, so the recovered 2.0 lands just under it.
    assert 1.8 < coefficients[0] < 2.02 and -1.1 < coefficients[1] < -0.85
    assert abs(coefficients[2]) < 0.15
    held_out = rng.normal(size=(50, 3))
    expected = 2.0 * held_out[:, 0] - 1.0 * held_out[:, 1]
    assert float(np.max(np.abs(predict(model, held_out) - expected))) < 0.25
