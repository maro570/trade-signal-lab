"""A pair that quotes elsewhere is sizeable when the rate is known, and refused when not."""
import notional_conversion as conversion


def test_a_usd_quoted_pair_needs_no_rate():
    plan = conversion.conversion_plan("EUR", "USD", "USD", 1.1)
    assert plan["supported"] is True
    assert plan["source"] == conversion.QUOTE_IS_ACCOUNT
    assert plan["rate"] == 1.0


def test_a_usd_based_pair_reads_its_rate_from_its_own_price():
    """USDJPY on a USD account: the notional is the base leg, so 1/price is the rate."""
    plan = conversion.conversion_plan("USD", "JPY", "USD", 150.0)
    assert plan["supported"] is True
    assert plan["source"] == conversion.BASE_IS_ACCOUNT
    assert abs(plan["rate"] - 1 / 150.0) < 1e-12


def test_a_cross_names_the_symbol_that_carries_its_rate():
    plan = conversion.conversion_plan("EUR", "JPY", "USD", 160.0)
    assert plan["supported"] is True
    assert plan["source"] == conversion.CROSS_RATE
    assert plan["symbol"] == "USDJPY"
    assert plan["invert"] is True
    assert plan["rate"] is None


def test_a_cross_rate_is_resolved_from_that_symbols_price():
    plan = conversion.conversion_plan("EUR", "JPY", "USD", 160.0)
    resolved = conversion.resolve_rate(plan, cross_price=150.0)
    assert abs(resolved["rate"] - 1 / 150.0) < 1e-12
    assert resolved["reason"] == ""


def test_a_missing_cross_price_stays_a_refusal():
    plan = conversion.conversion_plan("EUR", "JPY", "USD", 160.0)
    resolved = conversion.resolve_rate(plan, cross_price=None)
    assert resolved["rate"] is None
    assert resolved["reason"] == "notional_conversion_cross_rate_unavailable"


def test_a_nonsense_price_is_not_a_rate():
    assert conversion.rate_from_price(0, True) is None
    assert conversion.rate_from_price(-5, False) is None
    assert conversion.rate_from_price("abc", False) is None
    assert conversion.rate_from_price(float("inf"), False) is None


def test_a_missing_quote_is_refused_rather_than_guessed():
    plan = conversion.conversion_plan("EUR", "", "USD", 1.1)
    assert plan["supported"] is False
    assert plan["reason"] == "notional_currency_metadata_unavailable"


def test_a_missing_base_still_sizes_through_the_cross_rate():
    """An unknown base does not stop the cross rate from doing the work."""
    plan = conversion.conversion_plan("", "JPY", "USD", 150.0)
    assert plan["supported"] is True
    assert plan["symbol"] == "USDJPY"
