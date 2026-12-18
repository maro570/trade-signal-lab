import pytest

@pytest.fixture(autouse=True)
def _every_strategy_for_logic_tests(monkeypatch):
    """Each test here exercises one strategy's own logic, so the live set is opened to all
    six. What the live set allows is tested in test_strategy_set."""
    monkeypatch.setenv("LIVE_AUTO_STRATEGY_SET", "legacy")
from strategy_engine import evaluate_strategies


def candles(values):
    return [{"open": v - 0.0001, "high": v + 0.0005,
             "low": v - 0.0005, "close": v} for v in values]


def test_strategy_engine_returns_all_six_strategy_families():
    values = [1.1 + i * 0.0001 for i in range(80)]
    result = evaluate_strategies(candles(values), "5m")
    names = {x["strategy"] for x in result["strategy_signals"]}
    assert len(names) == 6
    assert result["family_vote_count"] == 6
    assert len(result["family_votes"]) == 6
    assert len({item["family"] for item in result["strategy_signals"]}) == 6
    assert result["votes"] == {
        side: round(sum(vote["weighted_strength"] for vote in result["family_votes"].values()
                        if vote["direction"] == side), 6)
        for side in ("BUY", "SELL")
    }
    assert result["execution"] == "research_only"
    assert result["live_eligible"] is False
    assert result["requires_eight_engine_validation"] is True


def test_strategy_engine_is_fail_closed_on_insufficient_or_invalid_data():
    with pytest.raises(ValueError, match="insufficient"):
        evaluate_strategies(candles([1.1] * 40), "1m")
    broken = candles([1.1] * 70)
    broken[-1]["low"] = 2.0
    with pytest.raises(ValueError, match="geometry"):
        evaluate_strategies(broken, "1m")


def test_strategy_engine_rejects_unknown_timeframe():
    with pytest.raises(ValueError, match="timeframe"):
        evaluate_strategies(candles([1.1 + i * 0.0001 for i in range(80)]), "D1")


def test_strategy_engine_never_labels_rule_score_as_probability():
    result = evaluate_strategies(candles([1.1 + i * 0.0001 for i in range(80)]), "1m")
    assert result["score_interpretation"] == "rule_confluence_points_not_probability"

def test_strategy_research_endpoint_is_analysis_only():
    from fastapi.testclient import TestClient
    import main
    values = [1.1 + i * 0.0001 for i in range(80)]
    response = TestClient(main.app).post("/research/strategy-ensemble", json={
        "symbol": "EURUSD", "timeframe": "5m", "mode": "forex",
        "candles": candles(values)
    })
    assert response.status_code == 200
    body = response.json()
    assert body["execution"] == "analysis_only"
    assert body["research"]["execution"] == "research_only"
    assert body["research"]["live_eligible"] is False


def test_strategy_engine_rejects_non_positive_prices():
    broken = candles([1.1 + i * 0.0001 for i in range(80)])
    broken[10]["low"] = -0.1
    with pytest.raises(ValueError, match="non_positive"):
        evaluate_strategies(broken, "5m")


def test_each_strategy_family_contributes_at_most_one_vote():
    values = [1.1 + i * 0.0001 for i in range(80)]
    result = evaluate_strategies(candles(values), "5m")
    family_names = [item["family"] for item in result["strategy_signals"]]
    assert len(family_names) == len(set(family_names)) == 6
    assert set(result["family_votes"]) == set(family_names)


def test_disabled_strategy_keeps_its_family_visible_without_voting():
    values = [1.1 + i * 0.0001 for i in range(80)]
    config = {
        "global": {"minimum_agreement": 0.0, "minimum_weighted_score": 0.0},
        "strategies": {
            name: {"enabled": name != "macd_roc_momentum", "weight": 1.0,
                   "markets": ["forex"], "regimes": ["trend", "range", "transition"],
                   "timeframes": ["1m", "5m", "15m", "1h"],
                   "minimum_strength": 1}
            for name in (
                "ema_directional_efficiency_trend", "donchian_atr_breakout",
                "bollinger_rsi_mean_reversion", "macd_roc_momentum",
                "volatility_expansion", "liquidity_sweep_reversal",
            )
        },
    }
    result = evaluate_strategies(candles(values), "5m", config=config)
    disabled = next(item for item in result["strategy_signals"]
                    if item["strategy"] == "macd_roc_momentum")
    assert disabled["enabled"] is False
    assert result["family_votes"][disabled["family"]] == {
        "direction": "WAIT", "weighted_strength": 0.0
    }
    assert result["family_vote_count"] == 6


def _bar(open_price, high, low, close):
    return {"open": open_price, "high": high, "low": low, "close": close}


def _quiet_then(wide_bar):
    """Seventy flat bars, then one bar whose shape is the thing under test."""
    return [_bar(1.1, 1.1005, 1.0995, 1.1) for _ in range(70)] + [wide_bar]


def _signal(result, name):
    return next(item for item in result["strategy_signals"] if item["strategy"] == name)


def test_volatility_expansion_votes_without_a_channel_breakout():
    """It used to reuse the Donchian result, so it could only echo channel_breakout.

    This bar expands its range well above the recent mean and closes at its high while
    staying inside the prior 20-candle channel, so the expansion family has a setup and
    the breakout family does not.
    """
    wide = _bar(1.0986, 1.1002, 1.0985, 1.0999)
    result = evaluate_strategies(_quiet_then(wide), "5m")
    assert result["market_regime"] == "range"
    assert _signal(result, "donchian_atr_breakout")["direction"] == "WAIT"
    expansion = _signal(result, "volatility_expansion")
    assert expansion["direction"] == "BUY"
    assert expansion["weighted_strength"] == 2.0


def test_volatility_expansion_can_oppose_the_breakout_family():
    """The two families are independent votes now, so they can disagree.

    The bar closes above the prior 20-candle channel, which the breakout family reads as
    a BUY, and closes in the bottom quarter of its own range, which the expansion family
    reads as a SELL. Before the split the expansion family could only repeat the breakout.
    """
    rising = [_bar(1.150 + i * 0.001, 1.1505 + i * 0.001, 1.1495 + i * 0.001,
                   1.150 + i * 0.001) for i in range(70)]
    result = evaluate_strategies(rising + [_bar(1.2205, 1.2230, 1.2190, 1.2199)], "5m")
    assert result["market_regime"] == "trend"
    assert _signal(result, "donchian_atr_breakout")["direction"] == "BUY"
    assert _signal(result, "volatility_expansion")["direction"] == "SELL"


def test_volatility_expansion_needs_a_decisive_close():
    """An expansion candle that closes mid-range says nothing about direction."""
    wide = _bar(1.0986, 1.1002, 1.0985, 1.09935)
    result = evaluate_strategies(_quiet_then(wide), "5m")
    assert _signal(result, "volatility_expansion")["direction"] == "WAIT"


def test_volatility_expansion_needs_an_expansion():
    result = evaluate_strategies(_quiet_then(_bar(1.1, 1.1005, 1.0995, 1.1)), "5m")
    assert _signal(result, "volatility_expansion")["direction"] == "WAIT"
