"""Hold a position for days, not hours.

A round trip's cost is paid once per trade, so what turns a small cost into the whole
result is the number of trades a year. At roughly 2,000 entries a year a spread of a few
hundredths of a percent per trade is about 0.45 Sharpe a year, which is the size of the
gross result the forecast produces. A better forecast does not fix that; trading it less
does. The same forecast, acted on once and held for days, pays the spread once instead of
once an hour.

So the horizon belongs to the system, not to a frame. It is measured in days because days
are what the owner trades and what the broker charges swap against, and it is converted to
a bar count only where a bar count is needed. Three days is the default: one day is short
enough that a single news day decides the trade, and a week is long enough that the
forecast's own decay would be unmeasured. Three sits between the two.

The module is deliberately pure. It answers what the horizon is, how many bars that is on
a frame, how many nights of swap it carries, when the position is due out, and whether an
instrument has already been entered inside the window - and it never decides a direction
or a size.
"""
from __future__ import annotations

import math
import os

from timeframe_catalog import bars_per_day

ENV = "TSL_HOLDING_HORIZON_DAYS"
DEFAULT_HOLDING_DAYS = 3
MIN_HOLDING_DAYS = 1
MAX_HOLDING_DAYS = 30


def horizon_days(raw: str | int | None = None) -> int:
    """The configured horizon in days, validated.

    A malformed value raises rather than falling back to the default: a typo that silently
    reverted the horizon to three days would look like the setting had no effect, and the
    setting is the difference between paying the spread once and paying it every hour.
    """
    value = os.getenv(ENV) if raw is None else raw
    if value is None or str(value).strip() == "":
        return DEFAULT_HOLDING_DAYS
    try:
        days = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError("holding_horizon_days_not_an_integer:" + str(value)[:16]) from None
    if days < MIN_HOLDING_DAYS or days > MAX_HOLDING_DAYS:
        raise ValueError("holding_horizon_days_out_of_range:%d" % days)
    return days


def bars_for(timeframe: str, days: int) -> int:
    """How many bars of this frame a horizon of `days` spans, rounded up.

    Rounded up because a horizon that ends mid-bar is not a horizon: the position is held
    to the close of the bar the horizon reaches into.
    """
    if timeframe not in ("1m", "5m", "15m", "1h", "4h"):
        raise ValueError("holding_horizon_timeframe_unsupported:" + str(timeframe))
    if days < MIN_HOLDING_DAYS:
        raise ValueError("holding_horizon_days_out_of_range:%d" % days)
    return int(math.ceil(bars_per_day(timeframe) * days))


def nights(days: int) -> int:
    """The nights of swap a position held `days` days carries.

    One charge per day held, which is how the broker settles swap; a position closed
    inside the same day carries none.
    """
    if days < MIN_HOLDING_DAYS:
        raise ValueError("holding_horizon_days_out_of_range:%d" % days)
    return int(days)


def payload(timeframe: str, raw: str | int | None = None) -> dict:
    """The horizon as the API and the app show it, with the frame it is expressed on."""
    days = horizon_days(raw)
    return {
        "days": days,
        "timeframe": timeframe,
        "bars": bars_for(timeframe, days),
        "nights": nights(days),
        "source": "env" if (os.getenv(ENV) if raw is None else raw) not in (None, "") else "default",
        "exit_rule": "time_exit_at_horizon_close",
        "min_holding_days": MIN_HOLDING_DAYS,
        "max_holding_days": MAX_HOLDING_DAYS,
    }


def exit_due_at(entry_timestamp: int, days: int) -> int:
    """The unix second at which a position entered at `entry_timestamp` is due out."""
    if not isinstance(entry_timestamp, int) or entry_timestamp <= 0:
        raise ValueError("holding_horizon_entry_timestamp_invalid")
    if days < MIN_HOLDING_DAYS:
        raise ValueError("holding_horizon_days_out_of_range:%d" % days)
    return entry_timestamp + days * 86400


def entered_recently(last_entry_timestamp: int | None, now_timestamp: int, days: int) -> bool:
    """Whether this instrument was already entered inside the horizon window.

    This is where the horizon bites in the live path: one entry per instrument per horizon,
    so a scan that runs every few minutes cannot re-enter the same instrument every cycle
    and pay the spread each time. An unknown or zero last entry is not a recent one.
    """
    if not isinstance(now_timestamp, int) or now_timestamp <= 0:
        raise ValueError("holding_horizon_now_timestamp_invalid")
    if days < MIN_HOLDING_DAYS:
        raise ValueError("holding_horizon_days_out_of_range:%d" % days)
    try:
        last = int(last_entry_timestamp or 0)
    except (TypeError, ValueError):
        return False
    if last <= 0:
        return False
    return 0 <= (now_timestamp - last) < days * 86400
