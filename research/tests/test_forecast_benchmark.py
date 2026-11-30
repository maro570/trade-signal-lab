from hypothesis import given, strategies as st

from research.forecast_benchmark import chronological_split, evaluate_rows, metrics


def _row(index, *, symbol="EURUSD", timeframe="5m", horizon=1, regime="trend", model="chronos_2"):
    origin = 1.1 + index / 100000
    return {
        "symbol": symbol, "timeframe": timeframe, "horizon_candles": horizon,
        "market_regime": regime, "model": model,
        "origin_close": origin, "forecast_close": origin + 0.0001,
        "actual_close": origin + 0.0002, "created_at": index + 1,
        "resolved_at": index + 2, "target_timestamp": index + 3,
    }


def test_chronological_split_keeps_time_order_and_60_20_20_sizes():
    rows = [_row(i) for i in range(100)]
    split = chronological_split(rows)
    assert [len(split[k]) for k in ("train", "validation", "holdout")] == [60, 20, 20]
    assert max(r["target_timestamp"] for r in split["train"]) < min(r["target_timestamp"] for r in split["validation"])
    assert max(r["target_timestamp"] for r in split["validation"]) < min(r["target_timestamp"] for r in split["holdout"])


def test_cohorts_are_never_pooled_across_symbol_timeframe_or_horizon():
    rows = [_row(i) for i in range(40)]
    rows += [_row(i, symbol="GBPUSD", timeframe="15m", horizon=3) for i in range(40)]
    report = evaluate_rows(rows, minimum_samples=30)
    assert len(report["groups"]) == 2
    assert {g["cohort"]["symbol"] for g in report["groups"]} == {"EURUSD", "GBPUSD"}
    assert all(g["eligible_for_comparison"] for g in report["groups"])


def test_small_sample_is_not_ranked_or_promoted():
    report = evaluate_rows([_row(i) for i in range(12)], minimum_samples=30)
    assert report["groups"][0]["eligible_for_comparison"] is False
    assert report["groups"][0]["eligibility_reason"] == "insufficient_samples"
    assert report["engine_weights_changed"] is False
    assert report["orders_sent"] is False


def test_metrics_match_forward_journal_definition():
    result = metrics([_row(1), _row(2)])
    assert result["samples"] == 2
    assert result["mae"] == 0.0001
    assert result["directional_accuracy_pct"] == 100.0


@given(st.lists(st.floats(min_value=0.5, max_value=5.0, allow_nan=False, allow_infinity=False), min_size=1, max_size=80))
def test_metrics_are_finite_for_positive_prices(prices):
    rows = []
    for index, price in enumerate(prices):
        rows.append({
            "origin_close": price,
            "forecast_close": price * 1.001,
            "actual_close": price * 0.999,
        })
    result = metrics(rows)
    assert result["samples"] == len(prices)
    assert result["mae"] >= 0
    assert 0 <= result["smape_pct"] <= 200
    assert 0 <= result["directional_accuracy_pct"] <= 100


def test_statsforecast_baseline_metrics_validate_prices_and_direction():
    from research.statsforecast_baseline import score_series

    result = score_series([1.02, 0.98], [1.01, 0.99], [1.00, 1.00])
    assert result["samples"] == 2
    assert result["mae"] == 0.01
    assert result["directional_accuracy_pct"] == 0.0


def test_statsforecast_baseline_rejects_invalid_price_arrays():
    import pytest
    from research.statsforecast_baseline import score_series

    with pytest.raises(ValueError, match="finite and positive"):
        score_series([1.0], [float("nan")], [1.0])
