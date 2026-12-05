"""Conservative, account-scoped Exness position lifecycle reconciliation.

This module deliberately does not infer net PnL from gross profit or guess fee signs.
It reports linkage and cost-data gaps until all currency and accounting semantics are verified.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from typing import Any


def _decimal(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def build_position_ledger(events: list[dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(events, list):
        raise ValueError("real_position_events_must_be_list")

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    gaps: Counter[str] = Counter()
    event_counts: Counter[str] = Counter()
    unlinked_fee_events = 0
    malformed_events = 0

    for item in events:
        if not isinstance(item, dict) or not isinstance(item.get("deal"), dict):
            malformed_events += 1
            gaps["malformed_event"] += 1
            continue
        deal = item["deal"]
        kind = str(deal.get("type", "")).strip().lower()
        event_counts[kind or "unknown"] += 1
        position_id = str(deal.get("position_id", "")).strip()
        if not position_id:
            if kind in {"swap_fee", "admin_fee"}:
                unlinked_fee_events += 1
                gaps["fee_event_missing_position_id"] += 1
            elif kind in {"open", "close"}:
                gaps["trade_event_missing_position_id"] += 1
            continue
        if kind not in {"open", "close", "swap_fee", "admin_fee"}:
            continue
        grouped[position_id].append(deal)

    positions = []
    closed = open_positions = unmatched = 0
    for position_id, deals in grouped.items():
        opens = [d for d in deals if str(d.get("type", "")).lower() == "open"]
        closes = [d for d in deals if str(d.get("type", "")).lower() == "close"]
        fees = [d for d in deals if str(d.get("type", "")).lower() in {"swap_fee", "admin_fee"}]
        open_volume = sum((_decimal(d.get("volume")) or Decimal("0") for d in opens), Decimal("0"))
        close_volume = sum((_decimal(d.get("volume")) or Decimal("0") for d in closes), Decimal("0"))
        missing_commission = sum(1 for d in opens + closes if _decimal(d.get("commission")) is None)
        missing_close_profit = sum(
            1 for d in closes
            if not isinstance(d.get("profit"), dict)
            or _decimal(d.get("profit", {}).get("amount")) is None
            or not str(d.get("profit", {}).get("currency", "")).strip()
        )
        missing_fee_amount = sum(
            1 for d in fees
            if not isinstance(d.get("profit"), dict)
            or _decimal(d.get("profit", {}).get("amount")) is None
            or not str(d.get("profit", {}).get("currency", "")).strip()
        )
        currencies = {
            str(d.get("profit", {}).get("currency", "")).upper()
            for d in closes + fees if isinstance(d.get("profit"), dict)
            and str(d.get("profit", {}).get("currency", "")).strip()
        }
        volume_complete = bool(opens and closes and open_volume > 0 and close_volume > 0
                               and open_volume == close_volume)
        is_closed = volume_complete and missing_close_profit == 0
        if is_closed:
            closed += 1
        elif opens and not closes:
            open_positions += 1
        else:
            unmatched += 1
        if missing_commission:
            gaps["missing_or_invalid_commission"] += missing_commission
        if missing_close_profit:
            gaps["missing_close_profit_or_currency"] += missing_close_profit
        if missing_fee_amount:
            gaps["missing_fee_amount_or_currency"] += missing_fee_amount
        if len(currencies) > 1:
            gaps["mixed_position_profit_currencies"] += 1
        positions.append({
            "position_id": position_id,
            "open_deals": len(opens),
            "close_deals": len(closes),
            "fee_events": len(fees),
            "open_volume": format(open_volume, "f"),
            "close_volume": format(close_volume, "f"),
            "volume_fully_reconciled": volume_complete,
            "closed": is_closed,
            "commission_values_present": missing_commission == 0,
            "close_profit_values_present": missing_close_profit == 0,
            "fee_values_present": missing_fee_amount == 0,
            "profit_currencies": sorted(currencies),
            "net_pnl_calculated": False,
            "net_pnl_blocker": "commission_currency_and_signed_fee_accounting_not_verified",
        })

    return {
        "status": "lifecycle_reconciled_with_cost_gaps" if grouped else "no_linked_positions",
        "positions_seen": len(grouped),
        "closed_positions_reconciled": closed,
        "open_positions_seen": open_positions,
        "unmatched_or_partial_positions": unmatched,
        "unlinked_fee_events": unlinked_fee_events,
        "malformed_events": malformed_events,
        "event_type_counts": dict(sorted(event_counts.items())),
        "cost_completeness_gaps": dict(sorted(gaps.items())),
        "net_pnl_calculated": False,
        "real_learning_eligible_positions": 0,
        "real_learning_blocker": "commission_currency_and_signed_fee_accounting_not_verified",
        "positions": positions,
        "raw_identifiers_exposed": False,
    }
