"""Size the position by volatility, so every trade risks the same fraction of the account.

The app sizes a trade by a fixed notional (`position_value`): the same hundred units on
EURUSD and on GBPJPY. The stop is 1.5 x ATR, so the dollars at risk are the notional times
the stop distance, and that distance is the instrument's volatility. A fixed notional
therefore risks whatever the instrument happens to be doing: more on the fast one, less on
the calm one, and more still on both when the session turns. The account's drawdown is then
set by whichever instruments were fastest, which is a decision nobody made.

The rule here is the one every risk module in the courses teaches and the trend literature
sizes with: risk per trade = base risk x (target volatility / realised volatility), capped.
Realised volatility is ATR(14) as a fraction of the close, the same measure the stop itself
is built from, so the multiplier and the stop cannot disagree about what volatility is. The
target is the instrument's own median ATR over its last 250 bars, which makes the multiplier
frame-independent and leaves the average position at the size it would have had anyway: the
trade that comes out bigger is the calm one, and the total exposure across a run is not
silently increased by a rule meant to spread it.

The cap is [0.5, 2.0]. It is there because a volatility ratio has no natural bound - one
quiet instrument next to one news-driven bar can produce a factor of five - and a sizing
rule that can multiply a position by five is a leverage decision disguised as a risk rule.
Half and double are the two multiples at which the position is still recognisably the one
that was approved.

An unmeasured instrument is not resized: fewer than 60 bars of history returns a multiplier
of 1.0 and says so, because a rule that guessed a target from a handful of bars would move
every position on the strength of nothing. A candidate that has already been approved carries
its multiplier rather than recomputing it, so the lot the user approved is the lot that is
sent; only a candidate without one is measured fresh.
"""
from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Iterable

import entry_gates

ATR_PERIOD = 14
TARGET_WINDOW = 250
MIN_WINDOW = 60
MIN_MULTIPLIER = 0.5
MAX_MULTIPLIER = 2.0
_QUANT = Decimal("0.01")


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    return (ordered[middle] if len(ordered) % 2
            else (ordered[middle - 1] + ordered[middle]) / 2.0)


def _amount(value: Any) -> Decimal | None:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not amount.is_finite() or amount <= 0:
        return None
    return amount


def _fmt(amount: Decimal) -> str:
    return format(amount.quantize(_QUANT, rounding=ROUND_HALF_UP), "f")


def multiplier_for(realised_atr_pct: Any, target_atr_pct: Any, *,
                   floor: float = MIN_MULTIPLIER,
                   cap: float = MAX_MULTIPLIER) -> tuple[float, str]:
    """The capped volatility ratio, and which end of the cap bound it.

    One implementation, used by the sizing layer and by the study that measures it, so the
    number in the document and the number the app trades cannot drift apart.
    """
    try:
        realised = float(realised_atr_pct)
        target = float(target_atr_pct)
    except (TypeError, ValueError):
        return 1.0, "none"
    if not (realised > 0) or not (target > 0) or not math.isfinite(realised) or not math.isfinite(target):
        return 1.0, "none"
    ratio = target / realised
    if ratio < floor:
        return float(floor), "floor"
    if ratio > cap:
        return float(cap), "cap"
    return round(ratio, 10), "none"


def volatility_plan(candles: Iterable[Any], base_position_value: Any, *,
                    carried: Any = None, period: int = ATR_PERIOD,
                    window: int = TARGET_WINDOW, min_window: int = MIN_WINDOW,
                    floor: float = MIN_MULTIPLIER,
                    cap: float = MAX_MULTIPLIER) -> dict[str, Any]:
    """The position value to use, and the volatility ratio that produced it.

    `carried` is a multiplier an approved candidate already has. When it is present and
    usable it is reused unchanged, because re-deriving it from fresher bars at send time
    would send a lot the user did not approve.
    """
    base = _amount(base_position_value)
    if base is None:
        raise ValueError("position_value_must_be_a_positive_amount")
    if not (0 < floor <= cap):
        raise ValueError("vol_sizing_bounds_invalid")

    def build(multiplier: float, *, measured: bool, basis: str, reason: str,
              atr_pct: float | None = None, target_pct: float | None = None,
              samples: int = 0, clamped: str = "none") -> dict[str, Any]:
        bounded = min(max(float(multiplier), floor), cap)
        if float(multiplier) < floor:
            clamped = "floor"
        elif float(multiplier) > cap:
            clamped = "cap"
        return {
            "gate": "vol_sizing",
            "measured": measured,
            "basis": basis,
            "reason": reason,
            "base_position_value": _fmt(base),
            "position_value": _fmt(base * Decimal(str(bounded))),
            "multiplier": round(bounded, 4),
            "atr_pct": None if atr_pct is None else round(atr_pct, 6),
            "target_atr_pct": None if target_pct is None else round(target_pct, 6),
            "window": int(window),
            "samples": int(samples),
            "floor": float(floor),
            "cap": float(cap),
            "clamped": clamped,
            "rule": "risk = base risk x (target volatility / realised volatility), capped",
        }

    if carried is not None and str(carried).strip() != "":
        try:
            approved = float(carried)
        except (TypeError, ValueError):
            approved = None
        if approved is not None and math.isfinite(approved) and approved > 0:
            return build(approved, measured=True, basis="carried_from_approval",
                         reason="", samples=0)

    series = entry_gates.atr_percent_series(candles, period)
    if len(series) < min_window:
        return build(1.0, measured=False, basis="unmeasured",
                     reason="volatility_history_short:%d_of_%d" % (len(series), min_window),
                     samples=len(series))
    current = series[-1]
    target = _median(series[-window:])
    if not current or current <= 0 or not target or target <= 0:
        return build(1.0, measured=False, basis="unmeasured",
                     reason="volatility_unavailable", samples=len(series))
    multiplier, clamped = multiplier_for(current, target, floor=floor, cap=cap)
    return build(multiplier, measured=True, basis="measured", reason="",
                 atr_pct=current, target_pct=target, samples=len(series), clamped=clamped)
