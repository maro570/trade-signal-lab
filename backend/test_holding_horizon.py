"""The holding horizon is days, it is configurable, and a bad value is refused."""
import pytest

import holding_horizon


def test_the_default_is_three_days(monkeypatch):
    monkeypatch.delenv(holding_horizon.ENV, raising=False)
    assert holding_horizon.horizon_days() == 3
    assert holding_horizon.horizon_days("") == 3
    assert holding_horizon.payload("1h")["source"] == "default"


def test_the_environment_sets_it_and_the_payload_says_so(monkeypatch):
    monkeypatch.setenv(holding_horizon.ENV, "5")
    payload = holding_horizon.payload("1h")
    assert payload["days"] == 5
    assert payload["source"] == "env"
    assert payload["nights"] == 5
    assert payload["exit_rule"] == "time_exit_at_horizon_close"


@pytest.mark.parametrize("value", ["three", "3.5", "0", "-2", "31"])
def test_a_malformed_or_out_of_range_value_raises(value):
    with pytest.raises(ValueError):
        holding_horizon.horizon_days(value)


def test_days_convert_to_bars_on_the_frame():
    assert holding_horizon.bars_for("1h", 3) == 72
    assert holding_horizon.bars_for("15m", 3) == 288
    assert holding_horizon.bars_for("5m", 3) == 864
    assert holding_horizon.bars_for("1m", 1) == 1440
    # Rounded up: a horizon that ends mid-bar is held to that bar's close.
    assert holding_horizon.bars_for("1h", 1) == 24


def test_an_unsupported_frame_is_refused():
    with pytest.raises(ValueError):
        holding_horizon.bars_for("1d", 3)


def test_the_exit_is_due_a_horizon_after_entry():
    assert holding_horizon.exit_due_at(1_700_000_000, 3) == 1_700_000_000 + 3 * 86400
    with pytest.raises(ValueError):
        holding_horizon.exit_due_at(0, 3)


def test_an_instrument_entered_inside_the_window_is_not_entered_again():
    now = 1_700_000_000
    assert holding_horizon.entered_recently(now - 3600, now, 3) is True
    assert holding_horizon.entered_recently(now - 4 * 86400, now, 3) is False
    assert holding_horizon.entered_recently(None, now, 3) is False
    assert holding_horizon.entered_recently(0, now, 3) is False
