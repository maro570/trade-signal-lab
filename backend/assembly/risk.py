"""The risk layer: the stop floor, the volatility size and the all-in cost.

This is the part of the course review that survived measurement, and it is the part that is
allowed to say no. From docs/COST_FLOOR_AND_VOL_SIZING_RESULT.md: of everything the courses
taught, two rules changed the outcome after real costs - refuse an entry whose stop sits
closer than eight times the measured round-trip cost, and size the trade from the instrument's
own volatility instead of a fixed amount. Everything else the courses taught failed its
pre-registered test, and the failure is recorded in the repository, not quietly dropped.

Three rules, stated as implemented:

1. Stop distance. The stop is two ATR(14) away from the entry. ATR is measured on the same
   candles the decision was made from, so a quiet instrument gets a tight stop and a violent
   one gets a wide stop without anyone choosing a number by hand.
2. Volatility size. The risk budget is a fixed percentage of equity, and the position is sized
   so that the stop distance is exactly that budget. Wide stop, smaller position; tight stop,
   larger one. This is what makes a $500 demo account and a $50,000 account risk the same
   fraction on the same signal.
3. All-in cost. Spread, commission, swap and slippage are added when they were measured, and
   the basis is reported beside the total. A missing component is named as missing. An
   unmeasured cost never becomes zero, because zero is the value that makes a losing rule
   look profitable.

The floor itself lives in entry_gates.stop_distance_floor, so there is one implementation of
the eight-times rule in the codebase and this module does not restate it.
"""
from __future__ import annotations

import os
from typing import Any, Iterable

import all_in_cost
import entry_gates

STOP_ATR_MULTIPLE = float(os.getenv("TSL_ASSEMBLY_STOP_ATR_MULTIPLE", "2.0"))
RISK_PERCENT = float(os.getenv("TSL_ASSEMBLY_RISK_PERCENT", "0.5"))
MIN_COST_SAMPLES = 1


def measured_cost(instrument: str, timeframe: str | None = None, *,
                  spread_pct: Any = None, source: str | None = None) -> dict[str, Any]:
    """The cost this system has actually measured for this instrument, or the reason it has none.

    A spread handed in by the caller wins, because it was measured a moment ago on the quote
    that the decision is being made from. Otherwise the journal's own cost store is read. When
    neither exists the result carries `cost_pct: None` and `basis: unobserved`; a caller that
    treats that as zero is the bug this design is meant to make impossible.
    """
    import assembly.journal as journal  # local import: the journal owns its own path

    if spread_pct is not None:
        value = all_in_cost._number(spread_pct)
        if value is not None:
            return all_in_cost.describe_all_in(spread_pct=value) | {
                "source": source or "caller_quote"}
    stored = journal.latest_cost(instrument, timeframe)
    if stored and stored.get("spread_pct") is not None:
        return all_in_cost.describe_all_in(spread_pct=stored["spread_pct"]) | {
            "source": "journal:" + str(stored.get("source", "unknown")),
            "measured_at": stored.get("at"),
        }
    described = all_in_cost.describe_all_in()
    described["source"] = "unmeasured"
    return described


def stop_distance_pct(atr_pct: Any, multiple: float | None = None) -> float | None:
    """Two ATR as a percent of price, or None when ATR was not measured."""
    value = all_in_cost._number(atr_pct)
    if value is None or value <= 0:
        return None
    return round(value * (STOP_ATR_MULTIPLE if multiple is None else float(multiple)), 6)


def volatility_size(equity: Any, risk_pct: Any, entry: Any, stop_pct: Any) -> dict[str, Any]:
    """Size the position so the stop costs exactly the risk budget.

    Units, not lots: the contract size that turns units into Exness lots is an account fact,
    and this module refuses to invent it. When the account is connected the caller can convert
    `units` with the broker's own contract specification; until then the notional and the
    risk amount are the honest numbers to show.
    """
    account = all_in_cost._number(equity)
    percent = all_in_cost._number(risk_pct)
    price = all_in_cost._number(entry)
    stop = all_in_cost._number(stop_pct)
    if account is None or percent is None or price is None or stop is None or stop <= 0 or price <= 0:
        return {"units": None, "notional": None, "risk_amount": None,
                "stop_distance": None, "reason": "sizing_inputs_unmeasured",
                "formula": "units = (equity x risk_pct) / stop_distance"}
    risk_amount = account * percent / 100.0
    stop_distance = price * stop / 100.0
    units = risk_amount / stop_distance if stop_distance > 0 else None
    return {
        "units": round(units, 6) if units is not None else None,
        "notional": round(units * price, 2) if units is not None else None,
        "risk_amount": round(risk_amount, 4),
        "stop_distance": round(stop_distance, 8),
        "risk_pct": percent,
        "formula": "units = (equity x risk_pct) / stop_distance",
        "note": "units are converted to lots only with the account's contract specification",
    }


def assess(direction: str, candles: Iterable[Any], *, entry: Any, atr_pct: Any,
           equity: Any = None, risk_pct: Any = None, spread_pct: Any = None,
           instrument: str = "", timeframe: str | None = None,
           recent_spreads: Iterable[Any] | None = None,
           timestamp: int | None = None) -> dict[str, Any]:
    """One risk verdict for one candidate: gates, cost, size, and the reasons in between."""
    bars = list(candles)
    cost = measured_cost(instrument, timeframe, spread_pct=spread_pct)
    stop = stop_distance_pct(atr_pct)
    gates = entry_gates.evaluate(
        direction, bars,
        spread_pct=spread_pct if spread_pct is not None else None,
        recent_spreads=recent_spreads,
        timestamp=timestamp,
        stop_pct=stop,
        round_trip_cost_pct=cost.get("cost_pct"),
    )
    sizing = volatility_size(equity, risk_pct if risk_pct is not None else RISK_PERCENT,
                             entry, stop)
    cost_per_r = all_in_cost.cost_per_r(cost.get("cost_pct"), entry,
                                        entry * (1 - stop / 100.0) if stop else None)
    return {
        **gates,
        "cost": cost,
        "cost_pct": cost.get("cost_pct"),
        "cost_basis": cost.get("basis"),
        "cost_source": cost.get("source"),
        "cost_per_r": cost_per_r,
        "stop_pct": stop,
        "atr_pct": all_in_cost._number(atr_pct),
        "sizing": sizing,
        "stop_floor_k": entry_gates.stop_floor_k(),
        "execution": "analysis_only_no_orders_sent",
    }
