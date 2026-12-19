"""Read-only inventory of the one research engine.

There is exactly one engine now. This route says which one, whether this deployment can
actually run it, and what it costs in memory. It is the honest successor to the old
model registry: no catalogue of components that are not installed, and no claim that an
engine is integrated merely because its name is known.
"""
from fastapi import APIRouter

import engine_runtime

router = APIRouter(tags=["engine"])


@router.get("/engine/inventory")
def engine_inventory_endpoint():
    """Report the single engine without loading weights or touching the broker."""
    state = engine_runtime.availability()
    return {
        "engine_id": state["engine_id"],
        "engine_count": 1,
        "ensemble": False,
        "available": state["available"],
        "missing": state["missing"],
        "peak_rss_mb": state["peak_rss_mb"],
        "required_headroom_mb": state["required_headroom_mb"],
        "memory_headroom_mb": engine_runtime.memory_headroom_mb(),
        "execution": "research_only_no_orders_sent",
        "note": ("The eight-engine ensemble and the six strategy families were removed on "
                 "2026-12-20; chronos_3_mini is the only engine."),
    }
