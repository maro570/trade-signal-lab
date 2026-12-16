"""Account-scoped Exness instrument capability classification.

Classification is deliberately conservative: symbol names are hints only. Exness
instrument conditions are authoritative for contract/trading rules; current
Trader API documentation explicitly excludes stocks and indices.
"""
from __future__ import annotations

import re
from typing import Any

UNSUPPORTED_API_CATEGORIES = {"stock", "stocks", "share", "shares", "index", "indices"}
CATEGORY_ALIASES = {
    "forex": "forex", "fx": "forex", "currency": "forex", "currencies": "forex",
    "commodity": "commodities", "commodities": "commodities", "metal": "metals",
    "metals": "metals", "energy": "energies", "energies": "energies",
    "crypto": "crypto", "cryptocurrency": "crypto", "cryptocurrencies": "crypto",
    "stock": "stocks", "stocks": "stocks", "share": "stocks", "shares": "stocks",
    "index": "indices", "indices": "indices",
}

def _text(value: Any) -> str:
    return value.strip().lower() if isinstance(value, str) else ""

def infer_category(symbol: str, conditions: dict[str, Any] | None = None) -> tuple[str, str]:
    """Return (category, source); never infer tradeability from a symbol alone."""
    raw = _text((conditions or {}).get("category"))
    if raw:
        token = re.sub(r"[^a-z]", "", raw.split("/")[0].split("_")[0].split("-")[0])
        if token in CATEGORY_ALIASES:
            return CATEGORY_ALIASES[token], "exness_conditions"
        for key, value in CATEGORY_ALIASES.items():
            if key in token:
                return value, "exness_conditions"
        return "unknown", "exness_conditions_unrecognized"
    s = symbol.upper()
    base = s.split(".", 1)[0].split("-", 1)[0]
    # Check non-FX families before the generic six-character currency-pair shape.
    if base.startswith(("XAU", "XAG", "XPT", "XPD")) or base in {"USOIL", "UKOIL", "XNGUSD", "NGAS"}:
        return "commodities_candidate", "symbol_heuristic"
    if base.endswith("USD") and base.startswith(("BTC", "ETH", "LTC", "XRP", "BCH", "ADA", "SOL", "DOT", "DOGE", "BNB", "TRX", "AVAX", "LINK")):
        return "crypto_candidate", "symbol_heuristic"
    if base in {"US30", "US500", "USTEC", "UK100", "DE40", "GER40", "JP225", "AUS200", "HK50", "EU50", "FR40"}:
        return "indices_candidate", "symbol_heuristic"
    currencies = {"USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "CNH", "CNY", "SGD", "HKD", "NOK", "SEK", "DKK", "ZAR", "MXN", "TRY", "PLN", "HUF", "CZK", "ILS", "THB"}
    if re.fullmatch(r"[A-Z]{6}", base) and base[:3] in currencies and base[3:] in currencies:
        return "forex_candidate", "symbol_heuristic"
    if re.fullmatch(r"[A-Z]{1,5}", s):
        return "stock_or_unknown_candidate", "symbol_heuristic"
    return "unknown", "no_category_metadata"

def _market_class(symbol: str, conditions: dict[str, Any]) -> tuple[str, str]:
    for key in ("market_class", "market_type", "instrument_type"):
        value = _text(conditions.get(key)).replace("-", "_").replace(" ", "_")
        if value in {"otc", "over_the_counter"}:
            return "otc", "exness_conditions:" + key
        if value in {"real", "real_market", "exchange", "spot"}:
            return "real_market", "exness_conditions:" + key
    for key in ("is_otc", "otc"):
        if conditions.get(key) is True:
            return "otc", "exness_conditions:" + key
        if conditions.get(key) is False:
            return "unverified", "exness_conditions:" + key + "_false_not_exchange_proof"
    if re.search(r"(?:[._-]OTC|OTC)$", symbol.upper()):
        return "otc", "explicit_symbol_suffix"
    return "unverified", "insufficient_market_class_metadata"


def classify_instrument(symbol: str, conditions: dict[str, Any] | None) -> dict[str, Any]:
    c = conditions if isinstance(conditions, dict) else {}
    category, category_source = infer_category(symbol, c)
    market_class, market_class_source = _market_class(symbol, c)
    normalized_category = category.removesuffix("_candidate")
    trade_mode = _text(c.get("trade_mode"))
    unsupported = normalized_category in UNSUPPORTED_API_CATEGORIES
    rules = {}
    for key in (
        "instrument", "description", "international_name", "category",
        "base_currency", "quote_currency", "margin_currency", "point_digits",
        "calc_mode", "exec_mode", "margin_percent", "contract_size",
        "volume_min", "volume_max", "volume_step", "swap_long", "swap_short",
        "swap_multipliers", "trade_mode", "trade_sessions", "order_types",
        "filling_modes", "commission_settings",
    ):
        if key in c:
            rules[key] = c[key]
    required = ("contract_size", "volume_min", "volume_max", "volume_step", "point_digits")
    missing = [key for key in required if c.get(key) is None]
    if unsupported:
        trade_supported = False
        trade_reason = "instrument_category_not_supported_by_trader_api"
    elif trade_mode != "enabled":
        trade_supported = False
        trade_reason = "instrument_trade_mode_not_enabled_or_unknown"
    elif missing:
        trade_supported = False
        trade_reason = "instrument_trading_rules_incomplete:" + ",".join(missing)
    elif category == "unknown":
        trade_supported = False
        trade_reason = "instrument_category_unknown"
    elif category_source != "exness_conditions":
        trade_supported = False
        trade_reason = "instrument_category_not_confirmed_by_exness_conditions"
    else:
        trade_supported = True
        trade_reason = "conditions_allow_candidate_only_requires_live_preflight"
    return {
        "instrument": symbol.upper(),
        "market_class": market_class,
        "market_class_source": market_class_source,
        "category": category,
        "category_source": category_source,
        "trade_mode": trade_mode or None,
        "market_data_supported": None,
        "historical_data_supported": None,
        "trade_supported_by_conditions": trade_supported,
        "execution_eligible": False,
        "trade_reason": trade_reason,
        "conditions_fields": sorted(c.keys()),
        "trading_rules": rules,
        "missing_trading_rules": missing,
        "limitations": [
            "Market-data and candle access are not proven by instrument-list membership or conditions alone.",
            "Execution still requires account preflight, current quotes, risk checks and the eight-engine validation gate."
        ],
    }



def is_market_data_scan_candidate(symbol: str, conditions: dict[str, Any] | None = None) -> bool:
    """Conservatively keep known supported market families out of stock/unknown scans.

    This is a scan-efficiency filter only, not proof that candles or trading are
    available. Account-specific market-data requests remain authoritative.
    """
    category, _source = infer_category(symbol, conditions)
    return category in {
        "forex", "forex_candidate",
        "commodities", "commodities_candidate", "metals", "energies",
        "crypto", "crypto_candidate",
        "indices", "indices_candidate",
    }
