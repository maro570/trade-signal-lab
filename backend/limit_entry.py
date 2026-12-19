"""A limit instead of a market order, with the fills it misses counted.

A market order pays the spread on every entry. A limit placed one spread inside the market
price asks the market to pay it instead: the price has to come to us by exactly what the
crossing would have cost, and when it does the entry is a spread cheaper than the market
entry would have been. That is the whole rule, and it needs no parameter search - the
offset is the spread itself, which is the cost being avoided.

The catch is honest and is the point of this module: a limit that is never touched is a
trade that never happens, and a result computed from filled limits alone is a result
computed from the entries the market happened to favour. So every attempt is counted, the
misses are reported with their fill rate, and the move a missed entry would have captured
is measured beside the improvement the filled ones got. A limit study that reports only its
fills is a study of the winners.
"""
from __future__ import annotations

from typing import Any, Iterable

LIMIT_OFFSET_SPREADS = 1.0


def limit_price(direction: str, market_price: Any, spread_pct: Any,
                offset_spreads: float = LIMIT_OFFSET_SPREADS) -> float | None:
    """The limit price one spread inside the market, or None when the spread is unknown.

    An unknown spread is not a zero spread: a limit at the market price would be a market
    order wearing a limit's name, so it returns None and the caller must not send one.
    """
    side = str(direction or "").upper()
    try:
        price = float(market_price)
        spread = float(spread_pct)
    except (TypeError, ValueError):
        return None
    if side not in {"BUY", "SELL"} or price <= 0 or spread <= 0 or offset_spreads <= 0:
        return None
    distance = price * (spread / 100.0) * offset_spreads
    return round(price - distance if side == "BUY" else price + distance, 10)


def fills(direction: str, limit: Any, bar: Any) -> bool | None:
    """Whether one bar traded through the limit price.

    A buy fills when the bar's low reaches the limit, a sell when its high does. `None`
    when the bar or the limit cannot be read - an unreadable bar is not a miss.
    """
    side = str(direction or "").upper()
    get = (lambda name: bar.get(name)) if isinstance(bar, dict) else (lambda name: getattr(bar, name, None))
    try:
        price = float(limit)
        low = float(get("low"))
        high = float(get("high"))
    except (TypeError, ValueError):
        return None
    if side == "BUY":
        return low <= price
    if side == "SELL":
        return high >= price
    return None


def improvement_pct(direction: str, limit: Any, market_price: Any) -> float | None:
    """How much better the limit entry is than the market entry, in percent of price."""
    side = str(direction or "").upper()
    try:
        limit_price_value = float(limit)
        market = float(market_price)
    except (TypeError, ValueError):
        return None
    if side not in {"BUY", "SELL"} or market <= 0:
        return None
    move = market - limit_price_value if side == "BUY" else limit_price_value - market
    return round(move / market * 100.0, 6)


def measure(attempts: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Fill rate, mean improvement on fills, and the move the misses gave up.

    Each attempt carries `filled` (bool or None), `improvement_pct` and `missed_move_pct`.
    Unreadable attempts are counted as unmeasured, never as misses.
    """
    filled = 0
    missed = 0
    unmeasured = 0
    improvements: list[float] = []
    missed_moves: list[float] = []
    for attempt in attempts:
        if not isinstance(attempt, dict):
            unmeasured += 1
            continue
        outcome = attempt.get("filled")
        if outcome is True:
            filled += 1
            value = attempt.get("improvement_pct")
            if isinstance(value, (int, float)):
                improvements.append(float(value))
        elif outcome is False:
            missed += 1
            value = attempt.get("missed_move_pct")
            if isinstance(value, (int, float)):
                missed_moves.append(float(value))
        else:
            unmeasured += 1
    decided = filled + missed
    return {
        "attempts": decided + unmeasured,
        "filled": filled,
        "missed": missed,
        "unmeasured": unmeasured,
        "fill_rate_pct": round(100.0 * filled / decided, 2) if decided else None,
        "mean_improvement_pct": (round(sum(improvements) / len(improvements), 6)
                                 if improvements else None),
        "mean_missed_move_pct": (round(sum(missed_moves) / len(missed_moves), 6)
                                 if missed_moves else None),
    }
