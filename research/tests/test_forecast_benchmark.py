from hypothesis import given, strategies as st

from research.forecast_benchmark import chronological_split, evaluate_rows, metrics


def _row(index, *, account_mode="demo", ensemble_complete=1, symbol="EURUSD",
         timeframe="5m", horizon=1, regime="trend", model="chronos_2"):
    origin = 1.1 + index / 100000
    return {
        "account_mode": account_mode, "ensemble_complete": ensemble_complete,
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


def test_cohorts_are_never_pooled_across_account_symbol_timeframe_or_horizon():
    rows = [_row(i, account_mode="demo") for i in range(40)]
    rows += [_row(i, account_mode="demo", symbol="GBPUSD", timeframe="15m", horizon=3)
             for i in range(40)]
    rows += [_row(i, account_mode="real") for i in range(40)]
    report = evaluate_rows(rows, minimum_samples=30)
    assert len(report["groups"]) == 3
    assert {g["cohort"]["symbol"] for g in report["groups"]} == {"EURUSD", "GBPUSD"}
    assert {g["cohort"]["account_mode"] for g in report["groups"]} == {"demo", "real"}
    assert all(g["eligible_for_comparison"] for g in report["groups"])


def test_small_sample_is_not_ranked_or_promoted():
    report = evaluate_rows([_row(i) for i in range(12)], minimum_samples=30)
    assert report["groups"][0]["eligible_for_comparison"] is False
    assert report["groups"][0]["eligibility_reason"] == "insufficient_directional_samples"
    assert report["engine_weights_changed"] is False
    assert report["orders_sent"] is False


def test_metrics_match_forward_journal_definition():
    result = metrics([_row(1), _row(2)])
    assert result["samples"] == 2
    assert result["directional_samples"] == 2
    assert result["non_directional_samples"] == 0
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
    assert result["directional_samples"] == len(prices)
    assert result["non_directional_samples"] == 0
    assert result["mae"] >= 0
    assert 0 <= result["smape_pct"] <= 200
    assert 0 <= result["directional_accuracy_pct"] <= 100


def test_statsforecast_baseline_metrics_validate_prices_and_direction():
    from research.statsforecast_baseline import score_series

    result = score_series([1.02, 0.98], [0.99, 1.01], [1.00, 1.00])
    assert result["samples"] == 2
    assert result["mae"] == 0.03
    assert result["directional_accuracy_pct"] == 0.0


def test_statsforecast_baseline_rejects_invalid_price_arrays():
    import pytest
    from research.statsforecast_baseline import score_series

    with pytest.raises(ValueError, match="finite and positive"):
        score_series([1.0], [float("nan")], [1.0])



def test_flat_outcomes_do_not_count_as_directional_accuracy_or_eligibility():
    row = _row(1)
    row["actual_close"] = row["origin_close"]
    result = metrics([row])
    assert result["samples"] == 1
    assert result["directional_samples"] == 0
    assert result["non_directional_samples"] == 1
    assert result["directional_accuracy_pct"] is None
    report = evaluate_rows([row], minimum_samples=1)
    assert report["groups"][0]["eligible_for_comparison"] is False
    assert report["groups"][0]["eligibility_reason"] == "insufficient_directional_samples"


def test_unverified_and_unknown_account_rows_are_preserved_but_not_benchmarked():
    rows = [
        _row(1, account_mode="demo", ensemble_complete=0),
        _row(2, account_mode="unknown", ensemble_complete=1),
    ]
    report = evaluate_rows(rows, minimum_samples=1)
    assert report["rows_seen"] == 2
    assert report["verified_rows"] == 0
    assert report["unverified_rows"] == 2
    assert report["groups"] == []



def test_daily_and_higher_timeframes_are_not_eligible_for_research_benchmarks():
    report = evaluate_rows([_row(1, timeframe="1d")], minimum_samples=1)
    assert report["rows_seen"] == 1
    assert report["valid_rows"] == 0
    assert report["invalid_rows"] == 1
    assert report["groups"] == []
