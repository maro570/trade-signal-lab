"""Fail-closed fusion of the eight-model forecast and six-strategy research layers.

This module produces a research consensus only. Agreement is not a calibrated
probability, does not establish profitability, and can never authorize orders.
"""
from __future__ import annotations

from typing import Any


DIRECTIONS = {"BUY", "SELL"}
APPROVED_ENGINE_IDS = {
    "chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini",
    "toto_2_22m", "toto_2_4m", "tirex", "sundial_base_128m",
}
APPROVED_REGIMES = {"trend", "range"}


def fuse_research_decisions(engine_report: dict[str, Any],
                            strategy_report: dict[str, Any]) -> dict[str, Any]:
    """Require eight distinct approved engines and matching strategy direction."""
    engine_rows = engine_report.get("engines")
    reported_ids = (
        [row.get("engine_id") for row in engine_rows if isinstance(row, dict)]
        if isinstance(engine_rows, list) else []
    )
    engine_inventory_valid = (
        isinstance(engine_rows, list)
        and engine_report.get("engines_expected") == 8
        and len(engine_rows) == 8
        and len(reported_ids) == 8
        and all(isinstance(engine_id, str) for engine_id in reported_ids)
        and set(reported_ids) == APPROVED_ENGINE_IDS
        and len(set(reported_ids)) == 8
    )
    engine_complete = (
        engine_report.get("complete") is True
        and engine_report.get("engines_succeeded") == 8
        and not engine_report.get("failures")
        and engine_inventory_valid
    )
    engine_direction = str(engine_report.get("research_direction", "WAIT")).upper()
    strategy_direction = str(strategy_report.get("direction", "WAIT")).upper()
    regime = str(strategy_report.get("market_regime", "unknown")).lower()

    blockers: list[str] = []
    if not engine_complete:
        blockers.append("eight_engine_batch_incomplete_or_invalid_inventory")
    if engine_direction not in DIRECTIONS:
        blockers.append("eight_engine_direction_not_actionable")
    if strategy_direction not in DIRECTIONS:
        blockers.append("strategy_direction_not_actionable")
    if engine_direction != strategy_direction:
        blockers.append("engine_strategy_direction_disagreement")
    if regime not in APPROVED_REGIMES:
        blockers.append("market_regime_not_approved_for_research_consensus")

    consensus = (
        engine_direction
        if not blockers and engine_direction == strategy_direction
        else "WAIT"
    )
    return {
        "direction": consensus,
        "consensus_status": "aligned_research_signal" if consensus in DIRECTIONS else "blocked_wait",
        "engine_direction": engine_direction,
        "strategy_direction": strategy_direction,
        "engine_batch_complete": engine_complete,
        "engine_count": engine_report.get("engines_succeeded", 0),
        "engine_inventory_valid": engine_inventory_valid,
        "strategy_market_regime": regime,
        "strategy_agreement_ratio": strategy_report.get("agreement_ratio"),
        "strategy_score": strategy_report.get("score"),
        "strategy_score_interpretation": strategy_report.get(
            "score_interpretation", "rule_confluence_points_not_probability"
        ),
        "blockers": blockers,
        "live_eligible": False,
        "execution": "research_only_no_orders_sent",
        "warning": (
            "Aligned model and strategy directions are research evidence only; "
            "they are not calibrated probabilities or proof of profitability."
        ),
    }
