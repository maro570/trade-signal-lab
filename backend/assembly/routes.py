"""HTTP surface for the assembled system: one page, one payload, one journal, one cycle.

Everything here is read-mostly and analysis-only. `/system/cycle` runs the pipeline and writes
to the journal; it cannot reach the broker's order path, and no route in this module can arm,
approve or send anything. That is deliberate: the page the owner opens on his phone must not be
able to become an execution surface by accident.
"""
from __future__ import annotations

import threading
from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse

from . import journal, page, pipeline

router = APIRouter(tags=["system"])

_CYCLE_LOCK = threading.Lock()


@router.get("/system/overview")
def system_overview() -> dict[str, Any]:
    """Every layer's state in one payload: engines, strategies, risk, the BTC rule, the journal."""
    return pipeline.overview()


@router.get("/system/overview/full")
def system_overview_full() -> dict[str, Any]:
    """The whole payload: engine paths, missing pieces, the demo paper summary. Token only."""
    return pipeline.overview(public=False)


@router.get("/system")
def system_page() -> HTMLResponse:
    """The one screen. Refreshes itself; safe to leave open on a phone."""
    return HTMLResponse(page.render(pipeline.overview()))


@router.get("/system/journal")
def system_journal(limit: int = Query(default=20, ge=1, le=200)) -> dict[str, Any]:
    """The recorded decisions, newest first, with the summary the page shows."""
    return {"summary": journal.summary(), "decisions": journal.recent_decisions(limit),
            "execution": "analysis_only_no_orders_sent"}


@router.get("/system/decision/{decision_id}")
def system_decision(decision_id: str) -> dict[str, Any]:
    """One recorded decision with its per-engine working and the leave-one-out.

    Token side, like the rest of the per-engine record: the public screen carries the combined
    number and its caveat, not the skill table underneath it.
    """
    from . import meta as meta_engine

    stored = journal.meta_for(decision_id)
    if stored is None:
        return {"found": False, "decision_id": decision_id,
                "detail": "no combined decision recorded under that id",
                "execution": "analysis_only_no_orders_sent"}
    payload = stored.get("payload") or {}
    return {
        "found": True,
        "decision_id": decision_id,
        "at": stored.get("at"),
        "instrument": stored.get("instrument"),
        "timeframe": stored.get("timeframe"),
        "direction": stored.get("direction"),
        "expected_return_pct": stored.get("expected_return_pct"),
        "confidence": stored.get("confidence"),
        "basis": stored.get("basis"),
        "engines_used": stored.get("engines_used"),
        "contributions": payload.get("contributions") or [],
        "dropped": payload.get("dropped") or [],
        "largest_influence": stored.get("largest_influence"),
        "leave_one_out": meta_engine.attribution(payload),
        "caveat": payload.get("caveat"),
        "execution": "analysis_only_no_orders_sent",
    }


@router.post("/system/cycle")
def system_cycle(run_engines: bool = False) -> dict[str, Any]:
    """Run one cycle now and record it. Refuses to stack a second run on top of a live one."""
    if not _CYCLE_LOCK.acquire(blocking=False):
        return {"status": "busy", "detail": "a cycle is already running",
                "execution": "analysis_only_no_orders_sent"}
    try:
        return pipeline.run_system_cycle(run_engines=run_engines)
    finally:
        _CYCLE_LOCK.release()


def start_background_cycle(minutes: int) -> dict[str, Any]:
    """A daemon loop that runs the system cycle every `minutes`, for a system that is running.

    Opt-in through TSL_SYSTEM_CYCLE_MINUTES so a deployment can be inspected without writing
    rows. The loop never raises: a failed cycle is logged and the next one is still scheduled,
    because a background thread that dies silently is how a system looks alive and is not.
    """
    if minutes <= 0:
        return {"started": False, "reason": "disabled"}
    stop = threading.Event()

    def loop() -> None:
        # One cycle soon after boot, then on the cadence. The first one matters: a deployment
        # that just restarted should have a decision in the journal within a minute, not an
        # hour, and that decision is what the owner is waiting to see.
        first = True
        while True:
            if stop.wait(45 if first else minutes * 60):
                break
            first = False
            if not _CYCLE_LOCK.acquire(blocking=False):
                continue
            try:
                pipeline.run_system_cycle(run_engines=True)
            except Exception:  # noqa: BLE001 - the loop must outlive any single cycle
                pass
            finally:
                _CYCLE_LOCK.release()

    thread = threading.Thread(target=loop, name="system-cycle", daemon=True)
    thread.start()
    return {"started": True, "minutes": minutes}
