import pytest

from research.forecast_benchmark import rolling_origin_splits


def _rows(count):
    return [
        {
            "target_timestamp": index + 1,
            "resolved_at": index + 2,
            "created_at": index,
            "origin_close": 1.0 + index / 10000,
            "forecast_close": 1.001 + index / 10000,
            "actual_close": 1.002 + index / 10000,
        }
        for index in range(count)
    ]


def test_expanding_rolling_origin_folds_never_train_on_future_rows():
    rows = list(reversed(_rows(70)))
    folds = rolling_origin_splits(
        rows, initial_train_size=30, horizon=5, step=5, max_windows=5
    )

    assert len(folds) == 5
    validation_seen = []
    for fold in folds:
        train_times = [row["target_timestamp"] for row in fold["train"]]
        validation_times = [row["target_timestamp"] for row in fold["validation"]]
        assert len(fold["train"]) >= 30
        assert len(fold["validation"]) == 5
        assert max(train_times) < min(validation_times)
        validation_seen.extend(validation_times)
    assert len(validation_seen) == len(set(validation_seen))


def test_rolling_origin_requires_non_overlapping_validation_windows():
    with pytest.raises(ValueError, match="step_must_be_at_least_horizon"):
        rolling_origin_splits(_rows(60), initial_train_size=30, horizon=10, step=5)


def test_rolling_origin_returns_no_folds_when_history_is_too_short():
    assert rolling_origin_splits(_rows(34), initial_train_size=30, horizon=5) == []
