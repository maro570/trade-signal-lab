"""Health and liveness endpoints kept independent from the application module."""
import os
import time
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
        "git_commit": os.getenv("TSL_GIT_COMMIT", "unknown").strip() or "unknown",
        "started_at": _STARTED_AT.isoformat(),
        "uptime_seconds": max(0, int(time.monotonic() - _STARTED_MONOTONIC)),
        "journal": _journal_health(),
        "last_reconciliation": {"demo": "not_reported", "real": "not_reported"},
    }
