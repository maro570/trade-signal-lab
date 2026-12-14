import pytest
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
                   "timeframes": ["1m", "5m", "15m", "30m", "1h", "4h"],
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
