from decision_fusion import fuse_research_decisions


def _engine(direction="BUY", complete=True, count=8, failures=None):
    return {
        "complete": complete,
        "engines_succeeded": count,
        "failures": failures or [],
        "research_direction": direction,
    }


def _strategy(direction="BUY", regime="trend"):
    return {
        "direction": direction,
        "market_regime": regime,
        "agreement_ratio": 0.8,
        "score": 5,
        "score_interpretation": "rule_confluence_points_not_probability",
    }


def test_fusion_emits_research_signal_only_when_all_eight_and_strategy_align():
    result = fuse_research_decisions(_engine(), _strategy())
    assert result["direction"] == "BUY"
    assert result["consensus_status"] == "aligned_research_signal"
    assert result["live_eligible"] is False
    assert result["execution"] == "research_only_no_orders_sent"
    assert result["blockers"] == []


def test_fusion_waits_when_engine_batch_is_incomplete():
    result = fuse_research_decisions(
        _engine(complete=False, count=7, failures=[{"engine_id": "tirex"}]),
        _strategy(),
    )
    assert result["direction"] == "WAIT"
    assert "eight_engine_batch_incomplete" in result["blockers"]


def test_fusion_waits_when_directions_disagree():
    result = fuse_research_decisions(_engine("BUY"), _strategy("SELL"))
    assert result["direction"] == "WAIT"
    assert "engine_strategy_direction_disagreement" in result["blockers"]


def test_fusion_waits_for_non_actionable_or_unapproved_regime():
    for engine_direction, strategy_direction, regime in [
        ("WAIT", "BUY", "trend"),
        ("BUY", "WAIT", "trend"),
        ("BUY", "BUY", "high_volatility"),
        ("BUY", "BUY", "transition"),
    ]:
        result = fuse_research_decisions(
            _engine(engine_direction), _strategy(strategy_direction, regime)
        )
        assert result["direction"] == "WAIT"
        assert result["live_eligible"] is False
