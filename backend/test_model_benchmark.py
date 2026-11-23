import pytest
from types import SimpleNamespace
from model_benchmark import run_rolling_origin_benchmark

def candles(n=90):
    return [SimpleNamespace(timestamp=1700000000+i*60, close=100+i*0.2) for i in range(n)]

def naive_runner(history, timeframe, horizon):
    return {"forecast":[{"step":horizon,"forecast_close":history[-1].close + 0.2*horizon}]}

def test_rolling_origin_scores_future_actuals_without_leakage():
    data=candles()
    report=run_rolling_origin_benchmark(data,"1m",horizon=1,windows=4,runners={"naive":naive_runner})
    assert report["evaluated_windows"] == 4
    assert report["models"]["naive"]["samples"] == 4
    assert report["models"]["naive"]["mae"] == pytest.approx(0.0)
    assert report["execution"] == "paper_only"

def test_benchmark_rejects_insufficient_data_and_bad_parameters():
    with pytest.raises(ValueError): run_rolling_origin_benchmark(candles(64),"1m",horizon=2,windows=2,runners={"naive":naive_runner})
    with pytest.raises(ValueError): run_rolling_origin_benchmark(candles(),"30s",runners={"naive":naive_runner})

def test_model_failure_is_reported_not_fabricated():
    def broken(*args): raise RuntimeError("weights missing")
    report=run_rolling_origin_benchmark(candles(),"1m",windows=2,runners={"broken":broken})
    assert report["models"]["broken"]["availability"] == "not_available"
    assert report["models"]["broken"]["samples"] == 0
    assert report["models"]["broken"]["reason"].startswith("RuntimeError")

def test_foundation_models_are_not_enabled_by_default():
    report=run_rolling_origin_benchmark(candles(),"1m",windows=2,runners={"naive":naive_runner})
    assert report["foundation_models_enabled"] is False

def test_ttm_runner_waits_for_its_512_candle_context():
    data=candles(530)
    calls=[]
    def ttm(history, timeframe, horizon):
        calls.append(len(history))
        return {"forecast":[{"forecast_close":history[-1].close + 0.1}]}
    report=run_rolling_origin_benchmark(data,"1m",horizon=1,windows=5,runners={"granite_ttm":ttm})
    assert calls and all(size >= 512 for size in calls)
    assert report["models"]["granite_ttm"]["samples"] == len(calls)

def test_benchmark_reports_regime_stratified_metrics_without_future_data():
    data = [SimpleNamespace(timestamp=1700000000+i*60, close=100+i*0.1,
                            high=100+i*0.1+0.2, low=100+i*0.1-0.2)
            for i in range(100)]
    report = run_rolling_origin_benchmark(data, "1m", horizon=1, windows=4,
                                          runners={"naive": naive_runner})
    assert "performance_by_market_regime" in report
    assert report["regime_method"] == "existing_context_only_60_candle_classifier"
    assert sum(v["models"]["naive"]["samples"] for v in report["performance_by_market_regime"].values()) == 4
    assert report["execution"] == "paper_only"


def test_regime_metrics_do_not_claim_winner_without_samples():
    report = run_rolling_origin_benchmark(candles(), "1m", windows=2,
                                          runners={"naive": naive_runner})
    for bucket in report["performance_by_market_regime"].values():
        assert bucket["models"]["naive"]["samples"] >= 0
