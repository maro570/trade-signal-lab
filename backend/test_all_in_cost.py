"""Every cost component is counted or named as missing, and the report is realised."""
import all_in_cost


def test_all_four_components_sum_and_the_basis_says_all_in():
    cost = all_in_cost.describe_all_in(spread_pct=0.02, commission_pct=0.007,
                                       swap_pct=0.004, slippage_pct=0.001)
    assert cost["basis"] == all_in_cost.ALL_IN
    assert cost["cost_pct"] == 0.032
    assert cost["missing_components"] == []


def test_a_missing_component_is_named_not_zeroed():
    cost = all_in_cost.describe_all_in(spread_pct=0.02, swap_pct=0.004)
    assert cost["basis"] == all_in_cost.PARTIAL
    assert cost["cost_pct"] == 0.024
    assert cost["missing_components"] == ["commission", "slippage"]
    assert cost["observed_components"] == ["spread", "swap"]


def test_nothing_observed_is_unobserved_rather_than_free():
    cost = all_in_cost.describe_all_in()
    assert cost["basis"] == all_in_cost.UNOBSERVED
    assert cost["cost_pct"] is None
    assert cost["observed_components"] == []


def test_swap_comes_from_what_the_account_paid():
    assert all_in_cost.swap_pct_from_deals(-12.0, 100_000) == 0.012
    assert all_in_cost.swap_pct_from_deals(None, 100_000) is None
    assert all_in_cost.swap_pct_from_deals(-12.0, 0) is None


def test_the_swap_estimate_is_linear_in_nights():
    one = all_in_cost.swap_estimate_pct(-1.0, 1, 100_000)
    three = all_in_cost.swap_estimate_pct(-1.0, 3, 100_000)
    assert three == 3 * one
    assert all_in_cost.swap_estimate_pct(None, 3, 100_000) is None


def test_slippage_is_signed_and_unreadable_prices_are_unobserved():
    assert all_in_cost.slippage_pct(100.0, 100.05, "BUY") == 0.05
    assert all_in_cost.slippage_pct(100.0, 100.05, "SELL") == -0.05
    assert all_in_cost.slippage_pct(100.0, None, "BUY") is None
    assert all_in_cost.slippage_pct(0.0, 100.0, "BUY") is None


def test_cost_per_r_uses_the_all_in_total():
    assert all_in_cost.cost_per_r(0.05, 100.0, 99.0) == 0.05
    assert all_in_cost.cost_per_r(None, 100.0, 99.0) is None


def test_realised_reports_mean_and_total_and_counts_unobserved():
    rows = [
        all_in_cost.describe_all_in(spread_pct=0.02, commission_pct=0.01),
        all_in_cost.describe_all_in(spread_pct=0.04, commission_pct=0.02),
        all_in_cost.describe_all_in(),
    ]
    report = all_in_cost.realised(rows)
    assert report["n"] == 2
    assert report["unobserved"] == 1
    assert report["mean_cost_pct"] == 0.045
    assert report["total_cost_pct"] == 0.09
    assert report["median_cost_pct"] == 0.045
    assert report["component_mean_pct"]["spread"] == 0.03


def test_an_empty_set_is_not_a_zero_cost():
    report = all_in_cost.realised([])
    assert report["n"] == 0 and report["mean_cost_pct"] is None
