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


def test_duplicate_target_timestamps_never_cross_train_validation_boundary():
    rows = []
    for stamp in range(40):
        for model_index in range(2):
            rows.append({
                "target_timestamp": stamp + 1,
                "created_at": stamp * 2 + model_index,
                "origin_close": 1.0,
                "forecast_close": 1.001,
                "actual_close": 1.002,
            })
    folds = rolling_origin_splits(
        rows, initial_train_size=30, horizon=5, step=5, max_windows=2
    )
    assert len(folds) == 2
    for fold in folds:
        train_times = [row["target_timestamp"] for row in fold["train"]]
        validation_times = [row["target_timestamp"] for row in fold["validation"]]
        assert max(train_times) < min(validation_times)
        assert len(fold["validation"]) == 10


def test_benchmark_report_includes_expanding_folds_per_matched_cohort():
    from research.forecast_benchmark import evaluate_rows

    rows = []
    for index in range(60):
        origin = 1.1 + index / 100000
        rows.append({
            "account_mode": "demo", "ensemble_complete": 1,
            "symbol": "EURUSD", "timeframe": "5m", "horizon_candles": 1,
            "market_regime": "trend", "model": "chronos_2",
            "origin_close": origin, "forecast_close": origin + 0.0001,
            "actual_close": origin + 0.0002, "created_at": index + 1,
            "resolved_at": index + 2, "target_timestamp": index + 3,
        })
    report = evaluate_rows(rows, minimum_samples=30)
    folds = report["groups"][0]["rolling_origin"]
    assert len(folds) == 5
    assert all(fold["holdout_used_for_tuning"] is False for fold in folds)
    assert all(fold["train_through"] < fold["validation_from"] for fold in folds)
