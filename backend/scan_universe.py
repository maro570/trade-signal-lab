"""Which instruments the automatic scan walks, and how fast it walks them.

The full Exness universe is 153 instruments on the Demo account, and a scan slot is
one instrument on one timeframe: 612 slots. At the measured cycle time of about 150
seconds for a full ensemble run, one sweep of the whole universe takes roughly 25
hours, which is not a scan anyone can act on. The default is therefore a short list
of the liquid majors and metals the account is actually traded on, with the full
universe kept as an explicit opt-in.

Nothing here decides whether a signal is tradeable: the scan list only chooses what
gets looked at, and every candidate still goes through the same gates.
"""
from __future__ import annotations

import os
import re
from typing import Iterable

from timeframe_catalog import TIMEFRAME_SECONDS

SCAN_UNIVERSE_ENV = "LIVE_AUTO_SCAN_UNIVERSE"
SCAN_BATCH_ENV = "LIVE_AUTO_SCAN_BATCH"
TRADING_SCOPE_ENV = "LIVE_AUTO_TRADING_INSTRUMENTS"

# The instruments the automated trading path may trade. The owner's decision (2026-12-18):
# the automatic path trades EURUSD and USDJPY, and nothing else. This bounds the sweep, not
# the app: charting, research and the instrument list keep the whole account universe, and
# the restriction lives here so it is one list rather than a filter copied into each route.
# Order is deliberate, the same way the curated list's is: the sweep starts at the top.
TRADING_SCOPE_INSTRUMENTS: tuple[str, ...] = ("EURUSD", "USDJPY")

CURATED = "curated"
FULL = "full"
# Everything the account offers that this app can actually size and trade, with the
# filters deciding rather than a hand-picked list. This is the default: a short list
# chosen by hand was hiding instruments the account trades, and it made "why is this
# pair not scanned" unanswerable.
AVAILABLE = "available"

# Liquid majors and the two metals that trade around the clock, all quoted in USD.
# Order is deliberate: the scan starts at the top, so a stopped sweep still covered the
# instruments that matter first.
#
# Every curated symbol quotes in USD on purpose. Sizing turns a target notional into
# lots only when the quote currency is the account currency (auto_live.size_position),
# so a cross such as EURJPY or GBPJPY can never produce an order on a USD account and a
# slot spent on one is a slot not spent on an instrument that can trade. The yen and
# Swiss crosses come back when notional conversion exists.
CURATED_LIQUID_INSTRUMENTS: tuple[str, ...] = (
    "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "XAUUSD", "XAGUSD",
)

DEFAULT_SCAN_BATCH = 3
MAX_SCAN_BATCH = 5


def scan_mode() -> str:
    """The configured scan scope. Anything unrecognised falls back to available."""
    raw = os.getenv(SCAN_UNIVERSE_ENV, AVAILABLE).strip().lower()
    if raw == FULL:
        return FULL
    if raw == CURATED:
        return CURATED
    return AVAILABLE


def trading_scope(raw: str | None = None) -> tuple[str, ...]:
    """The instruments the automated trading path may trade.

    A malformed value raises rather than shrinking the scope silently: a typo that emptied
    the list would look exactly like a quiet market. The default is the owner's decision,
    so an unset environment keeps the product's answer rather than opening the universe.
    """
    value = os.getenv(TRADING_SCOPE_ENV) if raw is None else raw
    if value is None or not str(value).strip():
        return TRADING_SCOPE_INSTRUMENTS
    symbols: list[str] = []
    for item in str(value).replace(";", ",").split(","):
        symbol = item.strip().upper()
        if not symbol:
            continue
        if not is_supported_symbol(symbol):
            raise ValueError("trading_scope_symbol_invalid:" + symbol)
        if symbol not in symbols:
            symbols.append(symbol)
    if not symbols:
        raise ValueError("trading_scope_set_empty")
    return tuple(symbols)


def restrict_to_trading_scope(symbols: Iterable[str],
                              scope: Iterable[str] | None = None
                              ) -> tuple[list[str], list[str], list[str]]:
    """(kept, dropped, missing) for one scan universe against the trading scope.

    Kept follows the scope's order, because the sweep starts at the top of the list. Dropped
    is every symbol the sweep would otherwise have walked, so the reason the universe shrank
    is visible in the status instead of looking like a missing instrument. Missing is a scope
    symbol the account does not offer, which is a rename to notice rather than to skip.
    """
    wanted = tuple(scope if scope is not None else trading_scope())
    available = {str(symbol).strip().upper() for symbol in symbols if str(symbol).strip()}
    kept = [symbol for symbol in wanted if symbol in available]
    missing = [symbol for symbol in wanted if symbol not in available]
    dropped = sorted(available.difference(wanted))
    return kept, dropped, missing


# A symbol's quote currency is what its price is denominated in, and sizing turns a
# target notional into lots only when that currency is the account's. Anything else
# needs a conversion rate this app does not fetch yet, so the slot would be spent on a
# market that cannot produce an order.
QUOTE_CURRENCIES = ("USD", "EUR", "GBP", "JPY", "CHF", "AUD", "NZD", "CAD")


def quote_currency_of(symbol: str) -> str | None:
    """The quote currency a symbol's price is denominated in, or None if unreadable."""
    text = str(symbol or "").strip().upper()
    for currency in QUOTE_CURRENCIES:
        if text.endswith(currency) and len(text) > len(currency):
            return currency
    return None


def base_currency_of(symbol: str) -> str | None:
    """The base currency a symbol is denominated in, or None if it is not a currency pair."""
    text = str(symbol or "").strip().upper()
    quote = quote_currency_of(text)
    if quote is None or len(text) <= len(quote):
        return None
    base = text[: -len(quote)]
    return base if base.isalpha() and len(base) == 3 else None


def eligible_universe(available: Iterable[str],
                      account_currency: str = "USD") -> tuple[list[str], dict[str, list[str]]]:
    """The instruments this app can size and trade, and why the rest are out.

    The exclusion list is the point: an instrument missing from the scan should have a
    reason attached, so the universe can be seen shrinking on purpose rather than by
    accident. Nothing here judges a signal; it only decides what is worth a slot.
    """
    currency = str(account_currency or "USD").strip().upper()
    symbols = {str(symbol).strip().upper() for symbol in available if str(symbol).strip()}
    eligible: list[str] = []
    excluded: dict[str, list[str]] = {}
    for raw in sorted(symbols):
        quote = quote_currency_of(raw)
        base = base_currency_of(raw)
        if quote is None or base is None:
            excluded.setdefault("quote_currency_unreadable", []).append(raw)
        elif quote == currency or base == currency or (currency + quote) in symbols:
            # Sizeable: quoted in the account currency, based in it (the notional is the
            # base leg), or a cross whose rate the account-currency pair against its quote
            # carries. Anything else would be a slot spent on a market that cannot order.
            eligible.append(raw)
        else:
            excluded.setdefault("quote_currency_not_the_account_currency", []).append(raw)
    return eligible, excluded


def scan_batch_per_cycle() -> int:
    """How many scan slots one scheduled cycle may walk.

    Bounded because each slot is a full engine batch: the point is to stop paying the
    poll interval between consecutive slots, not to hold the account cycle lock for
    longer than a stop request can wait.
    """
    raw = os.getenv(SCAN_BATCH_ENV, str(DEFAULT_SCAN_BATCH)).strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_SCAN_BATCH
    if value < 1:
        return 1
    return min(MAX_SCAN_BATCH, value)


def newest_closed_candle_ts(timeframe: str, now_epoch: float) -> int | None:
    """Open time of the newest candle of [timeframe] that can have closed by now.

    Exness frames open on whole multiples of their interval, so the newest candle that
    can have closed is the one that opened at the boundary before the one now running.
    Returns None for a frame this app does not scan.
    """
    interval = TIMEFRAME_SECONDS.get(timeframe)
    if not interval:
        return None
    return int(now_epoch) // interval * interval - interval


def slot_is_due(timeframe: str, last_evaluated_ts: int, now_epoch: float) -> bool:
    """Whether a scan slot can have a new closed candle since it was last evaluated.

    A slot whose frame has not closed a candle since the last evaluation cannot produce
    a decision, and once a sweep got shorter than the slowest frame, most of a sweep was
    spent fetching candles only to discover that. This answers the question from the wall
    clock, before the fetch. An unknown frame, or a slot never evaluated, is always due,
    so a pair is never skipped on a guess.
    """
    newest = newest_closed_candle_ts(timeframe, now_epoch)
    if newest is None:
        return True
    return int(last_evaluated_ts or 0) < newest


def select_scan_universe(available: Iterable[str], mode: str) -> tuple[list[str], list[str]]:
    """The scan list for [mode], plus any curated symbol the account does not offer.

    Curated order is kept and matching is exact after upper-casing, so a symbol the
    account names differently is reported as missing rather than silently replaced.
    """
    symbols = {str(symbol).strip().upper() for symbol in available if str(symbol).strip()}
    if mode == FULL:
        return sorted(symbols), []
    if mode == AVAILABLE:
        return sorted(symbols), []
    selected = [symbol for symbol in CURATED_LIQUID_INSTRUMENTS if symbol in symbols]
    missing = [symbol for symbol in CURATED_LIQUID_INSTRUMENTS if symbol not in symbols]
    return selected, missing


def estimate_sweep_minutes(slots: int, seconds_per_cycle: float, slots_per_cycle: int,
                           poll_seconds: float = 30.0) -> float | None:
    """Wall-clock estimate for one pass over [slots], given a measured cycle.

    [seconds_per_cycle] is the measured duration of a whole cycle, so the slots that cycle
    evaluated are already inside it; multiplying that duration by the batch would charge
    every slot a full cycle. One cycle pays the poll interval once, which is the only
    saving batching buys. Returns None until a real measurement exists, so the status never
    publishes a made-up number.
    """
    if slots <= 0 or seconds_per_cycle <= 0:
        return None
    per_cycle = max(1, min(MAX_SCAN_BATCH, int(slots_per_cycle)))
    gap = max(0.0, float(poll_seconds))
    cycles = slots / per_cycle
    return round((cycles * (float(seconds_per_cycle) + gap)) / 60.0, 1)


def is_supported_symbol(symbol: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9._-]{1,11}", symbol or ""))
