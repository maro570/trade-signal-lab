"""Health and liveness endpoints kept independent from the application module."""
import os
import time
import build_digest
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter

from app_version import API_VERSION, ANDROID_VERSION_CODE, ANDROID_VERSION_NAME
from exness_api import configuration_status

router = APIRouter(tags=["health"])
_STARTED_AT = datetime.now(timezone.utc)
_STARTED_MONOTONIC = time.monotonic()


def _journal_health() -> dict:
    configured = os.getenv("TSL_LIVE_JOURNAL_PATH", "").strip()
    if configured:
        path = Path(configured)
    else:
        data_dir = Path(os.getenv("TSL_DATA_DIR", "/app/data"))
        path = data_dir / "live_execution.sqlite3"
    allowed_root = Path("/app/data").resolve()
    try:
        resolved = path.resolve()
        resolved.relative_to(allowed_root)
    except (OSError, ValueError):
        return {"path": "outside_allowed_data_root", "writable": False}
    parent_writable = resolved.parent.exists() and os.access(resolved.parent, os.W_OK)
    file_writable = not resolved.exists() or os.access(resolved, os.W_OK)
    return {
        "path": str(resolved.relative_to(allowed_root)),
        "writable": bool(parent_writable and file_writable),
    }


def _reconciliation_health() -> dict:
    # Import lazily: main imports this router before auto_live during app startup.
    try:
        import auto_live
        result = {}
        for mode in ("demo", "real"):
            state = auto_live.get_state(mode)
            last_error = str(state.get("lifecycle_last_error", "")).strip()
            result[mode] = {
                "status": str(state.get("lifecycle_status", "not_checked")),
                "last_check_at": str(state.get("lifecycle_last_check_at", "")),
                "open_positions_observed": max(0, int(state.get("lifecycle_positions_count", "0"))),
                "last_error_present": bool(last_error),
                "last_error_type": last_error.split(":", 1)[0][:80] if last_error else "",
            }
        return result
    except Exception as exc:
        return {mode: {"status": "unavailable", "last_check_at": "",
                       "open_positions_observed": 0, "last_error_present": True,
                       "last_error_type": type(exc).__name__}
                for mode in ("demo", "real")}


@router.get("/health")
def health():
    return {
        "status": "ok",
        "provider": "Exness Trader API (account and market-data access)",
        "exness_api_configured": configuration_status()["configured"],
        "execution": "analysis_only",
        "version": API_VERSION,
        "android_version_name": ANDROID_VERSION_NAME,
        "android_version_code": ANDROID_VERSION_CODE,
        "git_commit": (os.getenv("TSL_GIT_COMMIT", "").strip()
                        or build_digest.short_digest()),
        "started_at": _STARTED_AT.isoformat(),
        "uptime_seconds": max(0, int(time.monotonic() - _STARTED_MONOTONIC)),
        "journal": _journal_health(),
        "last_reconciliation": _reconciliation_health(),
        "engine_memory_record": _public_memory_record_health(),
        "demo_single_engine": _demo_single_engine_health(),
    }


def _demo_single_engine_health() -> dict:
    """Which engine the Demo-only single-engine path is set to run.

    The engine id is a setting, not a code fact: the same build runs chronos_2 or
    chronos_3_mini depending on LIVE_AUTO_DEMO_ENGINE. A health read that did not say
    which one is configured would not answer the first question anyone asks it after a
    change. This reports the switch's answer and whether the runtime can load it; whether
    the path is armed is a separate reading.
    """
    try:
        from decision_fusion import APPROVED_ENGINE_IDS
        from eight_engine_runtime import DEMO_ONLY_ENGINE_IDS
        engine_id = os.getenv("LIVE_AUTO_DEMO_ENGINE", "").strip()
        switch = os.getenv("LIVE_AUTO_DEMO_SINGLE_ENGINE", "false").strip().lower() == "true"
        return {
            "single_engine_switch": switch,
            "engine_id": engine_id if switch else "",
            "engine_loadable": bool(switch and engine_id and (
                engine_id in APPROVED_ENGINE_IDS or engine_id in DEMO_ONLY_ENGINE_IDS)),
            "demo_only_engine": bool(engine_id in DEMO_ONLY_ENGINE_IDS),
        }
    except Exception:  # noqa: BLE001 - health must still answer
        return {"single_engine_switch": False, "engine_id": "",
                "engine_loadable": False, "demo_only_engine": False}


def _public_memory_record_health() -> dict:
    """Is the memory record being written, without naming the file or quoting errors.

    The public health route answers liveness only. The path, the counters and the
    last error are internal detail and are served by the admin route instead.
    """
    try:
        from eight_engine_runtime import memory_record_status
        status = memory_record_status()
        return {"writing": status["written"] > 0, "healthy": bool(status["healthy"])}
    except Exception:  # noqa: BLE001 - health must still answer
        return {"writing": False, "healthy": False}
