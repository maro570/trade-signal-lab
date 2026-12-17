"""What a trade costs, observed rather than assumed.

The ledger recorded the gross move, so a 0.03% move could be entirely eaten by the
spread and still read as a win. A result is only money if the cost comes off it.

This module takes the spread from the bid and ask the broker actually quoted at
decision time, and commission from what the account actually paid. Where neither is
observable it says `unobserved` instead of substituting a configured number: a made-up
spread would make the ledger look precise while being wrong, which is worse than a
column that admits it is empty. `execution_cost_monitor` holds the same line for the
account's own cost report.
"""
from __future__ import annotations

import math
from typing import Any

UNOBSERVED = "unobserved"
SPREAD_ONLY = "observed_spread_only"
SPREAD_AND_COMMISSION = "observed_spread_and_commission"
COMMISSION_ONLY = "observed_commission_only"


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def spread_pct_from_candles(payload: dict[str, Any] | None,
                            reference: float | None = None) -> float | None:
    """The quoted spread of the newest bar in a bid/ask candle payload, in percent.

    Exness returns `{"candles": [{"bid": {...}, "ask": {...}}]}` when asked for both
    price types. A payload without both sides is not a spread, so it returns None.
    """
    candles = payload.get("candles") if isinstance(payload, dict) else None
    if not isinstance(candles, list) or not candles:
        return None
    last = candles[-1]
    if not isinstance(last, dict):
        return None
    bid, ask = last.get("bid"), last.get("ask")
    if not isinstance(bid, dict) or not isinstance(ask, dict):
        return None
    bid_close, ask_close = _number(bid.get("close")), _number(ask.get("close"))
    price = _number(reference) or bid_close
    if bid_close is None or ask_close is None or not price:
        return None
    if bid_close <= 0 or ask_close <= 0 or ask_close < bid_close:
        return None
    return round((ask_close - bid_close) / price * 100.0, 6)


def commission_pct_from_deals(deals: Any, notional: float | None) -> float | None:
    """Commission the account was actually charged, as a percent of the notional.

    Only deals that carry a commission field count. An empty list is not a zero
    commission: it is no evidence, and no evidence returns None.
    """
    if not isinstance(deals, list) or not deals:
        return None
    size = _number(notional)
    if not size or size <= 0:
        return None
    charged = 0.0
    seen = 0
    for deal in deals:
        if not isinstance(deal, dict):
            continue
        commission = _number(deal.get("commission"))
        if commission is None:
            continue
        charged += abs(commission)
        seen += 1
    if seen == 0:
        return None
    return round(charged / size * 100.0, 6)


def describe(*, spread_pct: float | None = None,
             commission_pct: float | None = None) -> dict[str, Any]:
    """The cost of one trade, with the basis that produced it.

    A cost is the sum of what was observed and nothing else. The basis travels with
    the number so a reader can tell a fully observed cost from a partial one.
    """
    spread = _number(spread_pct)
    commission = _number(commission_pct)
    known = [value for value in (spread, commission) if value is not None]
    if spread is not None and commission is not None:
        basis = SPREAD_AND_COMMISSION
    elif spread is not None:
        basis = SPREAD_ONLY
    elif commission is not None:
        basis = COMMISSION_ONLY
    else:
        basis = UNOBSERVED
    return {
        "spread_pct": spread,
        "commission_pct": commission,
        "cost_pct": round(sum(known), 6) if known else None,
        "basis": basis,
    }


def net_result(result_pct: float | None, cost_pct: float | None) -> float | None:
    """The result after cost, or None when either side is unknown.

    Subtracting nothing from an unknown cost would quietly turn a gross number into a
    net one, which is the mistake this module exists to prevent.
    """
    result = _number(result_pct)
    cost = _number(cost_pct)
    if result is None or cost is None:
        return None
    return round(result - cost, 6)


# A candidate whose round-trip cost exceeds a fifth of the risk it is taking is not a trade,
# it is a donation: a fifth of the edge is gone before the market moves. This is the line the
# eligibility rule uses, and it is deliberately instrument- and timeframe-independent so it
# does not need a metals list or a per-frame exception - a wide spread is a wide spread
# wherever it appears.
MAX_COST_PER_R = 0.20


def cost_per_r(spread_pct: Any, entry: Any, stop_loss: Any) -> float | None:
    """The round-trip cost as a fraction of the risk, from the row's own numbers.

    Cost per R, not per cent: 0.20 means the spread eats a fifth of what the trade can lose.
    Returns None when it cannot be computed - an unobserved spread or a zero stop distance
    is not a cheap trade, it is an unmeasured one.
    """
    cost = _number(spread_pct)
    entry_value = _number(entry)
    stop_value = _number(stop_loss)
    if cost is None or entry_value is None or stop_value is None or entry_value == 0:
        return None
    risk_pct = abs(entry_value - stop_value) / abs(entry_value) * 100.0
    if risk_pct <= 0:
        return None
    return round(abs(cost) / risk_pct, 4)
