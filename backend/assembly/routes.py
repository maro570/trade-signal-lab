"""HTTP surface for the assembled system: one page, one payload, one journal, one cycle.

Everything here is read-mostly and analysis-only. `/system/cycle` runs the pipeline and writes
to the journal; it cannot reach the broker's order path, and no route in this module can arm,
approve or send anything. That is deliberate: the page the owner opens on his phone must not be
able to become an execution surface by accident.
"""
from __future__ import annotations

import logging
import threading
from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse

from . import journal, page, pipeline

router = APIRouter(tags=["system"])

_CYCLE_LOCK = threading.Lock()


@router.get("/system/overview")
def system_overview() -> dict[str, Any]:
    """Every layer's state in one payload: engines, strategies, risk, the BTC rule, the journal.

    The execution block is here so the freshness and arming state can be checked without the
    token. It carries counts and timestamps only - no positions, no credentials, nothing that
    would let a reader act. A guard that nobody outside can verify is a guard taken on trust,
    and that is the one thing an independent audit cannot supply.
    """
    payload = pipeline.overview()
    payload["execution_state"] = _execution_state()
    return payload


def _execution_state() -> dict[str, Any]:
    """Freshness and arming, in the open, with no way to act on it."""
    try:
        import auto_live
        state = auto_live.get_state()
    except Exception:  # noqa: BLE001 - a missing state must not break the overview
        return {}
    def _int(value: Any) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0
    return {
        "last_candle_ts": _int(state.get("last_candle_ts")),
        "armed": str(state.get("armed", "0")) == "1",
        "halted_reason": str(state.get("halted_reason", ""))[:120],
        "orders_sent": _int(state.get("orders_sent")),
        "tickets": _int((state.get("exercise_trades") or {}).get("tickets", 0))
        if isinstance(state.get("exercise_trades"), dict) else 0,
        "last_reason": str(state.get("last_reason", ""))[:160],
        "last_run_at": str(state.get("last_run_at", "")),
        "forecast_rows": _forecast_rows(),
        "offsite_backup": _offsite_backup(),
    }


def _offsite_backup() -> dict[str, Any]:
    """Whether the journal is being pushed off the host, and when it last landed.

    The configuration booleans are here because "we have a backup" is a claim, and the only
    way to check a claim from outside is to read the runner's own record of its last pass.
    """
    try:
        import offsite_backup
        status = offsite_backup.status()
    except Exception:  # noqa: BLE001 - the overview must not depend on the runner
        return {}
    return {
        "enabled": bool(status.get("enabled")),
        "url_configured": bool(status.get("url_configured")),
        "token_configured": bool(status.get("token_configured")),
        "interval_seconds": int(status.get("interval_seconds") or 0),
        "last_at": str(status.get("last_at") or ""),
        "last_ok": str(status.get("last_ok") or ""),
        "last_rows": str(status.get("last_rows") or ""),
        "last_error": str(status.get("last_error") or "")[:160],
    }


def _forecast_rows() -> dict[str, Any]:
    """How many forecast rows the journal has written, and how many the tape has resolved.

    Counts only, and only the single-engine rows this pipeline writes. The gate's own count
    needs a reader, and a number nobody can check from outside is a number taken on trust.
    """
    try:
        import forecast_monitor
        conn = forecast_monitor._connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*),"
                " SUM(CASE WHEN actual_close IS NOT NULL THEN 1 ELSE 0 END),"
                " MAX(created_at), MAX(resolved_at)"
                " FROM forecast_observations WHERE record_kind='demo_single_engine'").fetchone()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - the overview must not depend on the journal file
        return {}
    def _int(value: Any) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0
    return {"written": _int(row[0]), "resolved": _int(row[1]),
            "last_written_at": _int(row[2]), "last_resolved_at": _int(row[3])}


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
                # A silent failure here is how a system looks alive and is not: the cycle is
                # the only thing that writes decisions, so if it raises, the log says so.
                logging.getLogger(__name__).exception("system cycle failed")
            finally:
                _CYCLE_LOCK.release()

    thread = threading.Thread(target=loop, name="system-cycle", daemon=True)
    thread.start()
    return {"started": True, "minutes": minutes}
