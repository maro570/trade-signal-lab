"""Honest, offline AI integration audit for Trade Signal Lab.

The audit inspects installed packages, optional model runtimes and configured
provider keys without exposing secrets, downloading checkpoints, or making calls.
"""
from __future__ import annotations
import importlib.util
from typing import Any

from ai_advisors import provider_status
from model_registry import model_registry
from model_runtime_diagnostics import model_runtime_status


def _available(package: str) -> bool:
    try:
        return importlib.util.find_spec(package) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def ai_integration_audit() -> dict[str, Any]:
    registry = model_registry(provider_status())
    runtime = model_runtime_status()
    runtime_by_id = {row["id"]: row for row in runtime["models"]}
    components = []
    for item in registry["components"]:
        row = {
            "id": item["id"], "name": item["name"], "category": item["category"],
            "integration_status": item["status"], "packages": item["packages"],
            "packages_available": item["package_available"],
            "endpoint": item.get("endpoint"), "license": item.get("license"),
            "notes": item.get("notes"),
        }
        if item["id"] in runtime_by_id:
            probe = runtime_by_id[item["id"]]
            row["runtime_preflight"] = {
                "packages": probe["packages"],
                "packages_ready": probe["packages_ready"],
                "weights_cache_hint": probe["weights_cache_hint"],
                "weights_verified": False,
                "inference_tested_here": False,
                "minimum_candles": probe["minimum_candles"],
                "device": probe["device"],
            }
        components.append(row)

    providers = provider_status()
    provider_rows = [{"id": key, **value,
                      "status": "configured_not_live_tested" if value.get("configured") else "not_configured"}
                     for key, value in providers.items()]
    return {
        "audit": "offline_capability_and_configuration_audit",
        "components": components,
        "providers": provider_rows,
        "counts": {
            "components": len(components),
            "integrated_or_adapted": sum(x["integration_status"].startswith(("integrated", "adapter_integrated")) for x in components),
            "catalog_only": sum(x["integration_status"] == "research_catalog_only" for x in components),
            "configured_ai_providers": sum(x.get("configured", False) for x in provider_rows),
            "foundation_models_with_verified_weights": 0,
            "foundation_models_inference_tested_by_this_audit": 0,
        },
        "limitations": [
            "This endpoint performs no network calls, package installation, model downloads, or inference.",
            "Package availability and a cache-folder hint do not prove checkpoint integrity or successful inference.",
            "API provider configuration does not prove valid credentials, quota, billing, or a successful live response.",
            "Research/catalog entries are not runtime integrations; model license terms must be checked per checkpoint.",
        ],
        "execution": "research_only_no_broker_orders",
        "secrets_exposed": False,
    }
