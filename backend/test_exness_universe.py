from exness_universe import classify_instrument, infer_category

def test_otc_and_real_market_are_separately_classified():
    otc = classify_instrument("EURUSD-OTC", {"category": "forex"})
    real = classify_instrument("EURUSD", {"category": "forex", "market_type": "real_market"})
    unknown = classify_instrument("GBPUSD", {"category": "forex"})
    non_otc_flag = classify_instrument("USDJPY", {"category": "forex", "is_otc": False})
    assert otc["market_class"] == "otc"
    assert otc["market_class_source"] == "explicit_symbol_suffix"
    assert real["market_class"] == "real_market"
    assert real["market_class_source"] == "exness_conditions:market_type"
    assert unknown["market_class"] == "unverified"
    assert unknown["market_class_source"] == "insufficient_market_class_metadata"
    assert non_otc_flag["market_class"] == "unverified"
    assert non_otc_flag["market_class_source"] == "exness_conditions:is_otc_false_not_exchange_proof"
    assert real["market_class"] != otc["market_class"]


def test_official_category_overrides_symbol_guess():
    assert infer_category("AAPL", {"category": "stocks"}) == ("stocks", "exness_conditions")
    assert infer_category("BTCUSD", {"category": "forex"}) == ("forex", "exness_conditions")

def test_stocks_and_indices_are_never_trader_api_trade_supported():
    for category in ("stock", "stocks", "index", "indices"):
        result = classify_instrument("TEST", {
            "category": category, "trade_mode": "enabled", "contract_size": "1",
            "volume_min": "0.01", "volume_max": "100", "volume_step": "0.01",
            "point_digits": 2,
        })
        assert result["trade_supported_by_conditions"] is False
        assert result["trade_reason"] == "instrument_category_not_supported_by_trader_api"
        assert result["execution_eligible"] is False

def test_unknown_category_fails_closed_even_with_complete_rules():
    result = classify_instrument("ZZZ", {
        "category": "other", "trade_mode": "enabled", "contract_size": "1",
        "volume_min": "0.01", "volume_max": "10", "volume_step": "0.01",
        "point_digits": 2,
    })
    assert result["trade_supported_by_conditions"] is False
    assert result["trade_reason"] == "instrument_category_unknown"

def test_supported_category_needs_all_broker_rules_and_enabled_mode():
    conditions = {"category": "forex", "trade_mode": "enabled", "contract_size": "100000",
                  "volume_min": "0.01", "volume_max": "100", "volume_step": "0.01",
                  "point_digits": 5, "quote_currency": "USD"}
    result = classify_instrument("EURUSD", conditions)
    assert result["trade_supported_by_conditions"] is True
    assert result["market_data_supported"] is None
    assert result["historical_data_supported"] is None
    assert result["execution_eligible"] is False
    assert result["trading_rules"]["quote_currency"] == "USD"

def test_symbol_heuristics_never_claim_actual_support():
    result = classify_instrument("XAUUSD", {"trade_mode": "enabled"})
    assert result["category"] == "commodities_candidate"
    assert result["trade_supported_by_conditions"] is False
    assert result["execution_eligible"] is False

def test_symbol_guess_alone_never_marks_instrument_supported():
    result = classify_instrument("EURUSD", {
        "trade_mode": "enabled", "contract_size": "100000",
        "volume_min": "0.01", "volume_max": "100",
        "volume_step": "0.01", "point_digits": 5,
    })
    assert result["category"] == "forex_candidate"
    assert result["trade_supported_by_conditions"] is False
    assert result["trade_reason"] == "instrument_category_not_confirmed_by_exness_conditions"

def test_symbol_heuristics_check_metals_crypto_and_indices_before_forex_shape():
    assert infer_category("XAUUSD", {}) == ("commodities_candidate", "symbol_heuristic")
    assert infer_category("BTCUSD", {}) == ("crypto_candidate", "symbol_heuristic")
    assert infer_category("USTEC", {}) == ("indices_candidate", "symbol_heuristic")
    assert infer_category("EURUSD", {}) == ("forex_candidate", "symbol_heuristic")

def test_condition_category_aliases_are_normalized():
    assert infer_category("XAUUSD", {"category": "Precious Metals"}) == ("metals", "exness_conditions")
    assert infer_category("BTCUSD", {"category": "Cryptocurrencies"}) == ("crypto", "exness_conditions")
    assert infer_category("USOIL", {"category": "Energies"}) == ("energies", "exness_conditions")


def test_market_data_scan_filter_skips_stock_like_and_unknown_symbols():
    from exness_universe import is_market_data_scan_candidate
    assert is_market_data_scan_candidate("EURUSD") is True
    assert is_market_data_scan_candidate("XAUUSD") is True
    assert is_market_data_scan_candidate("BTCUSD") is True
    assert is_market_data_scan_candidate("ABBV") is False
    assert is_market_data_scan_candidate("AAPL") is False
    assert is_market_data_scan_candidate("ZZZZZZ") is False


def test_market_data_scan_filter_respects_authoritative_exness_category():
    from exness_universe import is_market_data_scan_candidate
    assert is_market_data_scan_candidate("ABBV", {"category": "stocks"}) is False
    assert is_market_data_scan_candidate("ABC", {"category": "forex"}) is True
