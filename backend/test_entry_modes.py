"""A high-win-rate mode is a mode, and its trade-off is reported, not argued."""
import entry_modes


def test_the_default_mode_is_the_shipped_behaviour():
    assert entry_modes.resolve(None)["target_multiple"] == 4.0 / 3.0
    assert entry_modes.strategy_overrides("balanced") == {}


def test_the_high_win_rate_mode_has_a_nearer_target_and_a_stricter_entry():
    settings = entry_modes.resolve("high_win_rate")
    assert settings["target_multiple"] < 4.0 / 3.0
    overrides = entry_modes.strategy_overrides("high_win_rate")
    assert overrides["minimum_weighted_score"] > 3.0
    assert overrides["minimum_agreement"] > 0.67


def test_a_mode_can_never_set_a_target_below_the_builders_own_floor():
    assert entry_modes.target_multiple("high_win_rate") >= entry_modes.MINIMUM_RISK_REWARD
    assert entry_modes.target_multiple("balanced") >= entry_modes.MINIMUM_RISK_REWARD


def test_an_unknown_mode_falls_back_to_the_default_rather_than_to_something_new():
    assert entry_modes.resolve("aggressive") == entry_modes.resolve("balanced")


def test_the_report_puts_win_rate_and_net_side_by_side():
    rows = [{"net_result_pct": 0.4}, {"net_result_pct": -0.9}, {"net_result_pct": 0.2}]
    report = entry_modes.report(rows, mode="high_win_rate")
    assert report["settled"] == 3
    assert report["wins"] == 2
    assert report["win_rate"] == 0.6667
    assert report["total_net_result_pct"] == -0.3
    assert "not a win" in report["note"]


def test_an_empty_sample_reports_nothing_rather_than_zero():
    report = entry_modes.report([], mode="high_win_rate")
    assert report["win_rate"] is None
    assert report["total_net_result_pct"] is None
