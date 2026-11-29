"""Evidence-only Exness execution-cost diagnostics.

Consumes broker-returned bid/ask candles and deal history. Missing fields remain
unknown; this module never substitutes configured spread, commission, or slippage.
"""
from __future__ import annotations

import math
import statistics
from decimal import Decimal, InvalidOperation
from typing import Any

_SPREAD_FIELDS = ("open", "close")


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError, InvalidOperation):
        return None
    return result if math.isfinite(result) else None


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(percentile * len(ordered)) - 1))
    return ordered[index]


def build_execution_cost_report(*, candle_payload: dict[str, Any],
                                deal_payload: dict[str, Any],
                                point_digits: int | None,
                                account_currency: str | None = None,
                                slippage_observations: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Summarize observed spread and deal commissions without inventing slippage."""
    candles = candle_payload.get("candles") if isinstance(candle_payload, dict) else None
    deals = deal_payload.get("items") if isinstance(deal_payload, dict) else None
    spreads: list[float] = []
    invalid_quote_rows = 0
    if isinstance(candles, list):
        for candle in candles:
            bid = candle.get("bid") if isinstance(candle, dict) else None
            ask = candle.get("ask") if isinstance(candle, dict) else None
            if not isinstance(bid, dict) or not isinstance(ask, dict):
                invalid_quote_rows += 1
                continue
            row_values = []
            for field in _SPREAD_FIELDS:
                b, a = _number(bid.get(field)), _number(ask.get(field))
                if b is None or a is None or b <= 0 or a < b:
                    row_values = []
                    break
                row_values.append(a - b)
            if len(row_values) == len(_SPREAD_FIELDS):
                spreads.extend(row_values)
            else:
                invalid_quote_rows += 1

    spread_samples = len(spreads)
    spread_report = {
        "samples": spread_samples,
        "mean_price": round(statistics.fmean(spreads), 10) if spreads else None,
        "median_price": round(statistics.median(spreads), 10) if spreads else None,
        "p95_price": round(_percentile(spreads, 0.95), 10) if spreads else None,
        "max_price": round(max(spreads), 10) if spreads else None,
        "mean_points": round(statistics.fmean(spreads) * (10 ** point_digits), 4)
            if spreads and isinstance(point_digits, int) and 0 <= point_digits <= 12 else None,
        "invalid_quote_rows": invalid_quote_rows,
        "validated": spread_samples >= 120 and invalid_quote_rows == 0,
        "source": "Exness Trader API bid/ask candle pairs",
    }

    commission_by_currency: dict[str, float] = {}
    commission_samples = missing_commission = 0
    volume_by_instrument: dict[str, float] = {}
    if isinstance(deals, list):
        for item in deals:
            deal = item.get("deal", item) if isinstance(item, dict) else None
            if not isinstance(deal, dict):
                missing_commission += 1
                continue
            raw = deal.get("commission")
            currency = str(deal.get("commission_currency") or account_currency or "").upper()
            if isinstance(raw, dict):
                currency = str(raw.get("currency") or currency).upper()
                raw = raw.get("amount")
            amount = _number(raw)
            if amount is None or not currency:
                missing_commission += 1
                continue
            commission_by_currency[currency] = commission_by_currency.get(currency, 0.0) + amount
            commission_samples += 1
            instrument = str(deal.get("instrument") or "").upper()
            volume = _number(deal.get("volume"))
            if instrument and volume is not None and volume > 0:
                volume_by_instrument[instrument] = volume_by_instrument.get(instrument, 0.0) + volume

    commission_report = {
        "samples": commission_samples,
        "missing_commission_rows": missing_commission,
        "total_by_currency": {k: round(v, 8) for k, v in sorted(commission_by_currency.items())},
        "volume_by_instrument_lots": {k: round(v, 8) for k, v in sorted(volume_by_instrument.items())},
        "validated": commission_samples >= 30 and missing_commission == 0,
        "source": "Exness Trader API deal history",
    }
    pagination_complete = isinstance(deal_payload, dict) and deal_payload.get("has_more") is False
    slippage_points: list[float] = []
    invalid_slippage_rows = 0
    for observation in slippage_observations or []:
        if not isinstance(observation, dict):
            invalid_slippage_rows += 1
            continue
        bid, ask = _number(observation.get("bid")), _number(observation.get("ask"))
        fill = _number(observation.get("fill_price"))
        digits = observation.get("point_digits")
        direction = str(observation.get("direction", "")).lower()
        if (bid is None or ask is None or fill is None or bid <= 0 or ask < bid
                or fill <= 0 or direction not in {"buy", "sell"}
                or not isinstance(digits, int) or not 0 <= digits <= 12):
            invalid_slippage_rows += 1
            continue
        # Positive values are adverse execution; negative values are price improvement.
        adverse_price = (fill - ask) if direction == "buy" else (bid - fill)
        slippage_points.append(adverse_price * (10 ** digits))
    slippage_samples = len(slippage_points)
    slippage_report = {
        "samples": slippage_samples,
        "mean_adverse_points": round(statistics.fmean(slippage_points), 4) if slippage_points else None,
        "median_adverse_points": round(statistics.median(slippage_points), 4) if slippage_points else None,
        "p95_adverse_points": round(_percentile(slippage_points, 0.95), 4) if slippage_points else None,
        "adverse_fill_rate_pct": round(100 * sum(value > 0 for value in slippage_points) / slippage_samples, 4)
            if slippage_points else None,
        "invalid_rows": invalid_slippage_rows,
        "validated": slippage_samples >= 30 and invalid_slippage_rows == 0,
        "status": "observed" if slippage_samples else "not_measurable",
        "source": "Matched decision-time Exness bid/ask ticks and broker-confirmed deal prices",
        "definition": "buy: fill minus decision ask; sell: decision bid minus fill; positive means adverse",
    }
    return {
        "spread": spread_report,
        "commission": commission_report,
        "slippage": slippage_report,
        "deal_history_complete": pagination_complete,
        "cost_model_validated": bool(spread_report["validated"] and commission_report["validated"]
                                     and slippage_report["validated"] and pagination_complete),
        "live_eligible": False,
        "execution": "read_only_cost_diagnostics_no_orders_sent",
        "warning": "Spread and commission summaries are observational. Slippage is measured only from matched decision-time quotes and broker-confirmed fills; missing samples remain unknown and are never treated as zero.",
    }
