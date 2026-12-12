"""Read-only central AI control plane for the eight engines and six strategies.

It composes existing read-only evidence tools and existing approval workflows.
It never initializes configuration stores, applies settings, or sends broker orders.
"""
from __future__ import annotations

from typing import Any

import engine_config_store
import strategy_config_store


def status() -> dict[str, Any]:
    # Reuse the sanitized read-only snapshots: config GET helpers initialize
    # missing SQLite stores, so do not call their mutating get_config methods here.
    import local_ai_tools

    engines = local_ai_tools._config_snapshot(
        engine_config_store._path(), "engine_config", engine_config_store._defaults()
    )
    strategies = local_ai_tools._config_snapshot(
        strategy_config_store._path(), "strategy_config", strategy_config_store._defaults()
    )
    learning = local_ai_tools.dispatch_tool("get_learning_control_status", {})
    if not learning.get("ok"):
        learning = {"ok": False, "evidence_blockers": ["learning_control_status_unavailable"]}

    engine_rows = engines.get("engines", {}) if isinstance(engines, dict) else {}
    strategy_rows = strategies.get("strategies", {}) if isinstance(strategies, dict) else {}
    return {
        "controller": "central_ai_supervisor",
        "status": "active_read_only_coordinator" if learning.get("ok") else "degraded_read_only",
        "engine_count": len(engine_config_store.ENGINE_IDS),
        "strategy_count": len(strategy_config_store.STRATEGY_IDS),
        "engines": {
            "revision": engines.get("revision") if isinstance(engines, dict) else None,
            "configuration": engines,
            "all_required_enabled": (
                len(engine_rows) == len(engine_config_store.ENGINE_IDS)
                and all(isinstance(row, dict) and row.get("enabled") is True
                        for row in engine_rows.values())
            ),
        },
        "strategies": {
            "revision": strategies.get("revision") if isinstance(strategies, dict) else None,
            "configuration": strategies,
            "configured_strategy_count": len(strategy_rows),
        },
        "demo_learning": learning.get("demo_learning", {}),
        "forward_engine_evidence": learning.get("forward_engine_evidence", {}),
        "pending_proposals": learning.get("pending_proposals", []),
        "pending_approval_count": learning.get("pending_approval_count", 0),
        "evidence_blockers": learning.get("evidence_blockers", []),
        "learning_policy": "closed_cost_inclusive_demo_only",
        "real_data_used_for_learning": False,
        "automatic_configuration_changes": False,
        "broker_execution": False,
        "real_trading_enabled": False,
        "read_only": True,
    }
