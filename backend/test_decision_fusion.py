"""The decision policy is one engine: its direction, filtered by market regime.

These tests pin the two things that matter after the eight-engine ensemble and the six
strategy families were removed on 2026-12-20. One complete chronos_3_mini pass decides the
direction, and anything else - a foreign engine id, two rows, an incomplete run - is
refused rather than quietly degraded into WAIT with a plausible reason.
"""
import math

import pytest

import decision_fusion as fusion


def _report(**overrides):
    row = {"engine_id": "chronos_3_mini", "return_pct": 0.12,
           "forecast_close": [1.1, 1.11, 1.12]}
    report = {
        "engine_id": "chronos_3_mini",
        "engine_count": 1,
        "engines_expected": 1,
        "engines_succeeded": 1,
        "active_engine_ids": ["chronos_3_mini"],
        "complete": True,
        "engines": [row],
        "failures": [],
        "median_return_pct": 0.12,
        "research_direction": "BUY",
        "live_eligible": False,
        "execution": "research_only_no_orders_sent",
    }
    report.update(overrides)
    return report


def _context(regime="trend"):
    return {"market_regime": regime, "atr": 0.0012, "atr_pct": 0.001, "reference_price": 1.1}


def test_a_complete_single_engine_pass_carries_its_direction():
    result = fusion.fuse_research_decisions(_report(), _context("trend"))
    assert result["direction"] == "BUY"
    assert result["engine_id"] == "chronos_3_mini"
    assert result["engine_count"] == 1
    assert result["blockers"] == []
    assert result["live_eligible"] is False
    assert result["execution"] == "research_only_no_orders_sent"


def test_a_foreign_engine_is_refused_not_degraded():
    report = _report(active_engine_ids=["chronos_2"])
    result = fusion.fuse_research_decisions(report, _context())
    assert result["direction"] == "WAIT"
    assert "single_engine_inventory_mismatch" in result["blockers"]


def test_an_unapproved_engine_row_is_refused():
    row = {"engine_id": "kronos_mini", "return_pct": 0.2}
    report = _report(engines=[row], active_engine_ids=["kronos_mini"])
    result = fusion.fuse_research_decisions(report, _context())
    assert result["direction"] == "WAIT"
    assert "unapproved_engine_in_single_engine_report" in result["blockers"]


def test_two_engine_rows_are_refused():
    rows = [{"engine_id": "chronos_3_mini"}, {"engine_id": "chronos_3_mini"}]
    report = _report(engines=rows, engine_count=2, engines_succeeded=2,
                     active_engine_ids=["chronos_3_mini"])
    result = fusion.fuse_research_decisions(report, _context())
    assert result["direction"] == "WAIT"
    assert "single_engine_report_requires_exactly_one_engine_row" in result["blockers"]


def test_an_incomplete_run_is_refused():
    report = _report(complete=False, engines_succeeded=0, engines=[],
                     active_engine_ids=["chronos_3_mini"])
    result = fusion.fuse_research_decisions(report, _context())
    assert result["direction"] == "WAIT"
    assert result["blockers"]


def test_a_report_that_claims_execution_authority_is_refused():
    report = _report(live_eligible=True)
    result = fusion.fuse_research_decisions(report, _context())
    assert result["direction"] == "WAIT"
    assert "engine_report_must_be_research_only" in result["blockers"]


def test_a_flat_forecast_is_not_actionable():
    report = _report(research_direction="WAIT", median_return_pct=0.0)
    result = fusion.fuse_research_decisions(report, _context())
    assert result["direction"] == "WAIT"
    assert "engine_direction_not_actionable" in result["blockers"]


def test_an_unapproved_regime_blocks_the_direction():
    result = fusion.fuse_research_decisions(_report(), _context("transition"))
    assert result["direction"] == "WAIT"
    assert any(b.startswith("market_regime_not_approved_for_research_consensus")
               for b in result["blockers"]), result["blockers"]
    assert result["blockers"][0].endswith(":transition"), "the regime must travel with the blocker"


def test_there_is_no_dispersion_veto_left_to_pass_silently():
    result = fusion.fuse_research_decisions(_report(), _context())
    assert "return_dispersion_pct" not in result
    assert "maximum_dispersion_pct" not in result


def _candles(closes):
    return [{"timestamp": 1_700_000_000 + index * 300, "open": close,
             "high": close * 1.001, "low": close * 0.999, "close": close}
            for index, close in enumerate(closes)]


def test_classify_market_reads_a_trend_from_rising_candles():
    candles = _candles([1.0 + index * 0.002 for index in range(80)])
    context = fusion.classify_market(candles)
    assert context["market_regime"] == "trend"
    assert context["atr"] > 0
    assert context["reference_price"] == pytest.approx(candles[-1]["close"])


def test_classify_market_refuses_a_window_too_short_to_judge():
    with pytest.raises(ValueError):
        fusion.classify_market(_candles([1.0] * 30))


def test_the_candidate_records_the_engine_that_produced_it():
    consensus = fusion.fuse_research_decisions(_report(), _context())
    candidate = fusion.build_signal_candidate(
        consensus, instrument="EURUSD", timeframe="5m", candle_timestamp=1_700_000_000,
        reference_price=1.1, engine_return_pct=0.12, atr=0.0012)
    assert candidate["direction"] == "BUY"
    assert candidate["engine_id"] == "chronos_3_mini"
    assert candidate["engine_count"] == 1
    assert candidate["status"] == "signal_only_not_an_order"
    assert candidate["orders_sent"] is False


def test_a_candidate_cannot_be_built_from_a_blocked_consensus():
    consensus = fusion.fuse_research_decisions(_report(), _context("transition"))
    with pytest.raises(ValueError):
        fusion.build_signal_candidate(
            consensus, instrument="EURUSD", timeframe="5m", candle_timestamp=1_700_000_000,
            reference_price=1.1, engine_return_pct=0.12, atr=0.0012)


def test_a_non_finite_forecast_cannot_become_a_candidate():
    consensus = fusion.fuse_research_decisions(_report(), _context())
    with pytest.raises(ValueError):
        fusion.build_signal_candidate(
            consensus, instrument="EURUSD", timeframe="5m", candle_timestamp=1_700_000_000,
            reference_price=1.1, engine_return_pct=math.inf, atr=0.0012)
