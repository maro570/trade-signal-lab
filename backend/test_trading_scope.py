"""The automated trading path is narrowed to the 1h frame on EURUSD and USDJPY.

The owner's decision (2026-12-18): the automatic path trades the 1-hour frame only, on EURUSD
and USDJPY, and everything else leaves the trading scope. Charting, research and the account's
instrument list keep the whole universe and every frame; the sweep is the only route from a
candidate to an order, so the sweep is what gets bounded.
"""
import pytest

import main
import scan_universe
import timeframe_catalog


class FakeExness:
    def __init__(self, instruments):
        self.instruments = instruments

    def read_instruments(self):
        return {"instruments": self.instruments}


def test_the_default_trading_scope_is_the_two_instruments():
    assert scan_universe.trading_scope() == ("EURUSD", "USDJPY")


def test_the_scope_keeps_its_order_and_reports_what_it_dropped():
    kept, dropped, missing = scan_universe.restrict_to_trading_scope(
        ["USDJPY", "XAUUSD", "EURUSD", "GBPUSD"])
    assert kept == ["EURUSD", "USDJPY"]
    assert dropped == ["GBPUSD", "XAUUSD"]
    assert missing == []


def test_a_scope_symbol_the_account_does_not_offer_is_reported_not_skipped():
    kept, dropped, missing = scan_universe.restrict_to_trading_scope(["EURUSD"])
    assert kept == ["EURUSD"]
    assert dropped == []
    assert missing == ["USDJPY"]


def test_a_malformed_scope_raises_rather_than_shrinking_the_list():
    with pytest.raises(ValueError, match="trading_scope_symbol_invalid:EUR/USD"):
        scan_universe.trading_scope("EURUSD,EUR/USD")
    with pytest.raises(ValueError, match="trading_scope_set_empty"):
        scan_universe.trading_scope(" , ")


def test_the_scope_can_be_configured_for_a_measured_case(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_TRADING_INSTRUMENTS", " eurusd , usdjpy ,eurusd ")
    assert scan_universe.trading_scope() == ("EURUSD", "USDJPY")


def test_the_scan_universe_is_cut_to_the_trading_scope(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_SCAN_UNIVERSE", "full")
    main._AUTO_SCAN_UNIVERSE_CACHE.clear()
    client = FakeExness(["EURUSD", "USDJPY", "GBPUSD", "XAUUSD", "BTCUSD"])
    assert main._auto_scan_universe(client, "scope-test") == ["EURUSD", "USDJPY"]
    meta = main._AUTO_SCAN_UNIVERSE_META["scope-test:legacy:full"]
    assert meta["account_instruments"] == 5
    assert meta["scanned_instruments"] == 2
    assert meta["trading_scope"] == ["EURUSD", "USDJPY"]
    assert meta["trading_scope_missing"] == []
    # The shrink has a reason per instrument instead of looking like a missing feed.
    assert meta["excluded_instruments"]["outside_trading_scope"] == 3
    assert meta["excluded_sample"]["outside_trading_scope"] == ["BTCUSD", "GBPUSD", "XAUUSD"]
    main._AUTO_SCAN_UNIVERSE_CACHE.clear()


def test_a_scope_that_matches_nothing_fails_visibly(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_SCAN_UNIVERSE", "full")
    main._AUTO_SCAN_UNIVERSE_CACHE.clear()
    client = FakeExness(["GBPUSD", "XAUUSD"])
    with pytest.raises(ValueError, match="trading_scope_matches_no_account_instrument"):
        main._auto_scan_universe(client, "scope-empty")
    main._AUTO_SCAN_UNIVERSE_CACHE.clear()


def _arming_app(monkeypatch, tmp_path, universe):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "scope.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "u" * 40)
    monkeypatch.setattr(main, "_auto_live_flags", lambda mode: None)
    monkeypatch.setattr(
        main, "exness_profile_status",
        lambda: {"demo": {"configured": True}, "real": {"configured": False}},
    )

    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            return cls()

        def read_account(self):
            return {"settings": {"currency": "USD", "trade_mode": "enabled",
                                 "account_status": "active"}}

        def read_snapshot(self):
            return {"account_state": {"balance": "1000.00", "equity": "1000.00"}}

        def read_deals(self, **kwargs):
            return {"items": [], "has_more": False}

    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    monkeypatch.setattr(main, "_auto_scan_universe", lambda client, mode: list(universe))
    return TestClient(main.app)


def test_arming_on_another_frame_lands_on_the_trading_frame_and_says_so(tmp_path, monkeypatch):
    import auto_live

    client = _arming_app(monkeypatch, tmp_path, ["EURUSD", "USDJPY"])
    response = client.post(
        "/exness/live/auto/start",
        headers={"X-Live-Trade-Confirm": "u" * 40},
        json={"account_mode": "demo", "instrument": "EURUSD", "timeframe": "5m",
              "scan_all_assets": True, "confirm": True},
    )
    assert response.status_code == 200, response.text
    state = auto_live.get_state()
    assert state["timeframe"] == timeframe_catalog.trading_timeframe() == "1h"
    assert state["timeframe_requested"] == "5m"
    assert response.json()["timeframe_requested"] == "5m"
    assert response.json()["scan_scope"]["scan_slots"] == 2 * 1
    assert "1h frame only" in response.json()["start_notice"]
    auto_live.halt("test_cleanup")


def test_arming_one_instrument_outside_the_scope_is_refused(tmp_path, monkeypatch):
    import auto_live

    client = _arming_app(monkeypatch, tmp_path, ["EURUSD", "USDJPY", "XAUUSD"])
    response = client.post(
        "/exness/live/auto/start",
        headers={"X-Live-Trade-Confirm": "u" * 40},
        json={"account_mode": "demo", "instrument": "XAUUSD", "timeframe": "1h",
              "scan_all_assets": False, "confirm": True},
    )
    assert response.status_code == 422
    assert "instrument_outside_trading_scope:EURUSD,USDJPY" in response.text
    assert auto_live.get_state().get("armed") != "1"
    auto_live.halt("test_cleanup")
