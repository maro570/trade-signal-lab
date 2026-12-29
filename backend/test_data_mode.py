"""Data mode is a demo-only widening: these tests pin that and the bounds it cannot exceed."""
from __future__ import annotations

import data_mode


def test_on_by_default_with_no_setting_at_all(monkeypatch):
    """The mode exists to produce the sample; a panel switch that is never flipped is not a default."""
    monkeypatch.delenv(data_mode.MODE_ENV, raising=False)
    assert data_mode.requested() is True
    assert data_mode.active("demo", True) is True


def test_the_setting_can_only_turn_it_off(monkeypatch):
    monkeypatch.setenv(data_mode.MODE_ENV, "false")
    assert data_mode.requested() is False
    assert data_mode.active("demo", True) is False


def test_never_the_real_book(monkeypatch):
    monkeypatch.delenv(data_mode.MODE_ENV, raising=False)
    assert data_mode.active("real", True) is False
    assert data_mode.active("real", False) is False


def test_needs_the_brokers_own_word_that_it_is_demo(monkeypatch):
    monkeypatch.delenv(data_mode.MODE_ENV, raising=False)
    assert data_mode.active("demo", True) is True
    # A failed broker read is not a pass.
    assert data_mode.active("demo", None) is False
    assert data_mode.active("demo", False) is False


def test_ceilings_are_bounded_whatever_the_environment_says(monkeypatch):
    monkeypatch.setenv(data_mode.MODE_ENV + "_MAX_OPEN_POSITIONS", "999")
    monkeypatch.setenv(data_mode.MODE_ENV + "_MAX_DAILY_ORDERS", "999")
    assert data_mode.max_open_positions() == data_mode.MAX_OPEN_CEILING
    assert data_mode.max_daily_orders() == data_mode.MAX_DAILY_CEILING


def test_a_nonsense_or_zero_setting_falls_back_inside_the_bounds(monkeypatch):
    monkeypatch.setenv(data_mode.MODE_ENV + "_MAX_OPEN_POSITIONS", "0")
    monkeypatch.setenv(data_mode.MODE_ENV + "_MAX_DAILY_ORDERS", "not-a-number")
    assert data_mode.max_open_positions() == 1
    assert data_mode.max_daily_orders() == data_mode.MAX_DAILY_DEFAULT


def test_defaults_match_the_sample_this_mode_exists_for():
    assert 5 <= data_mode.max_daily_orders() <= data_mode.MAX_DAILY_CEILING
    assert 1 <= data_mode.max_open_positions() <= data_mode.MAX_OPEN_CEILING
