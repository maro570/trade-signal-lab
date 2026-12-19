"""What a trade costs, all of it, from what was observed.

trade_cost.py priced the spread and, when the account supplied it, the commission. That
was enough to show a spread eating a move, and not enough to price a trade held for days:
a position carried over nights pays swap, and an order filled away from the price it was
decided at pays slippage. Both are money out of the account and neither appears in a
spread.

Every component here is observed or absent, never assumed. A cost is the sum of what was
observed and nothing else, and the basis travels with the number so a reader can tell a
fully observed cost from a partial one. Where a component is missing the total is still
reported, with the missing component named - the alternative, substituting a configured
number, would make the ledger look precise while being wrong.

Realised, not median: the median cost of a set of trades is not what the account paid. A
median hides both the wide-spread hours and their frequency, and a strategy's net result
is the sum of what it actually paid. `realised` therefore reports the mean and the total,
and keeps the median beside them only as a diagnostic of the distribution.
"""
from __future__ import annotations

import math
from typing import Any, Iterable

COMPONENTS = ("spread", "commission", "swap", "slippage")
ALL_IN = "all_in_observed"
PARTIAL = "all_in_partial"
UNOBSERVED = "unobserved"


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def describe_all_in(*, spread_pct: Any = None, commission_pct: Any = None,
                    swap_pct: Any = None, slippage_pct: Any = None) -> dict[str, Any]:
    """The cost of one trade across every component, with the basis that produced it.

    Each argument is a percent of notional. Slippage is signed by nature (a fill can be
    better than the decision price), so it is carried as given and its sign is kept; a
    favourable fill is a negative cost, not a zero.
    """
    values = {"spread": _number(spread_pct), "commission": _number(commission_pct),
              "swap": _number(swap_pct), "slippage": _number(slippage_pct)}
    observed = [name for name in COMPONENTS if values[name] is not None]
    missing = [name for name in COMPONENTS if values[name] is None]
    total = round(sum(values[name] for name in observed), 6) if observed else None
    if not observed:
        basis = UNOBSERVED
    elif missing:
        basis = PARTIAL
    else:
        basis = ALL_IN
    return {
        "spread_pct": values["spread"],
        "commission_pct": values["commission"],
        "swap_pct": values["swap"],
        "slippage_pct": values["slippage"],
        "cost_pct": total,
        "basis": basis,
        "observed_components": observed,
        "missing_components": missing,
    }


def swap_pct_from_deals(swap_total: Any, notional: Any) -> float | None:
    """Swap the account was actually charged, as a percent of the notional.

    Taken from settled swap-fee deals, not from a published rate table: the account's own
    charge already includes the broker's multiplier and the account's currency, and a rate
    table would have to be re-derived for both. An empty or non-finite input is no
    evidence and returns None.
    """
    total = _number(swap_total)
    size = _number(notional)
    if total is None or not size or size <= 0:
        return None
    return round(abs(total) / size * 100.0, 6)


def swap_estimate_pct(mean_swap_per_night: Any, nights: int, notional: Any) -> float | None:
    """The swap a planned trade should expect, from what one night has cost before.

    The estimate is linear in nights because that is how the charge accrues, and it is
    returned with the same `None` discipline: no history per night is no estimate.
    """
    per_night = _number(mean_swap_per_night)
    size = _number(notional)
    if per_night is None or not size or size <= 0 or not isinstance(nights, int) or nights < 0:
        return None
    return round(abs(per_night) * nights / size * 100.0, 6)


def slippage_pct(decision_price: Any, fill_price: Any, direction: str) -> float | None:
    """Adverse slippage of a fill against the price the order was decided at.

    Positive when the fill was worse than the decision (paid more on a buy, received less
    on a sell), negative when it was better. Unobserved prices return None rather than 0:
    a fill we cannot compare is not a fill that slipped nothing.
    """
    decided = _number(decision_price)
    filled = _number(fill_price)
    side = str(direction or "").upper()
    if decided is None or filled is None or decided <= 0 or filled <= 0:
        return None
    if side == "BUY":
        return round((filled - decided) / decided * 100.0, 6)
    if side == "SELL":
        return round((decided - filled) / decided * 100.0, 6)
    return None


def cost_per_r(cost_pct: Any, entry: Any, stop_loss: Any) -> float | None:
    """The all-in cost as a fraction of the risk the trade is taking, from its own numbers."""
    cost = _number(cost_pct)
    entry_value = _number(entry)
    stop_value = _number(stop_loss)
    if cost is None or entry_value is None or stop_value is None or entry_value == 0:
        return None
    risk_pct = abs(entry_value - stop_value) / abs(entry_value) * 100.0
    if risk_pct <= 0:
        return None
    return round(abs(cost) / risk_pct, 4)


def realised(rows: Iterable[dict[str, Any]], key: str = "cost_pct") -> dict[str, Any]:
    """What a set of trades actually paid: mean and total, with the median as a diagnostic.

    `rows` are cost descriptions as `describe_all_in` returns them, or any mapping that
    carries the named key. Rows whose cost is unobserved are counted and excluded from the
    mean rather than treated as zero.
    """
    values: list[float] = []
    unobserved = 0
    by_basis: dict[str, int] = {}
    component_totals = {name: 0.0 for name in COMPONENTS}
    component_counts = {name: 0 for name in COMPONENTS}
    for row in rows:
        if not isinstance(row, dict):
            unobserved += 1
            continue
        basis = str(row.get("basis") or "")
        if basis:
            by_basis[basis] = by_basis.get(basis, 0) + 1
        value = _number(row.get(key))
        if value is None:
            unobserved += 1
            continue
        values.append(value)
        for name in COMPONENTS:
            component = _number(row.get(name + "_pct"))
            if component is not None:
                component_totals[name] += component
                component_counts[name] += 1
    if not values:
        return {"n": 0, "unobserved": unobserved, "by_basis": by_basis,
                "mean_cost_pct": None, "total_cost_pct": None, "median_cost_pct": None,
                "component_mean_pct": {name: None for name in COMPONENTS}}
    ordered = sorted(values)
    middle = len(ordered) // 2
    median = (ordered[middle] if len(ordered) % 2
              else (ordered[middle - 1] + ordered[middle]) / 2.0)
    return {
        "n": len(values),
        "unobserved": unobserved,
        "by_basis": by_basis,
        "mean_cost_pct": round(sum(values) / len(values), 6),
        "total_cost_pct": round(sum(values), 6),
        "median_cost_pct": round(median, 6),
        "component_mean_pct": {
            name: (round(component_totals[name] / component_counts[name], 6)
                   if component_counts[name] else None)
            for name in COMPONENTS
        },
    }
