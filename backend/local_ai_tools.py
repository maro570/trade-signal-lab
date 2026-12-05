"""Strict allowlist of read-only tools exposed to the server-local AI assistant."""
from __future__ import annotations
from typing import Any
import ai_provider_router
import ai_supervisor
import engine_config_store
import strategy_config_store
from ai_advisors import provider_status
TOOL_DEFINITIONS = [
 {"type":"function","function":{"name":"get_system_overview","description":"Get supervisor counts and recent sanitized system events.","parameters":{"type":"object","properties":{},"additionalProperties":False}}},
 {"type":"function","function":{"name":"get_engine_configuration","description":"Read the eight engine configuration and revision.","parameters":{"type":"object","properties":{},"additionalProperties":False}}},
 {"type":"function","function":{"name":"get_strategy_configuration","description":"Read the six strategy configuration and revision.","parameters":{"type":"object","properties":{},"additionalProperties":False}}},
 {"type":"function","function":{"name":"get_demo_learning_summary","description":"Read Demo-only strategy metrics and evidence thresholds.","parameters":{"type":"object","properties":{},"additionalProperties":False}}},
 {"type":"function","function":{"name":"get_real_activity_summary","description":"Read sanitized Real activity for monitoring only; never use for learning.","parameters":{"type":"object","properties":{},"additionalProperties":False}}},
 {"type":"function","function":{"name":"get_ai_provider_health","description":"Read provider status and quota telemetry without secrets.","parameters":{"type":"object","properties":{},"additionalProperties":False}}},
]
def dispatch_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    if arguments not in (None, {}):
        return {"ok": False, "error": "tool_takes_no_arguments"}
    if name == "get_system_overview":
        return {"ok": True, "supervisor": ai_supervisor.status(), "recent_events": ai_supervisor.recent_events("system", 12)}
    if name == "get_engine_configuration":
        return {"ok": True, "configuration": engine_config_store.get_config(), "execution": "research_only", "write_permission": False}
    if name == "get_strategy_configuration":
        return {"ok": True, "configuration": strategy_config_store.get_config(), "execution": "research_only", "write_permission": False}
    if name == "get_demo_learning_summary":
        return {"ok": True, "account_mode": "demo", "strategies": ai_supervisor.list_strategies(),
                "strategy_families": ai_supervisor.strategy_family_metrics(), "real_account_data_used": False}
    if name == "get_real_activity_summary":
        return {"ok": True, "account_mode": "real", "events": ai_supervisor.recent_events("real", 20),
                "learning_enabled": False, "configuration_write_permission": False, "execution_permission": False}
    if name == "get_ai_provider_health":
        configured = provider_status()
        safe = {key: {"configured": bool(value.get("configured")), "model": value.get("model"),
                      "status": value.get("status", "configured_not_live_tested")} for key, value in configured.items()}
        return {"ok": True, "providers": safe, "router": ai_provider_router.status(), "secrets_exposed": False}
    return {"ok": False, "error": "tool_not_allowed"}
