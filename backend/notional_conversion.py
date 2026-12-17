"""Turning a target notional into lots when the pair does not quote in the account currency.

Sizing used to refuse anything whose quote currency was not the account's, which kept
every non-USD-quoted pair out of the scan: USDJPY, EURJPY, GBPJPY and the rest. The
rule was right, the coverage was the problem. A pair that quotes in another currency
can still be sized, provided the rate between that currency and the account's is known
and the converted size is then checked against the broker's band like any other.

Two cases need no extra data because the rate is already in the price in front of us:
a pair that quotes in the account currency, and a pair whose base is the account
currency (USDJPY on a USD account: the position's notional is the base leg). Everything
else needs one cross rate, and the source of that rate is named rather than assumed:
USDJPY for a yen quote, EURUSD for a euro quote, and so on.

Nothing here decides a size. It produces a rate, or says why it cannot, and the sizing
gate stays fail-closed on a missing one.
"""
from __future__ import annotations

import math
from typing import Any

QUOTE_IS_ACCOUNT = "quote_is_account_currency"
BASE_IS_ACCOUNT = "base_is_account_currency"
CROSS_RATE = "cross_rate"


def _text(value: Any) -> str:
    return str(value or "").strip().upper()


def conversion_plan(base: str, quote: str, account_currency: str, price: float | None) -> dict[str, Any]:
    """How to express one unit of this instrument's notional in the account currency.

    Returns the plan with `rate` filled in when the price itself carries it, or with the
    symbol whose price is needed and whether it has to be inverted.
    """
    base_c, quote_c, account_c = _text(base), _text(quote), _text(account_currency)
    if not account_c:
        return {"supported": False, "reason": "notional_currency_metadata_unavailable",
                "source": "", "invert": False, "rate": None}
    if quote_c and quote_c == account_c:
        # The price is already in the account currency, so the base is not needed to size.
        return {"supported": True, "reason": "", "source": QUOTE_IS_ACCOUNT,
                "symbol": "", "invert": False, "rate": 1.0}
    if not quote_c:
        return {"supported": False, "reason": "notional_currency_metadata_unavailable",
                "source": "", "invert": False, "rate": None}
    number = None
    try:
        number = float(price) if price is not None else None
    except (TypeError, ValueError):
        number = None
    if base_c == account_c:
        if number is None or not math.isfinite(number) or number <= 0:
            return {"supported": False, "reason": "notional_conversion_price_unavailable",
                    "source": BASE_IS_ACCOUNT, "symbol": "", "invert": True, "rate": None}
        return {"supported": True, "reason": "", "source": BASE_IS_ACCOUNT,
                "symbol": "", "invert": True, "rate": 1.0 / number}
    # A cross needs one more price: the account currency against the quote currency.
    return {"supported": True, "reason": "", "source": CROSS_RATE,
            "symbol": account_c + quote_c, "invert": True, "rate": None}


def rate_from_price(price: Any, invert: bool) -> float | None:
    """The conversion rate from a quoted price, or None when the price cannot be used."""
    try:
        number = float(price)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number <= 0:
        return None
    return (1.0 / number) if invert else number


def resolve_rate(plan: dict[str, Any], cross_price: Any = None) -> dict[str, Any]:
    """Fill a plan's rate from the price of its source symbol, or say it is still missing."""
    if not plan.get("supported"):
        return plan
    if plan.get("rate") is not None:
        return plan
    rate = rate_from_price(cross_price, bool(plan.get("invert")))
    if rate is None:
        return {**plan, "reason": "notional_conversion_cross_rate_unavailable", "rate": None}
    return {**plan, "reason": "", "rate": rate}
