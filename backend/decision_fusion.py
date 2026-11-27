"""Fail-closed fusion of the eight-model forecast and six-strategy research layers.

This module produces a research consensus only. Agreement is not a calibrated
probability, does not establish profitability, and can never authorize orders.
"""
from __future__ import annotations

from typing import Any


DIRECTIONS = {"BUY", "SELL"}


def fuse_research_decisions(engine_report: dict[str, Any],
                            strategy_report: dict[str, Any]) -> dict[str, Any]:
    """Require a complete eight-engine batch and matching strategy direction."""
    engine_complete = (
        engine_report.get("complete") is True
        and engine_report.get("engines_succeeded") == 8
        and not engine_report.get("failures")
    )
    engine_direction = str(engine_report.get("research_direction", "WAIT")).upper()
    strategy_direction = str(strategy_report.get("direction", "WAIT")).upper()
    regime = str(strategy_report.get("market_regime", "unknown")).lower()

    blockers: list[str] = []
    if not engine_complete:
        blockers.append("eight_engine_batch_incomplete")
    if engine_direction not in DIRECTIONS:
        blockers.append("eight_engine_direction_not_actionable")
    if strategy_direction not in DIRECTIONS:
        blockers.append("strategy_direction_not_actionable")
    if engine_direction != strategy_direction:
        blockers.append("engine_strategy_direction_disagreement")
    if regime in {"high_volatility", "transition", "unknown"}:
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
