"""Measured evidence for the daily realized-loss guard.

`/exness/live/status` used to publish a hardcoded `daily_loss_guard_verified: false`
with the reason "unverified_incomplete_exness_deal_history_pagination", whatever the
code actually did. That is not evidence: it never distinguished a guard that failed
from one that had simply never been asked. This module records the result of every
real evaluation (pagination of today's finalized deals plus the loss calculation) and
reports the last measured outcome, so the claim on the status page is a reading rather
than a constant.

It changes no gate. Order authorization still calls the same evaluation and still
refuses when it raises or reports a breach; this only says, truthfully, what the last
attempt produced and when.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import auto_live
from daily_realized_risk import (
    DealHistoryRateLimited,
    evaluate_daily_loss,
    fetch_today_deal_pages_cached,
)

VERIFY_INTERVAL_ENV = "TSL_DAILY_LOSS_VERIFY_SECONDS"
DEFAULT_VERIFY_INTERVAL_SECONDS = 600

STATUS_NEVER_RUN = "never_run"
STATUS_VERIFIED = "verified"
STATUS_FAILED = "failed"
STATUS_RATE_LIMITED = "rate_limited"


def _utc_day(now: datetime | None = None) -> str:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("daily_loss_guard_clock_must_be_timezone_aware")
    return current.astimezone(timezone.utc).date().isoformat()


def verify_interval_seconds() -> int:
    import os
    try:
        value = int(os.getenv(VERIFY_INTERVAL_ENV, str(DEFAULT_VERIFY_INTERVAL_SECONDS)))
    except (TypeError, ValueError):
        return DEFAULT_VERIFY_INTERVAL_SECONDS
    return max(60, min(3600, value))


def _detail(risk: dict[str, Any]) -> dict[str, Any]:
    keys = ("utc_day", "deal_count", "realized_pnl", "floating_pnl", "daily_total_pnl",
            "day_start_balance", "loss_pct", "max_loss_pct", "account_currency", "breached", "source")
    return {key: risk.get(key) for key in keys}


def record_success(risk: dict[str, Any], *, at: datetime | None = None,
                   account_mode: str | None = None) -> None:
    """Remember a completed pagination plus loss calculation as the guard's evidence."""
    stamp = (at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    auto_live.set_state(
        account_mode=account_mode,
        daily_loss_guard_status=STATUS_VERIFIED,
        daily_loss_guard_day=str(risk.get("utc_day") or _utc_day(at)),
        daily_loss_guard_last_attempt_at=stamp,
        daily_loss_guard_last_success_at=stamp,
        daily_loss_guard_reason="",
        daily_loss_guard_detail=json.dumps(_detail(risk), sort_keys=True),
    )


def record_failure(reason: str, *, at: datetime | None = None,
                   account_mode: str | None = None, rate_limited: bool = False) -> None:
    """Remember a failed attempt without erasing the last success."""
    stamp = (at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    auto_live.set_state(
        account_mode=account_mode,
        daily_loss_guard_status=STATUS_RATE_LIMITED if rate_limited else STATUS_FAILED,
        daily_loss_guard_last_attempt_at=stamp,
        daily_loss_guard_reason=str(reason)[:160],
    )


def verify(client: Any, *, max_loss_pct: Any, balance: Any, equity: Any,
           account_currency: str, now: datetime | None = None,
           account_mode: str | None = None, ttl_seconds: float = 20.0) -> dict[str, Any]:
    """Page today's deals, evaluate the guard, and record whichever way it went.

    Raises the same errors the order path treats as a refusal; the caller keeps its
    existing fail-closed handling. [ttl_seconds] lets several callers share one page
    fetch, which is what stops the app and the cycle from hammering deal history.
    """
    current = now or datetime.now(timezone.utc)
    try:
        pages = fetch_today_deal_pages_cached(client, now=current, ttl_seconds=ttl_seconds)
        risk = evaluate_daily_loss(
            pages, balance=balance, equity=equity,
            account_currency=account_currency, max_loss_pct=max_loss_pct, now=current,
        )
    except DealHistoryRateLimited as exc:
        record_failure(f"deal_history_rate_limited_retry_in_{exc.retry_after_seconds}s",
                       at=current, account_mode=account_mode, rate_limited=True)
        raise
    except Exception as exc:
        # A pagination that completed but could not be evaluated is still no evidence.
        record_failure(f"{type(exc).__name__}:{exc}", at=current, account_mode=account_mode)
        raise
    record_success(risk, at=current, account_mode=account_mode)
    return risk


def is_due(account_mode: str | None = None, now: datetime | None = None) -> bool:
    """Whether the periodic verification should run on this cycle."""
    state = auto_live.get_state(account_mode)
    last_success = str(state.get("daily_loss_guard_last_success_at", "") or "")
    if str(state.get("daily_loss_guard_day", "")) != _utc_day(now):
        return True
    if not last_success:
        return True
    try:
        parsed = datetime.fromisoformat(last_success.replace("Z", "+00:00"))
    except ValueError:
        return True
    if parsed.tzinfo is None:
        return True
    age = ((now or datetime.now(timezone.utc)) - parsed.astimezone(timezone.utc)).total_seconds()
    return age >= verify_interval_seconds()


def status(account_mode: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    """The status-page reading: verified only for a success from the current UTC day."""
    state = auto_live.get_state(account_mode)
    status_value = str(state.get("daily_loss_guard_status", STATUS_NEVER_RUN) or STATUS_NEVER_RUN)
    success_day = str(state.get("daily_loss_guard_day", "") or "")
    today = _utc_day(now)
    verified = status_value == STATUS_VERIFIED and success_day == today
    if verified:
        label = "verified_today"
    elif status_value == STATUS_VERIFIED:
        label = "not_verified_today"
    elif status_value == STATUS_RATE_LIMITED:
        label = "rate_limited"
    elif status_value == STATUS_FAILED:
        label = "failed"
    else:
        label = "never_run"
    try:
        detail = json.loads(state.get("daily_loss_guard_detail", "{}") or "{}")
    except (TypeError, ValueError):
        detail = {}
    if not isinstance(detail, dict):
        detail = {}
    detail = dict(detail)
    detail["last_attempt_at"] = state.get("daily_loss_guard_last_attempt_at", "")
    detail["last_success_at"] = state.get("daily_loss_guard_last_success_at", "")
    detail["reason"] = state.get("daily_loss_guard_reason", "")
    detail["account_mode"] = state.get("account_mode", "")
    detail["verify_interval_seconds"] = verify_interval_seconds()
    return {
        "daily_loss_guard_verified": verified,
        "daily_loss_guard_status": label,
        "daily_loss_guard_detail": detail,
    }
