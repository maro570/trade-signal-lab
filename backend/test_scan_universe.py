"""The scan scope decides what a sweep costs, so its arithmetic is tested directly."""
import pytest

from timeframe_catalog import TIMEFRAMES

from scan_universe import (
    CURATED_LIQUID_INSTRUMENTS,
    DEFAULT_SCAN_BATCH,
    MAX_SCAN_BATCH,
    estimate_sweep_minutes,
    scan_batch_per_cycle,
    scan_mode,
    select_scan_universe,
)


FULL_UNIVERSE = ["AUDCAD", "AUDCHF", "AUDJPY", "EURUSD", "GBPUSD", "USDJPY", "USDCHF",
                 "USDCAD", "AUDUSD", "NZDUSD", "EURJPY", "GBPJPY", "XAUUSD", "XAGUSD",
                 "USOIL", "BTCUSD"]


def test_curated_is_the_default_scope(monkeypatch):
    monkeypatch.delenv("LIVE_AUTO_SCAN_UNIVERSE", raising=False)
    assert scan_mode() == "curated"


def test_full_universe_is_an_explicit_opt_in(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_SCAN_UNIVERSE", "full")
    assert scan_mode() == "full"


def test_an_unknown_scope_setting_falls_back_to_curated(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_SCAN_UNIVERSE", "everything")
    assert scan_mode() == "curated"


def test_curated_selection_keeps_its_priority_order():
    selected, missing = select_scan_universe(FULL_UNIVERSE, "curated")
    assert selected == [symbol for symbol in CURATED_LIQUID_INSTRUMENTS if symbol in FULL_UNIVERSE]
    assert selected[0] == "EURUSD"
    assert missing == []


def test_a_symbol_the_account_does_not_offer_is_reported_not_substituted():
    available = [symbol for symbol in FULL_UNIVERSE if symbol not in {"XAGUSD", "AUDUSD"}]
    selected, missing = select_scan_universe(available, "curated")
    assert "XAGUSD" not in selected and "AUDUSD" not in selected
    assert missing == ["AUDUSD", "XAGUSD"]
    assert set(selected) == set(CURATED_LIQUID_INSTRUMENTS) - {"AUDUSD", "XAGUSD"}


def test_full_scope_keeps_every_instrument_the_account_offers():
    selected, missing = select_scan_universe(FULL_UNIVERSE, "full")
    assert selected == sorted(set(FULL_UNIVERSE))
    assert missing == []


def test_batch_defaults_and_is_bounded(monkeypatch):
    monkeypatch.delenv("LIVE_AUTO_SCAN_BATCH", raising=False)
    assert scan_batch_per_cycle() == DEFAULT_SCAN_BATCH
    monkeypatch.setenv("LIVE_AUTO_SCAN_BATCH", "99")
    assert scan_batch_per_cycle() == MAX_SCAN_BATCH
    monkeypatch.setenv("LIVE_AUTO_SCAN_BATCH", "0")
    assert scan_batch_per_cycle() == 1
    monkeypatch.setenv("LIVE_AUTO_SCAN_BATCH", "not-a-number")
    assert scan_batch_per_cycle() == DEFAULT_SCAN_BATCH


def test_sweep_estimate_needs_a_measurement_before_it_reports_anything():
    assert estimate_sweep_minutes(612, 0, 3) is None
    assert estimate_sweep_minutes(0, 150, 3) is None


def test_batching_only_removes_the_poll_gap_between_slots():
    unbatched = estimate_sweep_minutes(40, 150, 1, poll_seconds=30)
    batched = estimate_sweep_minutes(40, 150, 3, poll_seconds=30)
    assert unbatched == pytest.approx(120.0)
    assert batched == pytest.approx(round((40 / 3) * (3 * 150 + 30) / 60, 1))
    assert batched < unbatched


def test_every_curated_symbol_can_be_sized_on_a_usd_account():
    """Sizing needs the quote currency to be the account currency.

    auto_live.size_position refuses an instrument whose quote is not the account
    currency, so a yen or Swiss cross can never reach an order on a USD account and
    every slot spent on one is a slot not spent on an instrument that can trade.
    """
    assert CURATED_LIQUID_INSTRUMENTS == ("EURUSD", "GBPUSD", "AUDUSD", "NZDUSD",
                                         "XAUUSD", "XAGUSD")
    assert all(symbol.endswith("USD") for symbol in CURATED_LIQUID_INSTRUMENTS)


def test_the_curated_sweep_is_measured_in_minutes_not_hours():
    # One slot per curated instrument per supported frame, both derived from the code.
    curated_slots = len(CURATED_LIQUID_INSTRUMENTS) * len(TIMEFRAMES)
    assert curated_slots == 24
    assert estimate_sweep_minutes(curated_slots, 150, 3, poll_seconds=30) < 120
