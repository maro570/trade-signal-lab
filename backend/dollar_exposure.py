"""Net dollar exposure across open positions, and the cap that stops one bet twice.

EURUSD and USDJPY are one bet on the dollar seen from two sides: long EURUSD is short
dollars, long USDJPY is long dollars. A two-instrument book can therefore hold two
positions that cancel, or two that double the same risk, and the position count says
nothing about which. This module answers the question in dollars, per account, from the
broker's own position list rather than from the app's intentions.

Sign convention: a position's dollar exposure is positive when the trade wins if the
dollar strengthens. That is the base currency being USD (USDJPY long), and negative when
the quote currency is USD (EURUSD long). A cross with neither leg in dollars contributes
nothing here, which is the honest reading: this cap is about the dollar, not about total
notional, and crosses are bounded by the volume and position caps instead.
"""
from __future__ import annotations

import os
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

EXPOSURE_CAP_ENV = "LIVE_AUTO_MAX_NET_USD_EXPOSURE_PCT"
# The primary rule is the same-side rule, not a notional cap: leverage makes a single 0.01
# lot on EURUSD about 110% of a $1,000 account in notional, so a notional ceiling low enough
# to be meaningful would refuse every trade. What actually doubles the risk is a second
# position on the same dollar side, and that is refused outright. A notional cap stays
# available for an operator who wants one, off by default (0 disables it).
DEFAULT_CAP_PCT = 0.0


def cap_pct() -> float:
    raw = os.getenv(EXPOSURE_CAP_ENV, str(DEFAULT_CAP_PCT)).strip()
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_CAP_PCT
    if value <= 0:
        return 0.0
    return min(1000.0, value)


def _dec(value: Any) -> Decimal | None:
    try:
        out = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return out if out.is_finite() else None


def dollar_sign(instrument: str) -> int:
    """+1 long-dollar exposure, -1 short-dollar, 0 when neither leg is the dollar."""
    symbol = str(instrument or "").strip().upper()
    if len(symbol) < 6:
        return 0
    base, quote = symbol[:3], symbol[3:6]
    if base == "USD" and quote != "USD":
        return 1
    if quote == "USD" and base != "USD":
        return -1
    return 0


def position_usd_exposure(position: dict[str, Any], usd_rates: dict[str, float] | None = None) -> Decimal:
    """Dollar exposure of one open position, in account-currency-free USD terms.

    The notional is volume x contract size x price for the pair's own quote currency, so a
    USDJPY position converts through its price and an EURUSD position is already in dollars.
    A position whose notional cannot be read contributes zero and is reported as unreadable
    by the caller rather than being guessed at.
    """
    symbol = str(position.get("instrument") or position.get("symbol") or "").upper()
    sign = dollar_sign(symbol)
    if sign == 0:
        return Decimal(0)
    volume = _dec(position.get("volume") or position.get("lots"))
    price = _dec(position.get("price") or position.get("entry_price") or position.get("open_price"))
    contract = _dec(position.get("contract_size") or 100000)
    if volume is None or price is None or contract is None:
        return Decimal(0)
    notional_quote = volume * contract * price
    if symbol[3:6] == "USD":
        # Notional is already in dollars.
        return sign * notional_quote
    # Base is USD (USDJPY): the notional is in the quote currency, so one unit of it is
    # 1/price dollars.
    return sign * (volume * contract)


def net_usd_exposure(positions: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """(net, long, short, unreadable) dollar exposure across the open book."""
    net = Decimal(0)
    long_usd = Decimal(0)
    short_usd = Decimal(0)
    unreadable = 0
    for position in positions or []:
        symbol = str(position.get("instrument") or position.get("symbol") or "").upper()
        if dollar_sign(symbol) == 0:
            continue
        exposure = position_usd_exposure(position)
        if exposure == 0:
            unreadable += 1
            continue
        net += exposure
        if exposure > 0:
            long_usd += exposure
        else:
            short_usd += -exposure
    return {"net": net, "long": long_usd, "short": short_usd, "unreadable": unreadable}


def check(positions: Iterable[dict[str, Any]], equity: Any, candidate: dict[str, Any] | None = None,
          cap: float | None = None, allow_same_side: bool = False) -> dict[str, Any]:
    """Whether the book, with [candidate] added, stays inside the dollar exposure cap.

    Fails closed on an unreadable equity: a cap that cannot be compared to the account is
    not a cap. A candidate is expressed the same way as a position (instrument, volume,
    price), so the check is the same arithmetic for the book and for the trade about to
    join it.

    `allow_same_side` turns off the same-side rule and nothing else. It exists for the demo
    exercise run, where the point is a sample: the rule refuses a second bet on the same
    dollar side whatever its size, which on a demo would stop the run at one position. The
    exercise journal counts correlated tickets as one idea, so the measurement keeps the
    thing the rule is protecting.
    """
    limit = cap_pct() if cap is None else float(cap)
    book = list(positions or [])
    current = net_usd_exposure(book)
    projected = current["net"]
    candidate_exposure = Decimal(0)
    same_side = False
    if candidate:
        candidate_exposure = position_usd_exposure(candidate)
        projected = current["net"] + candidate_exposure
        # The same-side rule: a candidate that bets the same way on the dollar as the book
        # already does is a second helping of one bet, whatever its size.
        if current["net"] != 0 and candidate_exposure != 0:
            same_side = (current["net"] > 0) == (candidate_exposure > 0)
    if same_side and not allow_same_side:
        return {"allowed": False, "reason": "net_usd_exposure_same_side",
                "cap_pct": limit, "cap_usd": None,
                "equity": str(equity) if equity is not None else None,
                "current_usd": str(current["net"].quantize(Decimal("0.01"))),
                "candidate_usd": str(candidate_exposure.quantize(Decimal("0.01"))),
                "projected_usd": str(projected.quantize(Decimal("0.01"))),
                "long_usd": str(current["long"].quantize(Decimal("0.01"))),
                "short_usd": str(current["short"].quantize(Decimal("0.01"))),
                "unreadable_positions": current["unreadable"]}
    if limit <= 0:
        return {"allowed": True, "reason": "", "cap_pct": 0.0, "cap_usd": None,
                "equity": str(equity) if equity is not None else None,
                "current_usd": str(current["net"].quantize(Decimal("0.01"))),
                "candidate_usd": str(candidate_exposure.quantize(Decimal("0.01"))),
                "projected_usd": str(projected.quantize(Decimal("0.01"))),
                "long_usd": str(current["long"].quantize(Decimal("0.01"))),
                "short_usd": str(current["short"].quantize(Decimal("0.01"))),
                "unreadable_positions": current["unreadable"]}
    equity_value = _dec(equity)
    if equity_value is None or equity_value <= 0:
        return {"allowed": False, "reason": "equity_unreadable_for_exposure_cap",
                "cap_pct": limit, "current_usd": None, "projected_usd": None,
                "candidate_usd": None, "equity": None}
    cap_value = equity_value * Decimal(str(limit)) / Decimal(100)
    allowed = abs(projected) <= cap_value
    return {
        "allowed": allowed,
        "reason": "" if allowed else "net_usd_exposure_cap_exceeded",
        "cap_pct": limit,
        "cap_usd": str(cap_value.quantize(Decimal("0.01"))),
        "equity": str(equity_value),
        "current_usd": str(current["net"].quantize(Decimal("0.01"))),
        "candidate_usd": str(candidate_exposure.quantize(Decimal("0.01"))),
        "projected_usd": str(projected.quantize(Decimal("0.01"))),
        "long_usd": str(current["long"].quantize(Decimal("0.01"))),
        "short_usd": str(current["short"].quantize(Decimal("0.01"))),
        "unreadable_positions": current["unreadable"],
    }
