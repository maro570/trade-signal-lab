import engine_weight_learning as learning


def _config():
    return {"global": {"minimum_active_engines": 5, "maximum_dispersion_pct": 2.0},
            "engines": {key: {"enabled": True, "weight": 1.0, "timeframes": ["5m"]}
                        for key in learning.ENGINE_IDS}}


def test_no_engine_weight_changes_without_comparable_forward_evidence():
    current = _config()
    proposed, suggestions = learning.suggest_engine_weights([], current)
    assert proposed == current
    assert len(suggestions) == 8
    assert all(item["action"] == "hold_insufficient_comparable_forward_samples" for item in suggestions)


def test_engine_weight_suggestions_require_same_market_timeframe_horizon_and_minimum_samples():
    current = _config()
    rows = []
    for model in ("chronos_2", "toto_2_4m"):
        for i in range(30):
            origin = 1.0
            # Chronos is materially closer; Toto has poor sMAPE and directional accuracy.
            forecast = 1.001 if model == "chronos_2" else 0.99
            actual = 1.002
            rows.append({"model": model, "symbol": "EURUSD", "timeframe": "5m",
                         "horizon_candles": 3, "origin_close": origin,
                         "forecast_close": forecast, "actual_close": actual})
    proposed, suggestions = learning.suggest_engine_weights(rows, current)
    by_id = {item["engine"]: item for item in suggestions}
    assert by_id["chronos_2"]["action"] == "suggest_small_increase"
    assert by_id["toto_2_4m"]["action"] == "suggest_small_decrease"
    assert proposed["engines"]["chronos_2"]["weight"] == 1.05
    assert proposed["engines"]["toto_2_4m"]["weight"] == 0.95


def test_different_timeframes_are_not_compared():
    current = _config()
    rows = []
    for model, timeframe in (("chronos_2", "5m"), ("toto_2_4m", "15m")):
        for i in range(30):
            rows.append({"model": model, "symbol": "EURUSD", "timeframe": timeframe,
                         "horizon_candles": 3, "origin_close": 1.0,
                         "forecast_close": 1.001, "actual_close": 1.002})
    proposed, suggestions = learning.suggest_engine_weights(rows, current)
    assert proposed == current
    assert all(item["action"] == "hold_insufficient_comparable_forward_samples" for item in suggestions)
