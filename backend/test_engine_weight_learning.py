import pytest
import engine_weight_learning as learning
from engine_capacity import CAPACITY_ENGINE_IDS


def _config():
    return {"global": {"minimum_active_engines": 7, "maximum_dispersion_pct": 2.0},
            "engines": {key: {"enabled": True, "weight": 1.0, "timeframes": ["5m"]}
                        for key in learning.ENGINE_IDS}}


def test_no_engine_weight_changes_without_comparable_forward_evidence():
    current = _config()
    proposed, suggestions = learning.suggest_engine_weights([], current)
    assert proposed == current
    assert len(suggestions) == len(CAPACITY_ENGINE_IDS)
    assert all(item["action"] == "hold_insufficient_comparable_forward_samples" for item in suggestions)


def test_engine_weight_suggestions_require_same_market_timeframe_horizon_and_minimum_samples():
    current = _config()
    rows = []
    for model in (CAPACITY_ENGINE_IDS[0], "toto_2_4m"):
        for i in range(30):
            origin = 1.0
            # Chronos is materially closer; Toto has poor sMAPE and directional accuracy.
            forecast = 1.001 if model == CAPACITY_ENGINE_IDS[0] else 0.99
            actual = 1.002
            rows.append({"model": model, "symbol": "EURUSD", "timeframe": "5m",
                         "horizon_candles": 3, "origin_close": origin,
                         "forecast_close": forecast, "actual_close": actual, "account_mode": "demo"})
    proposed, suggestions = learning.suggest_engine_weights(rows, current)
    by_id = {item["engine"]: item for item in suggestions}
    assert by_id[CAPACITY_ENGINE_IDS[0]]["action"] == "suggest_small_increase"
    assert by_id["toto_2_4m"]["action"] == "suggest_small_decrease"
    assert proposed["engines"][CAPACITY_ENGINE_IDS[0]]["weight"] == 1.05
    assert proposed["engines"]["toto_2_4m"]["weight"] == 0.95


def test_different_timeframes_are_not_compared():
    current = _config()
    rows = []
    for model, timeframe in ((CAPACITY_ENGINE_IDS[0], "5m"), ("toto_2_4m", "15m")):
        for i in range(30):
            rows.append({"model": model, "symbol": "EURUSD", "timeframe": timeframe,
                         "horizon_candles": 3, "origin_close": 1.0,
                         "forecast_close": 1.001, "actual_close": 1.002, "account_mode": "demo"})
    proposed, suggestions = learning.suggest_engine_weights(rows, current)
    assert proposed == current
    assert all(item["action"] == "hold_insufficient_comparable_forward_samples" for item in suggestions)



def test_engine_weight_learning_keeps_demo_and_real_evidence_separate():
    current = _config()
    rows = []
    for model in (CAPACITY_ENGINE_IDS[0], "toto_2_4m"):
        for i in range(30):
            rows.append({"model": model, "symbol": "EURUSD", "timeframe": "5m",
                         "horizon_candles": 3, "origin_close": 1.0,
                         "forecast_close": 1.001 if model == CAPACITY_ENGINE_IDS[0] else 0.99,
                         "actual_close": 1.002, "account_mode": "demo"})
            rows.append({"model": model, "symbol": "EURUSD", "timeframe": "5m",
                         "horizon_candles": 3, "origin_close": 1.0,
                         "forecast_close": 1.001 if model == "toto_2_4m" else 0.99,
                         "actual_close": 1.002, "account_mode": "real"})
    demo_config, demo_suggestions = learning.suggest_engine_weights(rows, current)
    demo = {x["engine"]: x for x in demo_suggestions}
    assert demo[CAPACITY_ENGINE_IDS[0]]["action"] == "suggest_small_increase"
    assert demo["toto_2_4m"]["action"] == "suggest_small_decrease"
    assert demo_config["engines"][CAPACITY_ENGINE_IDS[0]]["weight"] == 1.05
    assert demo_config["engines"]["toto_2_4m"]["weight"] == 0.95
    real_config, real_suggestions = learning.suggest_engine_weights(rows, current, account_mode="real")
    real = {x["engine"]: x for x in real_suggestions}
    assert real["toto_2_4m"]["action"] == "suggest_small_increase"
    assert real[CAPACITY_ENGINE_IDS[0]]["action"] == "suggest_small_decrease"
    assert real_config["engines"]["toto_2_4m"]["weight"] == 1.05
    assert real_config["engines"][CAPACITY_ENGINE_IDS[0]]["weight"] == 0.95
    with pytest.raises(ValueError, match="explicit Demo or Real"):
        learning.suggest_engine_weights(rows, current, account_mode=None)


def test_unknown_account_provenance_is_excluded_from_mode_specific_learning():
    current = _config()
    rows = []
    for model in (CAPACITY_ENGINE_IDS[0], "toto_2_4m"):
        for i in range(30):
            rows.append({"model": model, "symbol": "EURUSD", "timeframe": "5m",
                         "horizon_candles": 3, "origin_close": 1.0,
                         "forecast_close": 1.001, "actual_close": 1.002,
                         "account_mode": "unknown"})
    proposed, suggestions = learning.suggest_engine_weights(
        rows, current, account_mode="demo")
    assert proposed == current
    assert all(x["action"] == "hold_insufficient_comparable_forward_samples"
               for x in suggestions)



def test_flat_actual_moves_are_excluded_from_engine_directional_accuracy():
    current = _config()
    rows = []
    for index in range(30):
        # Engine A forecasts the actual upward move accurately.
        rows.append({"account_mode": "real", "symbol": "EURUSD", "timeframe": "5m",
            "horizon_candles": 1, "model": CAPACITY_ENGINE_IDS[0], "origin_close": 1.1,
            "forecast_close": 1.101, "actual_close": 1.102})
        # Engine B predicts down, but the realized price is flat. Flat outcomes
        # must not be counted as successful SELL direction calls.
        rows.append({"account_mode": "real", "symbol": "EURUSD", "timeframe": "5m",
            "horizon_candles": 1, "model": "granite_ttm_r2", "origin_close": 1.1,
            "forecast_close": 1.099, "actual_close": 1.1})
    _, suggestions = learning.suggest_engine_weights(rows, current, minimum_samples=30, account_mode="real")
    by_engine = {row["engine"]: row for row in suggestions}
    assert by_engine["granite_ttm_r2"]["mean_directional_accuracy_pct"] is None
    assert by_engine["granite_ttm_r2"]["directional_samples"] == 0
    assert by_engine["granite_ttm_r2"]["action"] == "hold_insufficient_comparable_forward_samples"



def test_flat_rows_do_not_satisfy_minimum_directional_sample_gate():
    current = _config()
    rows = []
    for model in (CAPACITY_ENGINE_IDS[0], "toto_2_4m"):
        for index in range(30):
            # Each engine has 30 resolved rows, but only one has direction.
            actual = 1.1 if index < 29 else 1.101
            forecast = 1.101 if model == CAPACITY_ENGINE_IDS[0] else 1.099
            rows.append({"account_mode": "demo", "symbol": "EURUSD", "timeframe": "5m",
                "horizon_candles": 1, "model": model, "origin_close": 1.1,
                "forecast_close": forecast, "actual_close": actual})

    proposed, suggestions = learning.suggest_engine_weights(
        rows, current, minimum_samples=30, account_mode="demo"
    )

    assert proposed == current
    by_engine = {row["engine"]: row for row in suggestions}
    for model in (CAPACITY_ENGINE_IDS[0], "toto_2_4m"):
        assert by_engine[model]["action"] == "hold_insufficient_comparable_forward_samples"
        assert by_engine[model]["directional_samples"] == 1
