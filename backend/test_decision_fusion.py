import pytest

from decision_fusion import fuse_research_decisions
from engine_capacity import CAPACITY_ENGINE_IDS


def _engine(direction="BUY", complete=True, count=None, failures=None):
    source = {"instrument": "EURUSD", "timeframe": "5m", "candle_timestamp": 1700000000,
              "candle_count": 512, "config_revision": 3, "finished_at": "2026-12-14T18:00:00+00:00"}
    engine_ids = CAPACITY_ENGINE_IDS
    count = len(engine_ids) if count is None else count
    return {
        "complete": complete,
        "engines_expected": len(engine_ids),
        "engines_succeeded": count,
        "minimum_active_engines": len(engine_ids),
        "active_engine_ids": list(engine_ids),
        "engines": [{"engine_id": engine_id, "source": dict(source)} for engine_id in engine_ids[:count]],
        "source": source,
        "live_eligible": False,
        "execution": "research_only_no_orders_sent",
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


def test_fusion_emits_research_signal_only_when_every_capacity_engine_and_strategy_align():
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
    assert "eight_engine_batch_incomplete_or_invalid_inventory" in result["blockers"]


def test_fusion_rejects_duplicate_or_unapproved_engine_inventory():
    report = _engine()
    report["engines"][-2]["engine_id"] = report["engines"][-1]["engine_id"]
    result = fuse_research_decisions(report, _strategy())
    assert result["direction"] == "WAIT"
    assert result["engine_inventory_valid"] is False

    # A retired engine in the report is an invalid inventory, not a partial pass.
    retired = _engine()
    retired["engines"][-1]["engine_id"] = "sundial_base_128m"
    retired_result = fuse_research_decisions(retired, _strategy())
    assert retired_result["direction"] == "WAIT"
    assert retired_result["engine_inventory_valid"] is False


def test_fusion_waits_when_directions_disagree():
    result = fuse_research_decisions(_engine("BUY"), _strategy("SELL"))
    assert result["direction"] == "WAIT"
    assert "engine_strategy_direction_disagreement" in result["blockers"]


def test_fusion_waits_for_non_actionable_directions():
    cases = [
        ("WAIT", "BUY", "trend", "eight_engine_direction_not_actionable"),
        ("BUY", "WAIT", "trend", "strategy_direction_not_actionable"),
    ]
    for engine_direction, strategy_direction, regime, expected_blocker in cases:
        result = fuse_research_decisions(
            _engine(engine_direction), _strategy(strategy_direction, regime)
        )
        assert result["direction"] == "WAIT"
        assert result["live_eligible"] is False
        assert expected_blocker in result["blockers"]


def test_fusion_waits_for_unapproved_regimes():
    for regime in ("high_volatility", "transition", "unknown", "unclassified"):
        result = fuse_research_decisions(_engine(), _strategy("BUY", regime))
        assert result["direction"] == "WAIT"
        assert result["live_eligible"] is False
        assert "market_regime_not_approved_for_research_consensus" in result["blockers"]



def test_fusion_rejects_five_engine_subset_even_if_report_claims_complete():
    selected = ["chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini", "toto_2_22m"]
    report = {
        "complete": True, "engines_expected": 5, "engines_succeeded": 5,
        "minimum_active_engines": 5, "active_engine_ids": selected,
        "engines": [{"engine_id": engine_id, "source": dict(_engine()["source"])} for engine_id in selected],
        "source": _engine()["source"], "live_eligible": False,
        "execution": "research_only_no_orders_sent",
        "failures": [], "research_direction": "BUY",
    }
    result = fuse_research_decisions(report, _strategy())
    assert result["direction"] == "WAIT"
    assert result["engine_count"] == 5
    assert result["engine_inventory_valid"] is False
    assert "eight_engine_batch_incomplete_or_invalid_inventory" in result["blockers"]
    assert result["live_eligible"] is False


def test_fusion_rejects_engine_subset_below_configured_minimum():
    selected = ["chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini"]
    report = {
        "complete": False, "engines_expected": 4, "engines_succeeded": 0,
        "minimum_active_engines": 5, "active_engine_ids": selected,
        "engines": [], "source": _engine()["source"], "live_eligible": False,
        "execution": "research_only_no_orders_sent",
        "failures": [], "research_direction": "WAIT",
    }
    result = fuse_research_decisions(report, _strategy())
    assert result["direction"] == "WAIT"
    assert result["engine_inventory_valid"] is False


def test_fusion_rejects_missing_source_metadata_loudly():
    report = _engine()
    report.pop("source")
    with pytest.raises(ValueError, match="source_metadata_required"):
        fuse_research_decisions(report, _strategy())


def test_fusion_waits_when_one_engine_used_a_different_candle_window():
    report = _engine()
    report["engines"][3]["source"]["candle_timestamp"] += 300
    result = fuse_research_decisions(report, _strategy())
    assert result["direction"] == "WAIT"
    assert result["engine_inventory_valid"] is False


def test_fusion_rejects_non_research_only_engine_report():
    report = _engine()
    report["live_eligible"] = True
    with pytest.raises(ValueError, match="research_only"):
        fuse_research_decisions(report, _strategy())
