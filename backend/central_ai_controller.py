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
        "pending_approval_count": len(pending),
        "pending_proposal_ids": [x["proposal_id"] for x in pending],
        "learning_policy": "closed_cost_inclusive_demo_only",
        "real_data_used_for_learning": False,
        "automatic_configuration_changes": False,
        "broker_execution": False,
        "real_trading_enabled": False,
    }


def create_demo_proposal() -> dict[str, Any]:
    """Create a proposal only when existing Demo evidence qualifies; never apply it."""
    engines = engine_config_store.get_config()
    strategies = strategy_config_store.get_config()
    if learning_approval_store.has_recent_proposal(
        strategies["revision"], engines["revision"]
    ):
        return {"created": False, "reason": "pending_or_recent_proposal_exists",
                "broker_execution": False}
    suggestions = ai_supervisor.strategy_strength_parameter_suggestions(strategies)
    qualified = [x for x in suggestions
                 if x.get("action") == "suggest_minimum_strength_increase"
                 and int(x.get("suggested_minimum_strength", 0))
                 > int(x.get("current_minimum_strength", 0))]
    if not qualified:
        return {"created": False, "reason": "demo_evidence_does_not_qualify",
                "strategy_suggestions": suggestions, "account_mode": "demo",
                "real_data_used": False, "broker_execution": False}
    candidate = {"global": strategies["global"],
                 "strategies": {k: dict(v) for k, v in strategies["strategies"].items()}}
    for item in qualified:
        candidate["strategies"][item["strategy_key"]]["minimum_strength"] = int(
            item["suggested_minimum_strength"]
        )
    proposal = learning_approval_store.create_proposal(
        strategy_revision=int(strategies["revision"]),
        engine_revision=int(engines["revision"]),
        strategy_config=candidate,
        engine_config={"global": engines["global"], "engines": engines["engines"]},
        evidence={
            "account_mode": "demo",
            "real_data_used": False,
            "source": "cost_inclusive_closed_demo_trade_outcomes",
            "strategy_parameter_suggestions": suggestions,
            "engine_suggestions": [],
            "engine_policy": "retain_all_eight_enabled_until_sufficient_forward_accuracy_evidence",
        },
    )
    return {"created": True, "proposal_id": proposal["proposal_id"],
            "status": proposal["status"], "qualified_strategy_count": len(qualified),
            "approval_required": True, "configuration_applied": False,
            "broker_execution": False, "real_trading_enabled": False}
