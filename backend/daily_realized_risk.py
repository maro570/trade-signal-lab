"""Fail-closed daily PnL accounting from finalized Exness deal history.

The module is deliberately read-only. It never submits broker orders and it
refuses to calculate a daily loss limit when deal history is incomplete,
ambiguous, outside the account currency, or contains a balance operation.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, time, timezone
from decimal import Decimal, InvalidOperation
from typing import Any


def _decimal(value: Any, label: str, *, required: bool = True) -> Decimal:
    if value is None and not required:
        return Decimal("0")
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{label}_unavailable")
    raw = str(value)
    if not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", raw):
        raise ValueError(f"{label}_invalid")
    try:
        result = Decimal(raw)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{label}_invalid") from None
    if not result.is_finite():
        raise ValueError(f"{label}_invalid")
    return result


def fetch_today_deal_pages(client: Any, now: datetime | None = None,
                           max_pages: int = 50) -> list[dict[str, Any]]:
    """Fetch every page of today's UTC deal history, refusing partial results."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("daily_history_clock_must_be_timezone_aware")
    current = current.astimezone(timezone.utc)
    start = datetime.combine(current.date(), time.min, tzinfo=timezone.utc)
    if current <= start:
        return [{"items": [], "has_more": False}]
    if isinstance(max_pages, bool) or not isinstance(max_pages, int) or not 1 <= max_pages <= 100:
        raise ValueError("daily_history_page_limit_invalid")

    # Omit "to" so Exness uses its own current server time; this avoids
    # rejecting a request when the application clock is slightly ahead.
    first = client.read_deals(
        from_time=start.isoformat(timespec="seconds").replace("+00:00", "Z"),
        limit=200,
    )
    if not isinstance(first, dict) or not isinstance(first.get("items"), list):
        raise ValueError("daily_deal_history_response_invalid")
    pages = [first]
    seen_cursors: set[str] = set()
    while True:
        has_more = pages[-1].get("has_more")
        cursor = pages[-1].get("next_cursor")
        if has_more is not True and has_more is not False and has_more is not None:
            raise ValueError("daily_deal_history_completion_unknown")
        should_continue = has_more is True or (has_more is None and cursor is not None)
        if not should_continue:
            if has_more is False and cursor is not None:
                raise ValueError("daily_deal_history_cursor_state_conflict")
            break
        if not isinstance(cursor, str) or not cursor.strip() or cursor in seen_cursors:
            raise ValueError("daily_deal_history_cursor_invalid")
        if len(pages) >= max_pages:
            raise ValueError("daily_deal_history_page_limit_reached")
        seen_cursors.add(cursor)
        page = client.read_deals(cursor=cursor, limit=200)
        if not isinstance(page, dict) or not isinstance(page.get("items"), list):
            raise ValueError("daily_deal_history_page_invalid")
        pages.append(page)
    return pages


def evaluate_daily_loss(pages: list[dict[str, Any]], *, balance: Any, equity: Any,
                        account_currency: str, max_loss_pct: Any,
                        now: datetime | None = None) -> dict[str, Any]:
    """Compute realized + current floating daily loss against reconstructed day-start balance.

    Opening balance is reconstructed as current balance minus today's finalized
    trading PnL. Balance transfers/adjustments invalidate that reconstruction and
    therefore block new entries until the next UTC day or manual review.
    """
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("daily_history_clock_must_be_timezone_aware")
    day = current.astimezone(timezone.utc).date()
    currency = str(account_currency or "").strip().upper()
    if not currency or not re.fullmatch(r"[A-Z]{3,8}", currency):
        raise ValueError("daily_pnl_account_currency_invalid")
    limit_pct = _decimal(max_loss_pct, "daily_loss_limit")
    if limit_pct <= 0 or limit_pct > 5:
        raise ValueError("daily_loss_limit_configuration_invalid")
    current_balance = _decimal(balance, "account_balance")
    current_equity = _decimal(equity, "account_equity")
    if current_balance <= 0 or current_equity <= 0:
        raise ValueError("account_balance_or_equity_invalid")

    seen_deals: dict[str, str] = {}
    realized = Decimal("0")
    accepted_types = {"open", "close", "swap_fee", "admin_fee"}
    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get("items"), list):
            raise ValueError("daily_deal_history_page_invalid")
        for item in page["items"]:
            if not isinstance(item, dict) or not isinstance(item.get("deal"), dict):
                raise ValueError("daily_deal_history_item_invalid")
            deal = item["deal"]
            deal_id = str(deal.get("deal_id", ""))
            if not re.fullmatch(r"[0-9]{1,20}", deal_id):
                raise ValueError("daily_deal_history_id_invalid")
            canonical = json.dumps(item, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            if deal_id in seen_deals:
                if seen_deals[deal_id] != canonical:
                    raise ValueError("daily_deal_history_duplicate_conflict")
                continue
            seen_deals[deal_id] = canonical

            event_time = item.get("event_time")
            try:
                parsed_time = datetime.fromisoformat(str(event_time).replace("Z", "+00:00"))
                if parsed_time.tzinfo is None:
                    raise ValueError
            except (TypeError, ValueError):
                raise ValueError("daily_deal_history_timestamp_invalid") from None
            if parsed_time.astimezone(timezone.utc).date() != day:
                raise ValueError("daily_deal_history_outside_requested_utc_day")

            deal_type = deal.get("type")
            if deal_type == "balance":
                raise ValueError("daily_balance_operation_requires_manual_reconciliation")
            if deal_type not in accepted_types:
                raise ValueError("daily_deal_type_unsupported:" + str(deal_type))

            if deal_type in {"close", "swap_fee", "admin_fee"}:
                profit = deal.get("profit")
                if not isinstance(profit, dict):
                    raise ValueError("daily_deal_profit_unavailable")
                if str(profit.get("currency", "")).upper() != currency:
                    raise ValueError("daily_deal_profit_currency_mismatch")
                realized += _decimal(profit.get("amount"), "daily_deal_profit")

            commission = _decimal(
                deal.get("commission"), "daily_deal_commission", required=False
            )
            # A commission is a cost even if the API serializes its magnitude
            # as positive; never let a fee increase the risk budget.
            realized -= abs(commission)

    day_start_balance = current_balance - realized
    if day_start_balance <= 0:
        raise ValueError("daily_opening_balance_invalid")
    floating = current_equity - current_balance
    daily_total = realized + floating
    loss_pct = (max(Decimal("0"), -daily_total) / day_start_balance) * Decimal("100")
    breached = loss_pct >= limit_pct
    return {
        "utc_day": day.isoformat(),
        "deal_count": len(seen_deals),
        "realized_pnl": format(realized, "f"),
        "floating_pnl": format(floating, "f"),
        "daily_total_pnl": format(daily_total, "f"),
        "day_start_balance": format(day_start_balance, "f"),
        "loss_pct": format(loss_pct, "f"),
        "max_loss_pct": format(limit_pct, "f"),
        "breached": breached,
        "account_currency": currency,
        "source": "exness_finalized_deals_plus_snapshot_floating_pnl",
    }
