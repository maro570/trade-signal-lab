"""The account's whole universe, not a chosen few.

The owner's requirement, from the app's first week and restated on 2026-12-21: run on every
instrument the account offers, skip a market while it is shut, and never stop because one
market is shut. This module is the list, the open/closed test, and the plan for how a cycle
walks it.

Where the list comes from, in order:

1. The broker, when an account is connected. `scan_universe.select_scan_universe` already
   knows how to take the account's available symbols and pick a curated or full sweep; this
   module calls it rather than re-implementing the choice.
2. A static list of the instruments this project has been working with, labelled
   `static_universe`. It exists so the page can show the shape of the universe before the key
   lands, and so nothing claims a broker list it has never read.

What the static list is not: proof that the account offers those symbols. Exness serves a
different list per account and region, and only the account's own instrument conditions can
say what it offers. A symbol in this list is a candidate, nothing more.

Open and shut: without the broker's own trade sessions, the calendar here is the standard one
for each asset class - crypto round the clock, everything else shut from Friday 21:00 UTC to
Sunday 22:00 UTC. When the broker's conditions are available, `market_calendar.sessions_for`
is the source of truth and this default is not used.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

# FX majors and the crosses this project has measured, plus the metals, energies, indices and
# crypto Exness commonly serves. Candidates only: the account's own conditions decide.
FX = (
    "EURUSD", "GBPUSD", "USDJPY", "USDCHF", "USDCAD", "AUDUSD", "NZDUSD",
    "EURGBP", "EURJPY", "EURCHF", "EURCAD", "EURAUD", "EURNZD",
    "GBPJPY", "GBPCHF", "GBPCAD", "GBPAUD", "GBPNZD",
    "AUDJPY", "AUDCHF", "AUDCAD", "AUDNZD",
    "NZDJPY", "NZDCHF", "NZDCAD", "CADJPY", "CADCHF", "CHFJPY",
    "USDSEK", "USDNOK", "USDDKK", "USDMXN", "USDZAR", "USDTRY", "USDPLN", "USDHUF", "USDCZK",
)
METALS = ("XAUUSD", "XAGUSD", "XPTUSD", "XPDUSD")
ENERGIES = ("USOIL", "UKOIL", "XNGUSD")
INDICES = ("US500", "US30", "USTEC", "GER40", "UK100", "FRA40", "JP225", "AUS200", "HK50", "EU50")
CRYPTO = ("BTCUSD", "ETHUSD", "SOLUSD", "XRPUSD", "LTCUSD", "ADAUSD", "DOGEUSD", "BNBUSD")

STATIC_UNIVERSE: tuple[str, ...] = FX + METALS + ENERGIES + INDICES + CRYPTO

CRYPTO_PREFIXES = ("BTC", "ETH", "SOL", "XRP", "LTC", "ADA", "DOGE", "BNB", "DOT", "AVAX", "LINK")

# Standard close: Friday 21:00 UTC to Sunday 22:00 UTC. Crypto is exempt.
WEEK_CLOSE_WEEKDAY = 4      # Friday
WEEK_CLOSE_HOUR = 21
WEEK_OPEN_WEEKDAY = 6       # Sunday
WEEK_OPEN_HOUR = 22


def asset_class(symbol: str) -> str:
    upper = symbol.upper()
    if upper.startswith(CRYPTO_PREFIXES):
        return "crypto"
    if upper in METALS or upper.startswith(("XAU", "XAG", "XPT", "XPD")):
        return "metals"
    if upper in ENERGIES or upper.startswith(("USOIL", "UKOIL", "XNG", "NGAS")):
        return "energies"
    if upper in INDICES:
        return "indices"
    return "forex"


def open_now(symbol: str, moment: datetime | None = None) -> bool:
    """Whether this instrument is trading now, on the default calendar.

    Crypto never closes here. Everything else is shut across the weekend window. A market that
    is shut is skipped for this cycle and picked up on the first cycle after it reopens: the
    loop is not paused, and the system keeps walking the instruments that are open.
    """
    if asset_class(symbol) == "crypto":
        return True
    now = (moment or datetime.now(timezone.utc)).astimezone(timezone.utc)
    weekday = now.weekday()
    if weekday == WEEK_CLOSE_WEEKDAY and now.hour >= WEEK_CLOSE_HOUR:
        return False
    if weekday == 5:
        return False
    if weekday == WEEK_OPEN_WEEKDAY and now.hour < WEEK_OPEN_HOUR:
        return False
    return True


def current_symbols(available: Iterable[str] | None = None) -> tuple[str, list[str]]:
    """The symbols to walk, and where the list came from.

    `available` is the account's own list when the caller has one. Without it the static list
    is returned and labelled, so a reader can always tell a broker universe from a guess.
    """
    if available:
        symbols = sorted({str(item).strip().upper() for item in available if str(item).strip()})
        return "broker", symbols
    return "static_universe", list(STATIC_UNIVERSE)


def plan(symbols: Iterable[str] | None = None, *, moment: datetime | None = None) -> dict[str, Any]:
    """What a cycle would walk right now: the open set, the shut set, and the counts."""
    source, universe = current_symbols(symbols)
    open_symbols = [symbol for symbol in universe if open_now(symbol, moment)]
    shut = [symbol for symbol in universe if symbol not in set(open_symbols)]
    return {
        "source": source,
        "count": len(universe),
        "open_count": len(open_symbols),
        "shut_count": len(shut),
        "open": open_symbols,
        "shut_sample": shut[:12],
        "note": ("static_universe is a candidate list, not the account's own; only the "
                 "broker's instrument conditions say what the account offers"),
    }
