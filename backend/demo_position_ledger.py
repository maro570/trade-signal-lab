"""Deterministic position lifecycle and cost-component reconciliation.

This module does not infer missing amounts, assign manual trades to strategies, or
calculate net PnL until Exness commission sign semantics are independently verified.
"""
from __future__ import annotations

from collections import Counter
from decimal import Decimal, InvalidOperation
from typing import Any


TRADING_TYPES = {"open", "close"}
POSITION_FEE_TYPES = {"swap_fee", "admin_fee"}


def _amount(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _currency(profit: Any) -> str | None:
    if not isinstance(profit, dict):
        return None
    value = str(profit.get("currency", "")).strip().upper()
    return value or None


def build_position_ledger(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate deal events by position ID, preserving missing-cost evidence."""
    positions: dict[str, dict[str, Any]] = {}
    seen_deals: set[str] = set()
    orphan_fee_events = 0
    unsupported_position_events = 0
    malformed_events = 0
    duplicates = 0

    def bucket(position_id: str) -> dict[str, Any]:
        return positions.setdefault(position_id, {
            "position_id": position_id,
            "open_volume": Decimal("0"),
            "close_volume": Decimal("0"),
            "gross_close_profit": {},
            "commission_signed": {},
            "swap_fees": {},
            "admin_fees": {},
            "other_adjustments": {},
            "currencies": set(),
            "missing": Counter(),
            "deal_ids": set(),
            "order_ids": set(),
            "event_types": Counter(),
            "volume_mismatch": False,
        })

    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("deal"), dict):
            malformed_events += 1
            continue
        deal = item["deal"]
        deal_id = str(deal.get("deal_id", "")).strip()
        if deal_id:
            if deal_id in seen_deals:
                duplicates += 1
                continue
            seen_deals.add(deal_id)
        deal_type = str(deal.get("type", "")).strip().lower()
        position_id = str(deal.get("position_id", "")).strip()
        if not position_id or not position_id.isdigit():
            if deal_type in POSITION_FEE_TYPES:
                orphan_fee_events += 1
            elif deal_type in TRADING_TYPES:
                unsupported_position_events += 1
            continue
        record = bucket(position_id)
        if deal_id:
            record["deal_ids"].add(deal_id)
        order_id = str(deal.get("order_id", "")).strip()
        if order_id:
            record["order_ids"].add(order_id)
        record["event_types"][deal_type] += 1

        if deal_type in TRADING_TYPES:
            volume = _amount(deal.get("volume"))
            if volume is None or volume <= 0:
                record["missing"]["missing_or_invalid_" + deal_type + "_volume"] += 1
            elif deal_type == "open":
                record["open_volume"] += volume
            else:
                record["close_volume"] += volume

            commission = _amount(deal.get("commission"))
            profit_currency = _currency(deal.get("profit"))
            if commission is None:
                record["missing"]["missing_or_invalid_commission"] += 1
            elif not profit_currency:
                record["missing"]["commission_currency_unavailable"] += 1
            else:
                record["currencies"].add(profit_currency)
                record["commission_signed"][profit_currency] = (
                    record["commission_signed"].get(profit_currency, Decimal("0")) + commission
                )

            if deal_type == "close":
                profit = deal.get("profit")
                amount = _amount(profit.get("amount") if isinstance(profit, dict) else None)
                currency = _currency(profit)
                if amount is None:
                    record["missing"]["missing_or_invalid_close_profit"] += 1
                elif not currency:
                    record["missing"]["close_profit_currency_unavailable"] += 1
                else:
                    record["currencies"].add(currency)
                    record["gross_close_profit"][currency] = (
                        record["gross_close_profit"].get(currency, Decimal("0")) + amount
                    )
        elif deal_type in POSITION_FEE_TYPES:
            profit = deal.get("profit")
            amount = _amount(profit.get("amount") if isinstance(profit, dict) else None)
            currency = _currency(profit)
            if amount is None:
                record["missing"]["missing_or_invalid_" + deal_type] += 1
            elif not currency:
                record["missing"][deal_type + "_currency_unavailable"] += 1
            else:
                record["currencies"].add(currency)
                target = record["swap_fees"] if deal_type == "swap_fee" else record["admin_fees"]
                target[currency] = target.get(currency, Decimal("0")) + amount
        elif deal_type in {"dividend", "exness_dollar", "null_compensation"}:
            profit = deal.get("profit")
            amount = _amount(profit.get("amount") if isinstance(profit, dict) else None)
            currency = _currency(profit)
            if amount is None or not currency:
                record["missing"]["missing_or_invalid_" + deal_type + "_adjustment"] += 1
            else:
                record["currencies"].add(currency)
                record["other_adjustments"][currency] = (
                    record["other_adjustments"].get(currency, Decimal("0")) + amount
                )
        else:
            record["missing"]["unsupported_position_deal_type"] += 1

    summaries = []
    for position_id, record in sorted(positions.items()):
        open_volume = record["open_volume"]
        close_volume = record["close_volume"]
        fully_closed = open_volume > 0 and close_volume >= open_volume
        volume_mismatch = open_volume > 0 and close_volume > open_volume
        currencies = sorted(record["currencies"])
        missing = dict(sorted(record["missing"].items()))
        components_complete = not missing and len(currencies) == 1 and fully_closed and not volume_mismatch
        if len(currencies) > 1:
            missing["mixed_profit_currencies"] = 1
            components_complete = False
        if not fully_closed:
            missing["position_not_fully_closed"] = 1
        if volume_mismatch:
            missing["close_volume_exceeds_open_volume"] = 1
            components_complete = False
        summaries.append({
            "position_id": position_id,
            "deal_count": len(record["deal_ids"]),
            "order_count": len(record["order_ids"]),
            "event_type_counts": dict(sorted(record["event_types"].items())),
            "open_volume": format(open_volume, "f"),
            "close_volume": format(close_volume, "f"),
            "fully_closed": fully_closed and not volume_mismatch,
            "currencies": currencies,
            "gross_close_profit_by_currency": {
                k: format(v, "f") for k, v in sorted(record["gross_close_profit"].items())
            },
            "commission_signed_by_currency": {
                k: format(v, "f") for k, v in sorted(record["commission_signed"].items())
            },
            "swap_fees_by_currency": {
                k: format(v, "f") for k, v in sorted(record["swap_fees"].items())
            },
            "admin_fees_by_currency": {
                k: format(v, "f") for k, v in sorted(record["admin_fees"].items())
            },
            "other_adjustments_by_currency": {
                k: format(v, "f") for k, v in sorted(record["other_adjustments"].items())
            },
            "cost_components_complete": components_complete,
            "net_pnl": None,
            "net_pnl_blocker": "commission_sign_semantics_not_verified",
            "missing_components": missing,
        })

    return {
        "positions": summaries,
        "positions_seen": len(summaries),
        "fully_closed_positions": sum(1 for p in summaries if p["fully_closed"]),
        "cost_components_complete_positions": sum(1 for p in summaries if p["cost_components_complete"]),
        "cost_components_incomplete_positions": sum(1 for p in summaries if not p["cost_components_complete"]),
        "unallocated_position_fee_events": orphan_fee_events,
        "trading_events_missing_position_id": unsupported_position_events,
        "malformed_events": malformed_events,
        "duplicate_deal_events_ignored": duplicates,
        "net_pnl_calculated": False,
        "net_pnl_blocker": "Exness commission sign semantics and account-currency mapping must be verified before net PnL is computed.",
    }
