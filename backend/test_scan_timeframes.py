"""The sweep walks the frames it can trade, not every frame the app can analyse.

1m came out of the default set on the owner's decision (2026-12-17): its stop sits inside the
spread, so the cost stops the trade before the market moves, and every 1m candidate in the
ledger failed the cost-per-R rule. Then the whole sweep narrowed to 1h on the owner's decision
of 2026-12-18: the automated path trades the 1-hour frame only, on EURUSD and USDJPY. Every
frame stays reachable through configuration for a measured case, and the arming gate clamps
the armed frame regardless of what a caller asks for.
"""
import pytest

import timeframe_catalog
import main


def test_the_default_set_is_the_one_trading_frame():
    assert timeframe_catalog.scan_timeframes("") == ("1h",)


def test_every_frame_comes_back_by_configuration_alone(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_SCAN_TIMEFRAMES", "1m,5m,15m,1h")
    assert timeframe_catalog.scan_timeframes() == ("1m", "5m", "15m", "1h")


def test_the_configured_order_and_duplicates_are_respected():
    assert timeframe_catalog.scan_timeframes("1h, 5m ,1h") == ("1h", "5m")


def test_a_frame_the_app_cannot_analyse_is_refused():
    with pytest.raises(ValueError, match="scan_timeframe_unsupported:4h"):
        timeframe_catalog.scan_timeframes("5m,4h")


def test_a_set_with_no_frames_is_refused_rather_than_defaulted():
    with pytest.raises(ValueError, match="scan_timeframe_set_empty"):
        timeframe_catalog.scan_timeframes(" , ")


def test_the_scan_pairs_use_the_configured_frames(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_SCAN_TIMEFRAMES", "5m,1h")
    pairs = main._auto_scan_pairs(["EURUSD", "XAUUSD"])
    assert pairs == [("EURUSD", "5m"), ("EURUSD", "1h"),
                     ("XAUUSD", "5m"), ("XAUUSD", "1h")]


def test_the_sweep_walks_the_trading_frame_by_default(monkeypatch):
    monkeypatch.delenv("LIVE_AUTO_SCAN_TIMEFRAMES", raising=False)
    frames = {frame for _symbol, frame in main._auto_scan_pairs(["EURUSD"])}
    assert frames == {"1h"}


def test_charting_keeps_every_frame_the_app_can_analyse():
    # The trading decision narrows the sweep, not the chart: a frame that cannot trade is
    # still a frame a person can look at.
    assert timeframe_catalog.TIMEFRAMES == ("1m", "5m", "15m", "1h")
    assert timeframe_catalog.trading_timeframe() == "1h"
