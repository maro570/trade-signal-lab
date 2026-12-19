"""All-in cost per trade, built from published Exness Standard-account figures.

Source: ibfxw.com/en/spreads/exness/, spreads sampled from the broker's MT4/MT5 servers every
5 minutes, 24-hour average/low/high, updated 2026-12-19 12:23 UTC. Swap is USD per standard lot
per night. Standard accounts carry no commission: the spread is the whole trading cost.

Why this source: it is an average of the realised spread distribution rather than a median or a
minimum, which is what the frozen spec asks for, and it agrees with the record's own measured
1h spreads (record implied EURUSD 0.49 pip / GBPUSD 0.60 / XAUUSD 0.2198 against published
24h averages 0.69 / 0.82 / 0.2000 - the record's medians sit below the realised average exactly
as a right-skewed spread distribution predicts).
"""
from __future__ import annotations

# pip size in price units, and USD notional per 1.00 lot, for each of the five slots.
SPEC = {
    "EURUSD": {"pip": 0.0001, "lot_notional": 100_000.0, "avg_spread_pips": 0.69,
               "swap_long": -5.70, "swap_short": 0.00},
    "GBPUSD": {"pip": 0.0001, "lot_notional": 100_000.0, "avg_spread_pips": 0.82,
               "swap_long": -2.10, "swap_short": -0.50},
    "USDJPY": {"pip": 0.01, "lot_notional": 100_000.0, "avg_spread_pips": 1.06,
               "swap_long": 0.00, "swap_short": -8.84},
    "AUDUSD": {"pip": 0.0001, "lot_notional": 100_000.0, "avg_spread_pips": 0.90,
               "swap_long": 0.00, "swap_short": -1.90},
    "XAUUSD": {"pip": 1.0, "lot_notional": 100.0, "avg_spread_pips": 0.2000,
               "swap_long": -46.83, "swap_short": 0.00},
}
COMMISSION_USD_PER_LOT = 0.0     # Exness Standard: spread-only, no separate commission
SLIPPAGE_SPREAD_MULTIPLE = 0.25  # assumption, labelled: no historical slippage series exists
ROLLOVER_UTC_HOUR = 21           # Exness server rollover 00:00 GMT+3
TRIPLE_SWAP_WEEKDAY = 2          # Wednesday, per the same source


def spread_price(inst: str) -> float:
    s = SPEC[inst]
    return s["avg_spread_pips"] * s["pip"]


def slippage_price(inst: str, multiple: float = SLIPPAGE_SPREAD_MULTIPLE) -> float:
    return spread_price(inst) * multiple


def swap_price(inst: str, side: str, entry_ts: int, exit_ts: int, price: float) -> float:
    """Swap charged for holding across the daily rollover, in price units.

    A 3-bar hold pays at most one night's swap, and only when the position is open across
    21:00 UTC. Wednesday carries triple, per the same source.
    """
    import datetime
    s = SPEC[inst]
    start = datetime.datetime.fromtimestamp(entry_ts, datetime.timezone.utc)
    end = datetime.datetime.fromtimestamp(exit_ts, datetime.timezone.utc)
    nights = 0
    day = start.replace(minute=0, second=0, microsecond=0)
    while day <= end:
        roll = day.replace(hour=ROLLOVER_UTC_HOUR)
        if start < roll <= end:
            nights += 3 if day.weekday() == TRIPLE_SWAP_WEEKDAY else 1
        day += datetime.timedelta(days=1)
    if nights == 0:
        return 0.0
    usd = s["swap_long"] if side == "BUY" else s["swap_short"]
    per_night_price = abs(usd) / s["lot_notional"]
    if inst == "USDJPY":
        per_night_price = per_night_price * price   # USD amount -> JPY price units
    return per_night_price * nights * (1 if usd <= 0 else -1)


def all_in_price(inst: str, side: str, entry_ts: int, exit_ts: int, price: float,
                 slippage_multiple: float = SLIPPAGE_SPREAD_MULTIPLE,
                 include_slippage: bool = True) -> dict:
    spread = spread_price(inst)
    slip = slippage_price(inst, slippage_multiple) if include_slippage else 0.0
    swap = swap_price(inst, side, entry_ts, exit_ts, price)
    commission = COMMISSION_USD_PER_LOT / SPEC[inst]["lot_notional"]
    if inst == "USDJPY":
        commission = commission * price
    return {"spread": spread, "slippage": slip, "swap": swap, "commission": commission,
            "total": spread + slip + swap + commission}
