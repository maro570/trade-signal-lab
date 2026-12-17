"""The cost comes from what was quoted and paid, never from a configured guess."""
import trade_cost


def _both(bid_close, ask_close, bid_open=None, ask_open=None):
    return {"candles": [{"bid": {"open": bid_open if bid_open is not None else bid_close,
                                 "close": bid_close},
                         "ask": {"open": ask_open if ask_open is not None else ask_close,
                                 "close": ask_close}}]}


def test_the_spread_is_the_quoted_gap_in_percent():
    spread = trade_cost.spread_pct_from_candles(_both(1.10000, 1.10011), reference=1.10000)
    assert spread == 0.01          # 1.1 pips on a 1.10 price


def test_the_reference_price_decides_the_percentage():
    without = trade_cost.spread_pct_from_candles(_both(1.10000, 1.10011))
    with_reference = trade_cost.spread_pct_from_candles(_both(1.10000, 1.10011), reference=1.0)
    assert without == 0.01
    assert with_reference > without


def test_a_payload_without_both_sides_is_not_a_spread():
    assert trade_cost.spread_pct_from_candles({"candles": [{"bid": {"close": 1.1}}]}) is None
    assert trade_cost.spread_pct_from_candles({"candles": []}) is None
    assert trade_cost.spread_pct_from_candles(None) is None


def test_an_ask_below_the_bid_is_refused():
    assert trade_cost.spread_pct_from_candles(_both(1.10010, 1.10000)) is None


def test_commission_needs_evidence_and_an_empty_list_is_not_zero():
    assert trade_cost.commission_pct_from_deals([], 5000.0) is None
    assert trade_cost.commission_pct_from_deals([{"commission": "3.50"}], 5000.0) == 0.07
    assert trade_cost.commission_pct_from_deals([{"commission": "3.50"}], None) is None


def test_the_basis_says_what_was_actually_observed():
    assert trade_cost.describe()["basis"] == trade_cost.UNOBSERVED
    assert trade_cost.describe()["cost_pct"] is None
    spread_only = trade_cost.describe(spread_pct=0.01)
    assert spread_only["basis"] == trade_cost.SPREAD_ONLY
    assert spread_only["cost_pct"] == 0.01
    both = trade_cost.describe(spread_pct=0.01, commission_pct=0.07)
    assert both["basis"] == trade_cost.SPREAD_AND_COMMISSION
    assert both["cost_pct"] == 0.08


def test_the_net_never_turns_an_unknown_cost_into_a_free_trade():
    assert trade_cost.net_result(0.05, 0.02) == 0.03
    assert trade_cost.net_result(0.05, None) is None
    assert trade_cost.net_result(None, 0.02) is None


def test_a_cost_can_turn_a_win_into_a_loss():
    """The case that started this: a 0.03% move against a spread that eats it."""
    assert trade_cost.net_result(0.03, 0.05) < 0


# Cost per R: the spread against the risk the row's own stop distance defines. A candidate
# whose cost is a large fraction of that risk is not a trade worth recording as tradeable.
def test_cost_per_r_is_the_spread_measured_against_the_stop_distance():
    # Gold at 1m: entry 1000, stop 990 (1% of price), spread 0.664% -> 0.664 R.
    assert trade_cost.cost_per_r(0.664, 1000.0, 990.0) == 0.664
    # FX at 1h: entry 1.10000, stop 1.09900 (0.0909%), spread 0.011% -> 0.121 R.
    assert trade_cost.cost_per_r(0.011, 1.10000, 1.09900) == 0.121


def test_cost_per_r_uses_the_side_the_stop_is_on_either_way():
    buy = trade_cost.cost_per_r(0.05, 100.0, 99.0)
    sell = trade_cost.cost_per_r(0.05, 100.0, 101.0)
    assert buy == sell == 0.05


def test_an_unobserved_spread_is_not_a_cheap_trade():
    assert trade_cost.cost_per_r(None, 1000.0, 990.0) is None
    assert trade_cost.cost_per_r("", 1000.0, 990.0) is None


def test_a_stop_at_the_entry_defines_no_risk_to_measure_against():
    assert trade_cost.cost_per_r(0.05, 100.0, 100.0) is None
    assert trade_cost.cost_per_r(0.05, 0.0, -1.0) is None


def test_the_ceiling_is_a_fifth_of_the_risk_and_is_inclusive():
    assert trade_cost.MAX_COST_PER_R == 0.20          # the arithmetic check
    assert trade_cost.cost_per_r(0.10, 100.0, 99.5) == 0.20
    assert trade_cost.cost_per_r(0.101, 100.0, 99.5) > trade_cost.MAX_COST_PER_R


def test_the_rule_needs_no_instrument_or_frame_list():
    # The same numbers score the same wherever they appear: no metals carve-out, no
    # per-timeframe threshold, so a new instrument needs no new entry in a list.
    assert trade_cost.cost_per_r(0.30, 50.0, 45.0) == trade_cost.cost_per_r(0.30, 5000.0, 4500.0)
