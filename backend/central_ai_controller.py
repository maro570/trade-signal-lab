"""Central AI control layer for the eight research engines and six strategies.

This layer coordinates evidence and proposes versioned changes; it never edits
configuration itself and never sends broker orders. Only cost-inclusive closed
Demo evidence is eligible for learning.
"""
from __future__ import annotations

from typing import Any

import ai_supervisor
import engine_config_store
import learning_approval_store
import strategy_config_store


def status() -> dict[str, Any]:
    engines = engine_config_store.get_config()
    strategies = strategy_config_store.get_config()
    strategy_evidence = ai_supervisor.strategy_family_metrics()
    parameter_suggestions = ai_supervisor.strategy_strength_parameter_suggestions(strategies)
    import forecast_monitor
    from engine_weight_learning import suggest_engine_weights
    forward_report = forecast_monitor.performance_report(limit=5000, minimum_samples=30, account_mode="demo")
    _, engine_suggestions = suggest_engine_weights(
        forward_report.get("records", []), engines, minimum_samples=30, account_mode="demo"
    )
    pending = learning_approval_store.list_proposals(limit=20)
    return {
        "controller": "central_ai_supervisor",
        "status": "active_read_only_coordinator",
        "engine_count": len(engine_config_store.ENGINE_IDS),
        "strategy_count": len(strategy_config_store.STRATEGY_IDS),
        "engines": {"revision": engines["revision"], "configuration": engines,
                    "all_required_enabled": all(x["enabled"] for x in engines["engines"].values())},
        "strategies": {"revision": strategies["revision"], "configuration": strategies},
        "demo_strategy_evidence": strategy_evidence,
        "strategy_parameter_suggestions": parameter_suggestions,
        "forward_engine_evidence": forward_report.get("metrics", {}),
        "engine_weight_suggestions": engine_suggestions,
        "pending_approval_count": len(pending),
        "pending_proposal_ids": [x["proposal_id"] for x in pending],
        "learning_policy": "closed_cost_inclusive_demo_only",
        "real_data_used_for_learning": False,
        "automatic_configuration_changes": False,
        "broker_execution": False,
        "real_trading_enabled": False,
    }

