import main
import strategy_engine


def _request():
    rows = []
    for i in range(80):
        close = 1.1 + i * 0.0001
        rows.append(main.Candle(open=close - 0.00002, high=close + 0.00005,
                                low=close - 0.00005, close=close, volume=100))
    return main.AnalyzeRequest(symbol="EURUSD", timeframe="5m", mode="forex", candles=rows)


def _force_primary_buy(monkeypatch):
    monkeypatch.setattr(main, "ema", lambda values, period: [float(100 - period)] * len(values))
    monkeypatch.setattr(main, "rsi", lambda values: 60.0)
    monkeypatch.setattr(main, "macd", lambda values: (1.0, 0.0))
    monkeypatch.setattr(main, "bollinger", lambda values: (1.0, 1.0, 1.2))
    monkeypatch.setattr(main, "stochastic", lambda candles: 70.0)
    monkeypatch.setattr(main, "atr", lambda candles: 0.001)
    monkeypatch.setattr(main, "adx", lambda candles: 30.0)
    monkeypatch.setattr(main, "candle_patterns", lambda candles: ["bullish_pin_bar"])
    monkeypatch.setattr(main, "calculate_indicators", lambda candles: {})
    monkeypatch.setattr(main, "classify_regime", lambda candles: {"regime": "trend"})
    monkeypatch.setattr(main, "calculate_indicator_series",
                        lambda candles: {"rsi_14": [60.0] * len(candles)})
    monkeypatch.setattr(main, "detect_divergences",
                        lambda candles, values: {"type": "none", "bullish": False, "bearish": False})


def _strategy(direction):
    return {
        "direction": direction, "market_regime": "trend",
        "agreement_ratio": 0.8, "score": 5,
        "score_interpretation": "rule_confluence_points_not_probability",
        "strategy_signals": [{"strategy": name, "direction": direction if i == 0 else "WAIT",
                              "strength": 2 if i == 0 else 0, "reason": "test"}
                             for i, name in enumerate(strategy_engine.STRATEGIES)],
    }


def test_six_strategy_families_confirm_primary_analysis(monkeypatch):
    _force_primary_buy(monkeypatch)
    monkeypatch.setattr(strategy_engine, "evaluate_strategies", lambda candles, timeframe: _strategy("BUY"))
    result = main.analyze(_request())
    assert result.direction == "BUY"
    assert result.strategy_confirmation["status"] == "confirmed"
    assert len(result.strategy_confirmation["strategy_signals"]) == 6
    assert result.strategy_confirmation["live_eligible"] is False


def test_six_strategy_families_veto_conflicting_primary_signal(monkeypatch):
    _force_primary_buy(monkeypatch)
    monkeypatch.setattr(strategy_engine, "evaluate_strategies", lambda candles, timeframe: _strategy("SELL"))
    result = main.analyze(_request())
    assert result.direction == "WAIT"
    assert result.quality == "caution"
    assert result.strategy_confirmation["status"] == "vetoed"
    assert result.strategy_confirmation["primary_direction"] == "BUY"


def test_six_strategy_families_never_promote_primary_wait(monkeypatch):
    monkeypatch.setattr(main, "ema", lambda values, period: [1.0] * len(values))
    monkeypatch.setattr(main, "rsi", lambda values: 50.0)
    monkeypatch.setattr(main, "macd", lambda values: (0.0, 0.0))
    monkeypatch.setattr(main, "bollinger", lambda values: (2.0, 2.0, 3.0))
    monkeypatch.setattr(main, "stochastic", lambda candles: 50.0)
    monkeypatch.setattr(main, "atr", lambda candles: 0.001)
    monkeypatch.setattr(main, "adx", lambda candles: 10.0)
    monkeypatch.setattr(main, "candle_patterns", lambda candles: [])
    monkeypatch.setattr(main, "calculate_indicators", lambda candles: {})
    monkeypatch.setattr(main, "classify_regime", lambda candles: {"regime": "range"})
    monkeypatch.setattr(main, "calculate_indicator_series",
                        lambda candles: {"rsi_14": [50.0] * len(candles)})
    monkeypatch.setattr(main, "detect_divergences",
                        lambda candles, values: {"type": "none", "bullish": False, "bearish": False})
    monkeypatch.setattr(strategy_engine, "evaluate_strategies", lambda candles, timeframe: _strategy("BUY"))
    result = main.analyze(_request())
    assert result.direction == "WAIT"
    assert result.strategy_confirmation["status"] == "no_primary_signal"
