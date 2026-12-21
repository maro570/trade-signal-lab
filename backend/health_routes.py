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
        "engine": _engine_health(),
        "btc_trend_paper": _btc_trend_paper_health(),
    }


def _btc_trend_paper_health() -> dict:
    """Is the demo paper journal reading, and what has it recorded?

    Liveness only: counts, the open direction and which source the daily closes came from.
    No prices, no paths, no secrets. The journal's whole point is that it reads once a week
    and records what the account actually charges, so a health read that could not say
    whether it had read yet would not answer the question anyone asks after deploying it.
    """
    try:
        import btc_trend_bars
        import btc_trend_paper
        report = btc_trend_paper.summary()
        series = btc_trend_bars.sources()
        return {
            "enabled": btc_trend_paper.enabled(),
            "reads": report["reads"],
            "weekly_reads": report["weekly_reads"],
            "open_direction": report["open_direction"],
            "closed_trades": report["closed_trades"],
            "daily_bars": sum(series.values()),
            "bar_sources": series,
        }
    except Exception as error:  # noqa: BLE001 - health must still answer
        return {"enabled": False, "error": type(error).__name__}


def _engine_health() -> dict:
    """Which engine this build runs, and whether it can actually run here.

    There is one engine now (chronos_3_mini), so this reports its availability rather
    than a switch. A health read that could not say whether the engine is present would
    not answer the first question anyone asks it after a change.
    """
    try:
        import engine_runtime
        state = engine_runtime.availability()
        return {"engine_id": state["engine_id"], "available": bool(state["available"]),
                "missing": list(state.get("missing") or []),
                "peak_rss_mb": state.get("peak_rss_mb")}
    except Exception:  # noqa: BLE001 - health must still answer
        return {"engine_id": "", "available": False, "missing": ["engine_runtime_unavailable"]}


def _public_memory_record_health() -> dict:
    """Is the memory record being written, without naming the file or quoting errors.

    The public health route answers liveness only. The path, the counters and the
    last error are internal detail and are served by the admin route instead.
    """
    try:
        from engine_runtime import memory_record_status
        status = memory_record_status()
        return {"writing": status["written"] > 0, "healthy": bool(status["healthy"])}
    except Exception:  # noqa: BLE001 - health must still answer
        return {"writing": False, "healthy": False}
