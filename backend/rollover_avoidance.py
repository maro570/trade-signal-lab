"""Go flat before the rollover when one night of swap costs more than the round trip.

Measured 2026-12-22 (issue #285): on four of the eleven instruments whose spread the app has
measured, one night of swap is larger than the spread paid to close and reopen around the
daily rollover. Gold 47.39 against 25.75, USDJPY 8.85 against 4.80, EURUSD 5.70 against 4.93,
GBPJPY 10.96 against 10.11, dollars per lot. On the other seven it is the reverse - USDCHF
13.39 against 16.20, USDCAD 6.05 against 16.10 - so flattening there costs money and must not
be done.

That measurement used a third-party reading of the broker's swap schedule. It is a hypothesis,
not the number this rule acts on: the decision here is computed from the account's own
`swap_long` / `swap_short` for the position's symbol, and where the account has no value the
rule does nothing and says so. A rule that guessed a swap would be paying a spread every night
on the strength of a table nobody verified.

Three deliberate limits:

* **Off unless switched on.** `TSL_ROLLOVER_AVOIDANCE` defaults to off, so merging this
  changes no behaviour until someone sets it.
* **Four symbols by default.** The allowlist is the four the measurement found. A symbol
  outside it is not touched even if its swap looks large, because the measurement that would
  justify it has not been made.
* **Entry logic is untouched.** This module only answers "flatten this open position now?".
  It never opens, sizes or blocks anything, and it never touches a position whose swap or
  cost is unmeasured.
"""
from __future__ import annotations

import os
import time
from typing import Any

ENV = "TSL_ROLLOVER_AVOIDANCE"

# The four instruments the 2026-12-22 measurement put above one round trip. Extend only with
# a measurement, never with an opinion.
DEFAULT_ALLOWED = frozenset({"XAUUSD", "USDJPY", "EURUSD", "GBPJPY"})

# How long before the rollover hour the position is flattened. The window is the same one the
# entry gate already avoids; flattening early enough to fill before the swap is booked.
DEFAULT_LEAD_MINUTES = 10

DEFAULT_ROLLOVER_HOUR_UTC = 21

# The third-party table this rule was derived from, dollars per lot per night, debit side only.
# It is a hypothesis. Where the account's own swap disagrees with it, the account wins and the
# disagreement is raised, because it is the only evidence on whether the table is usable at all.
TABLE_SWAP_PER_LOT = {
    "XAUUSD": ("BUY", 47.39),
    "USDJPY": ("SELL", 8.85),
    "EURUSD": ("BUY", 5.70),
    "GBPJPY": ("SELL", 10.96),
}

# How far the account's number may sit from the table before it counts as a contradiction.
TABLE_TOLERANCE = 0.20


def enabled(raw: str | None = None) -> bool:
    """Whether the rule may act. Off by default, and off for anything unrecognised."""
    value = os.getenv(ENV) if raw is None else raw
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def allowed_symbols(raw: str | None = None) -> frozenset[str]:
    """The symbols the rule may touch, upper-cased. Defaults to the four measured ones."""
    value = os.getenv("TSL_ROLLOVER_AVOIDANCE_SYMBOLS") if raw is None else raw
    if not str(value or "").strip():
        return DEFAULT_ALLOWED
    return frozenset(part.strip().upper() for part in str(value).split(",") if part.strip())


def multiplier_for(day_index: int, raw: Any) -> tuple[int, str]:
    """The broker's swap multiplier for one weekday, and how it was read.

    Exness returns `swap_multipliers` as a comma-separated list such as "0,0,1,0,0,0,3". The
    weekday order of that list is not documented anywhere the project can point at, so only a
    value greater than one is used - and then only to make the saving bigger. A zero or an
    unparseable list is treated as one, which can understate the saving but can never invent
    one.
    """
    if raw is None or raw == "":
        return 1, "no_multipliers"
    if isinstance(raw, (list, tuple)):
        parts = list(raw)
    else:
        parts = str(raw).replace(";", ",").split(",")
    if len(parts) != 7:
        return 1, "multipliers_not_seven:" + str(raw)[:24]
    try:
        value = int(float(str(parts[day_index]).strip()))
    except (TypeError, ValueError, IndexError):
        return 1, "multiplier_not_a_number:" + str(raw)[:24]
    if value <= 1:
        return 1, "multiplier_le_one"
    return value, "multiplier_used"


def swap_per_night_usd(rules: dict[str, Any] | None, direction: str | int,
                       lots: float, day_index: int) -> tuple[float | None, int, str]:
    """What one night of swap costs this position in account currency: (cost, multiplier, source).

    A credit (a positive broker swap) returns a negative cost, because the caller compares
    cost against the spread it would pay to flatten, and a credit means flattening throws
    money away. Unmeasured is None with the reason named, never zero.
    """
    if not isinstance(rules, dict):
        return None, 1, "unmeasured:no_instrument_rules"
    key = "swap_long" if str(direction).upper() in {"BUY", "LONG", "1"} or direction == 1 else "swap_short"
    raw = rules.get(key)
    if raw is None:
        return None, 1, f"unmeasured:no_{key}"
    try:
        per_lot = float(raw)
    except (TypeError, ValueError):
        return None, 1, f"unmeasured:{key}_not_a_number"
    try:
        size = float(lots)
    except (TypeError, ValueError):
        return None, 1, "unmeasured:no_volume"
    if size <= 0:
        return None, 1, "unmeasured:no_volume"
    multiplier, how = multiplier_for(day_index, rules.get("swap_multipliers"))
    # A negative broker swap is a debit, so the cost is its negation; a positive one is a credit
    # and comes back negative, which the caller reads as "flattening would throw money away".
    return -per_lot * size * multiplier, multiplier, f"account:{key}={raw};{how}"


def table_contradiction(symbol: str, direction: str | int, rules: dict[str, Any] | None,
                        lots: float, swap_usd: float | None) -> dict[str, Any] | None:
    """Where the account's swap contradicts the table this rule came from, and by how much.

    Returns None when there is nothing to say: no table row for the symbol, the position is on
    the other side from the row, or either number is unmeasured. A contradiction is a fact to
    raise, not a reason to change the decision - the decision already uses the account's number.
    """
    row = TABLE_SWAP_PER_LOT.get(str(symbol or "").upper())
    if row is None or swap_usd is None:
        return None
    side, per_lot = row
    wanted = "BUY" if str(direction).upper() in {"BUY", "LONG", "1"} or direction == 1 else "SELL"
    if wanted != side:
        return None
    try:
        size = float(lots)
    except (TypeError, ValueError):
        return None
    if size <= 0:
        return None
    account_per_lot = round(float(swap_usd) / size, 4)
    if abs(account_per_lot - per_lot) <= abs(per_lot) * TABLE_TOLERANCE:
        return None
    return {"symbol": str(symbol).upper(), "table_usd_per_lot": per_lot,
            "account_usd_per_lot": account_per_lot,
            "ratio": round(account_per_lot / per_lot, 3) if per_lot else None}


def decision(*, symbol: str, direction: str | int, lots: float,
             rules: dict[str, Any] | None, round_trip_cost_usd: float | None,
             now: int | None = None, lead_minutes: int = DEFAULT_LEAD_MINUTES,
             rollover_hour_utc: int = DEFAULT_ROLLOVER_HOUR_UTC,
             allowed: frozenset[str] | None = None, on: bool | None = None) -> dict[str, Any]:
    """Flatten this position before the rollover, or hold it, with the reason and the numbers.

    The comparison is deliberately strict: the night's swap must be larger than the round trip
    it costs to get out and back in, otherwise there is nothing to save and the position is
    left alone. Every unmeasured input returns a hold, never a guess.
    """
    moment = int(now or time.time())
    symbol = str(symbol or "").upper()
    switch = enabled() if on is None else bool(on)
    allow = allowed_symbols() if allowed is None else frozenset(allowed)
    base = {"symbol": symbol, "at": moment, "rollover_hour_utc": int(rollover_hour_utc),
            "lead_minutes": int(lead_minutes)}
    if not switch:
        return {**base, "flatten": False, "reason": "rule_off", "saving_usd": None}
    if symbol not in allow:
        return {**base, "flatten": False, "reason": "symbol_not_in_measured_set",
                "allowed": sorted(allow), "saving_usd": None}
    cost = None
    try:
        cost = abs(float(round_trip_cost_usd)) if round_trip_cost_usd is not None else None
    except (TypeError, ValueError):
        cost = None
    if cost is None:
        return {**base, "flatten": False, "reason": "unmeasured:round_trip_cost",
                "saving_usd": None}
    day_index = (moment // 86400 + 3) % 7  # 1970-01-01 was a Thursday; 0 = Monday
    swap, multiplier, source = swap_per_night_usd(rules, direction, lots, day_index)
    contradiction = table_contradiction(symbol, direction, rules, lots, swap)
    if swap is None:
        return {**base, "flatten": False, "reason": source, "saving_usd": None,
                "contradiction": None}
    if swap <= 0:
        return {**base, "flatten": False, "reason": "swap_is_a_credit", "contradiction": contradiction,
                "swap_usd": round(swap, 4), "multiplier": multiplier, "source": source,
                "saving_usd": None}
    seconds_into_day = moment % 86400
    minutes_to_rollover = (int(rollover_hour_utc) * 60) - (seconds_into_day // 60)
    if minutes_to_rollover < 0:
        minutes_to_rollover += 24 * 60
    inside = minutes_to_rollover <= int(lead_minutes)
    saving = round(swap - cost, 4)
    return {**base, "flatten": bool(inside and swap > cost), "contradiction": contradiction,
            "reason": ("flatten_before_rollover" if inside and swap > cost else
                       "outside_window" if not inside else "swap_not_larger_than_round_trip"),
            "swap_usd": round(swap, 4), "round_trip_usd": round(cost, 4),
            "saving_usd": saving, "multiplier": multiplier, "source": source,
            "minutes_to_rollover": int(minutes_to_rollover)}
