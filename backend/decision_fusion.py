"""Fail-closed fusion of the eight-model forecast and six-strategy research layers.

This module produces a research consensus only. Agreement is not a calibrated
probability, does not establish profitability, and can never authorize orders.
"""
from __future__ import annotations

from typing import Any
from timeframe_catalog import TIMEFRAMES
from engine_capacity import CAPACITY_ENGINE_IDS


DIRECTIONS = {"BUY", "SELL"}
APPROVED_ENGINE_IDS = {
    "chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini",
    "toto_2_22m", "toto_2_4m", "tirex", "flowstate_r1",
}
APPROVED_REGIMES = {"trend", "range"}


def fuse_research_decisions(engine_report: dict[str, Any],
                            strategy_report: dict[str, Any]) -> dict[str, Any]:
    """Require all eight distinct approved engines and matching strategy direction."""
    source = engine_report.get("source")
    if not isinstance(source, dict):
        raise ValueError("eight_engine_source_metadata_required")
    required_source = ("instrument", "timeframe", "candle_timestamp", "candle_count", "config_revision", "finished_at")
    if any(key not in source for key in required_source):
        raise ValueError("eight_engine_source_metadata_incomplete")
    if (not isinstance(source.get("instrument"), str) or not source["instrument"]
            or source.get("timeframe") not in TIMEFRAMES
            or not isinstance(source.get("candle_timestamp"), int) or source["candle_timestamp"] <= 0
            or source.get("candle_count") != 512
            or not isinstance(source.get("config_revision"), int)
            or not isinstance(source.get("finished_at"), str) or not source["finished_at"]):
        raise ValueError("eight_engine_source_metadata_invalid")
    if engine_report.get("live_eligible") is not False or engine_report.get("execution") != "research_only_no_orders_sent":
        raise ValueError("eight_engine_report_must_be_research_only")
    engine_rows = engine_report.get("engines")
    reported_ids = (
        [row.get("engine_id") for row in engine_rows if isinstance(row, dict)]
        if isinstance(engine_rows, list) else []
    )
    row_sources_valid = isinstance(engine_rows, list) and all(
        isinstance(row, dict) and row.get("source") == source for row in engine_rows
    )
    expected_count = engine_report.get("engines_expected")
    active_ids = engine_report.get("active_engine_ids", reported_ids)
    minimum_active = engine_report.get("minimum_active_engines", len(CAPACITY_ENGINE_IDS))
    engine_inventory_valid = (
        isinstance(engine_rows, list)
        and isinstance(expected_count, int) and not isinstance(expected_count, bool)
        and isinstance(minimum_active, int) and not isinstance(minimum_active, bool)
        and minimum_active == len(CAPACITY_ENGINE_IDS)
        and expected_count == len(CAPACITY_ENGINE_IDS)
        and len(engine_rows) == len(CAPACITY_ENGINE_IDS)
        and len(reported_ids) == len(CAPACITY_ENGINE_IDS)
        and isinstance(active_ids, list) and len(active_ids) == len(CAPACITY_ENGINE_IDS)
        and all(isinstance(engine_id, str) for engine_id in active_ids)
        and all(isinstance(engine_id, str) for engine_id in reported_ids)
        and set(reported_ids) == set(CAPACITY_ENGINE_IDS)
        and set(active_ids) == set(CAPACITY_ENGINE_IDS)
        and row_sources_valid
    )
    engine_complete = (
        engine_report.get("complete") is True
        and engine_report.get("engines_succeeded") == expected_count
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
        "source": dict(source),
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


def build_signal_candidate(consensus: dict[str, Any], *, instrument: str,
                           timeframe: str, candle_timestamp: int,
                           reference_price: float,
                           engine_median_return_pct: Any,
                           strategy_atr: Any,
                           strategy_votes: Any,
                           strategy_signals: Any) -> dict[str, Any]:
    """Build a deterministic, non-executable signal record from an aligned live pass.

    This deliberately does not calculate position size, stop/target, risk approval,
    broker payloads, or an execution authorization.
    """
    import hashlib
    import math
    import re

    direction = str(consensus.get("direction", "WAIT")).upper()
    if direction not in DIRECTIONS or consensus.get("live_eligible") is not False:
        raise ValueError("candidate_requires_aligned_non_executable_consensus")
    if not isinstance(instrument, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,11}", instrument):
        raise ValueError("invalid_candidate_instrument")
    if timeframe not in TIMEFRAMES:
        raise ValueError("invalid_candidate_timeframe")
    if not isinstance(candle_timestamp, int) or candle_timestamp <= 0:
        raise ValueError("invalid_candidate_candle_timestamp")
    price = float(reference_price)
    atr = float(strategy_atr)
    median = float(engine_median_return_pct)
    if not all(math.isfinite(value) and value > 0 for value in (price, atr)):
        raise ValueError("invalid_candidate_market_values")
    if not math.isfinite(median):
        raise ValueError("invalid_candidate_engine_consensus")
    if not isinstance(strategy_votes, dict) or not isinstance(strategy_signals, list):
        raise ValueError("invalid_candidate_strategy_evidence")
    identity = "|".join((instrument.upper(), timeframe, str(candle_timestamp),
                         direction, format(price, ".12g"), format(median, ".8g")))
    candidate_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
    return {
        "candidate_id": candidate_id,
        "instrument": instrument.upper(),
        "timeframe": timeframe,
        "candle_timestamp": candle_timestamp,
        "direction": direction,
        "reference_price": price,
        "engine_median_return_pct": median,
        "strategy_atr": atr,
        "strategy_votes": {
            "BUY": int(strategy_votes.get("BUY", 0)),
            "SELL": int(strategy_votes.get("SELL", 0)),
        },
        "strategy_signals": [
            {
                "strategy": str(row.get("strategy", "")),
                "direction": str(row.get("direction", "WAIT")),
                "strength": int(row.get("strength", 0)),
            }
            for row in strategy_signals if isinstance(row, dict)
        ],
        "strategy_agreement_ratio": consensus.get("strategy_agreement_ratio"),
        "strategy_score": consensus.get("strategy_score"),
        "status": "signal_only_not_an_order",
        "risk_gate": "deferred",
        "broker_execution": "deferred",
        "orders_sent": False,
    }
