"""The scan scope decides what a sweep costs, so its arithmetic is tested directly."""
import pytest

from timeframe_catalog import TIMEFRAMES

from scan_universe import (
    CURATED_LIQUID_INSTRUMENTS,
    eligible_universe,
    quote_currency_of,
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


def test_everything_sizeable_is_the_default_scope(monkeypatch):
    """A hand-picked list hid instruments the account trades; the default is now the
    account's own set, with the filters deciding."""
    monkeypatch.delenv("LIVE_AUTO_SCAN_UNIVERSE", raising=False)
    assert scan_mode() == "available"


def test_full_universe_is_an_explicit_opt_in(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_SCAN_UNIVERSE", "full")
    assert scan_mode() == "full"


def test_an_unknown_scope_setting_falls_back_to_available(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_SCAN_UNIVERSE", "everything")
    assert scan_mode() == "available"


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


def test_the_estimate_charges_the_measured_cycle_once_per_cycle():
    """The cycle time already contains the slots it evaluated; batching only saves the gap."""
    one_per_cycle = estimate_sweep_minutes(40, 150, 1, poll_seconds=30)
    three_per_cycle = estimate_sweep_minutes(40, 150, 3, poll_seconds=30)
    assert one_per_cycle == pytest.approx(120.0)                 # 40 cycles of 150s + 30s
    assert three_per_cycle == pytest.approx(round((40 / 3) * (150 + 30) / 60, 1))
    assert three_per_cycle < one_per_cycle


def test_a_cycle_that_evaluated_three_slots_is_not_charged_three_times():
    """The old formula multiplied the whole cycle by the batch, inflating the sweep."""
    honest = estimate_sweep_minutes(172, 20, 1, poll_seconds=30)
    assert honest == pytest.approx(round(172 * 50 / 60, 1))       # ~143 minutes
    old_formula = round((172 / 3) * (3 * 20 + 30) / 60, 1)
    assert honest != pytest.approx(old_formula)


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


def test_a_slot_is_due_only_when_its_frame_can_have_closed_a_candle():
    from datetime import datetime, timezone
    from scan_universe import newest_closed_candle_ts, slot_is_due

    # 21:30:00 UTC. The 21:00 hourly candle is still open, so 20:00 is the newest closed.
    now = int(datetime(2026, 12, 16, 21, 30, tzinfo=timezone.utc).timestamp())
    assert newest_closed_candle_ts("1h", now) == now - 1800 - 3600
    assert slot_is_due("1h", now - 1800 - 3600, now) is False
    assert slot_is_due("1h", now - 1800 - 3600 - 3600, now) is True
    # The 21:30 five-minute candle is still open; 21:25 is the newest closed one.
    assert newest_closed_candle_ts("5m", now) == now - 300
    assert slot_is_due("5m", now - 300, now) is False
    assert slot_is_due("5m", now - 600, now) is True
    # A one-minute frame closes every minute, so it is due one minute later.
    assert slot_is_due("1m", now - 60, now + 60) is True


def test_a_slot_never_evaluated_or_on_an_unknown_frame_is_always_due():
    from datetime import datetime, timezone
    from scan_universe import newest_closed_candle_ts, slot_is_due

    now = int(datetime(2026, 12, 16, 21, 30, tzinfo=timezone.utc).timestamp())
    assert slot_is_due("1h", 0, now) is True
    assert newest_closed_candle_ts("4h", now) is None
    assert slot_is_due("4h", now, now) is True


def test_available_scope_walks_everything_the_account_offers():
    selected, missing = select_scan_universe(FULL_UNIVERSE, "available")
    assert selected == sorted(set(FULL_UNIVERSE))
    assert missing == []


def test_a_symbols_quote_currency_is_read_from_its_name():
    assert quote_currency_of("EURUSD") == "USD"
    assert quote_currency_of("XAUUSD") == "USD"
    assert quote_currency_of("USDJPY") == "JPY"
    assert quote_currency_of("EURJPY") == "JPY"
    assert quote_currency_of("USOIL") is None
    assert quote_currency_of("US30") is None


def test_the_universe_keeps_a_cross_whose_rate_is_reachable():
    """EURJPY and GBPJPY are sizeable because USDJPY carries their rate; USDJPY because
    its own base is the account currency."""
    eligible, excluded = eligible_universe(FULL_UNIVERSE, "USD")
    assert "EURUSD" in eligible and "XAUUSD" in eligible and "BTCUSD" in eligible
    assert "USDJPY" in eligible and "EURJPY" in eligible and "GBPJPY" in eligible
    # AUDCAD and AUDCHF are sizeable too: USDCAD and USDCHF are in the universe and carry
    # their rates. Only a symbol with no readable currencies is out.
    assert set(eligible) == set(FULL_UNIVERSE) - {"USOIL"}
    assert excluded["quote_currency_unreadable"] == ["USOIL"]


def test_a_cross_with_no_rate_source_in_the_universe_is_excluded():
    eligible, excluded = eligible_universe(["EURUSD", "EURJPY"], "USD")
    assert eligible == ["EURUSD"]
    assert excluded["quote_currency_not_the_account_currency"] == ["EURJPY"]


def test_every_instrument_is_either_scanned_or_excluded_with_a_reason():
    eligible, excluded = eligible_universe(FULL_UNIVERSE, "USD")
    counted = set(eligible)
    for symbols in excluded.values():
        counted.update(symbols)
    assert counted == set(FULL_UNIVERSE)
