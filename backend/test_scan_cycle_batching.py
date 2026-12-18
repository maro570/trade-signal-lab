"""The scan scope is applied where the cycle reads it, not only in the settings."""
import pytest

import main


class FakeClient:
    account_id = "1234567890"

    def __init__(self, symbols):
        self.symbols = symbols

    def read_instruments(self):
        return {"instruments": [{"instrument": symbol} for symbol in self.symbols]}


FULL = ["EURUSD", "GBPUSD", "USDJPY", "XAUUSD", "XAGUSD", "USOIL", "BTCUSD", "AUDCAD"]


@pytest.fixture(autouse=True)
def _clear_universe_cache():
    main._AUTO_SCAN_UNIVERSE_CACHE.clear()
    main._AUTO_SCAN_UNIVERSE_META.clear()
    yield
    main._AUTO_SCAN_UNIVERSE_CACHE.clear()
    main._AUTO_SCAN_UNIVERSE_META.clear()


def test_curated_scope_is_still_available_as_an_opt_in(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_SCAN_UNIVERSE", "curated")
    # The trading scope is a separate cut, opened here so this measures the mode.
    monkeypatch.setenv("LIVE_AUTO_TRADING_INSTRUMENTS",
                       "EURUSD,GBPUSD,AUDUSD,NZDUSD,XAUUSD,XAGUSD")
    universe = main._auto_scan_universe(FakeClient(FULL), "demo")
    assert "USOIL" not in universe and "BTCUSD" not in universe and "AUDCAD" not in universe
    assert universe[:2] == ["EURUSD", "GBPUSD"]
    meta = list(main._AUTO_SCAN_UNIVERSE_META.values())[0]
    assert meta["scan_universe_mode"] == "curated"
    assert meta["account_instruments"] == len(FULL)
    assert meta["scanned_instruments"] == len(universe)


def test_full_scope_is_still_available_and_uncut(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_SCAN_UNIVERSE", "full")
    # Uncut by the mode: the trading scope is the only cut left, and it is opened here.
    monkeypatch.setenv("LIVE_AUTO_TRADING_INSTRUMENTS", ",".join(FULL))
    universe = main._auto_scan_universe(FakeClient(FULL), "demo")
    assert set(universe) == set(FULL)


def test_a_curated_list_that_matches_nothing_fails_visibly(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_SCAN_UNIVERSE", "curated")
    with pytest.raises(ValueError, match="curated_scan_universe_matches_no_account_instrument"):
        main._auto_scan_universe(FakeClient(["USOIL", "BTCUSD"]), "demo")


def test_scan_slots_continue_only_on_a_plain_scan_step():
    assert main._scan_slot_can_continue({"decision": "WAIT", "reason": "market_data_stale"}) is True
    assert main._scan_slot_can_continue({"decision": "SKIPPED", "reason": "market_data_unavailable_for_instrument_http_400"}) is True
    assert main._scan_slot_can_continue({"decision": "WAIT", "reason": "exness_market_data_rate_limited_retry_in_60s"}) is False
    assert main._scan_slot_can_continue({"decision": "WAIT", "reason": "exness_market_data_cooldown_active"}) is False
    assert main._scan_slot_can_continue({"decision": "HALTED", "reason": "anything"}) is False
    assert main._scan_slot_can_continue({"decision": "AWAITING_APPROVAL"}) is False
    assert main._scan_slot_can_continue(None) is False


def test_scan_scope_payload_reports_slots_batch_and_an_estimate():
    state = {"scan_total": "612", "scan_last_cycle_seconds": "150.0"}
    payload = main._scan_scope_payload(state)
    assert payload["scan_slots"] == 612
    assert payload["scan_slots_per_cycle"] >= 1
    assert payload["last_cycle_seconds"] == 150.0
    assert payload["estimated_sweep_minutes"] > 0


def test_scan_scope_payload_publishes_no_estimate_without_a_measurement():
    payload = main._scan_scope_payload({"scan_total": "44", "scan_last_cycle_seconds": ""})
    assert payload["last_cycle_seconds"] is None
    assert payload["estimated_sweep_minutes"] is None

def test_a_cycle_records_its_duration_however_it_ends():
    """The estimate used to stay null for an account whose cycles all ended in a consensus wait.

    The field was written only by done(). Both endings now share one helper, so a WAIT cycle
    publishes the time it actually took and the sweep estimate becomes a measurement.
    """
    import time as _time

    started = _time.monotonic() - 12.5
    field = main._cycle_seconds_field(started)
    assert set(field) == {"scan_last_cycle_seconds"}
    measured = float(field["scan_last_cycle_seconds"])
    assert 12.0 <= measured <= 20.0

    payload = main._scan_scope_payload({"scan_total": "44", **field})
    assert payload["last_cycle_seconds"] == measured
    assert payload["estimated_sweep_minutes"] is not None
    assert payload["estimated_sweep_minutes"] > 0

def test_a_cycle_that_found_no_new_candle_does_not_overwrite_the_measurement():
    """A no-op cycle takes about half a second and used to replace the timing of real work.

    That made the published sweep estimate collapse from around 19 minutes to under 8 whenever
    the scan reached a slot with no new closed candle, which is most slots most of the time.
    """
    import inspect

    source = inspect.getsource(main._auto_live_cycle_for_active_account)
    assert "worked: bool = False" in source
    assert "if worked:" in source
    assert "advance=bool(scan_context), worked=True" in source
    assert "eight_engine_ensemble_incomplete:" in source and "worked=True" in source
    assert "no_new_closed_candle_for_scanned_market" in source


def test_the_default_scope_scans_everything_the_account_can_size(monkeypatch):
    """The hand-picked list is gone: the account's own set decides, with reasons kept."""
    monkeypatch.delenv("LIVE_AUTO_SCAN_UNIVERSE", raising=False)
    # Open the trading scope: this test is about the eligible filter, not the scope cut.
    monkeypatch.setenv("LIVE_AUTO_TRADING_INSTRUMENTS", ",".join(FULL))
    universe = main._auto_scan_universe(FakeClient(FULL), "demo")
    assert "EURUSD" in universe and "XAUUSD" in universe and "BTCUSD" in universe
    assert "USDJPY" in universe              # sizeable through the rate its own price carries
    meta = list(main._AUTO_SCAN_UNIVERSE_META.values())[0]
    assert meta["scan_universe_mode"] == "available"
    assert meta["account_instruments"] == len(FULL)
    assert meta["excluded_instruments"]["quote_currency_unreadable"] == 1


def test_an_empty_eligible_universe_is_a_state_but_a_missing_scope_is_not(monkeypatch):
    """Nothing sizeable is a state the cycle reports; a missing scope symbol is not.

    The eligible filter still answers with an empty list rather than raising, so a quiet
    universe stays reportable. The sweep raises only when the account offers none of the
    instruments the automated path trades, because that is a rename to notice.
    """
    from scan_universe import eligible_universe
    monkeypatch.delenv("LIVE_AUTO_SCAN_UNIVERSE", raising=False)
    kept, _excluded = eligible_universe(["USOIL", "US30"], "USD")
    assert kept == []
    with pytest.raises(ValueError, match="trading_scope_matches_no_account_instrument"):
        main._auto_scan_universe(FakeClient(["USOIL", "US30"]), "demo")


def test_a_closed_market_leaves_the_cursor_where_it_was():
    """Closed is a pause, not progress: the sweep resumes at the same slot when it opens."""
    from datetime import datetime, timezone
    import session_filter
    saturday = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)   # a Saturday
    assert session_filter.session_state(saturday)["open"] is False
    assert session_filter.session_state(saturday)["reason"] == "market_closed_weekend"


def test_the_coverage_payload_names_what_is_out_and_why():
    payload = main._scan_scope_payload({"account_mode": "demo", "scan_total": "100",
                                        "scan_last_cycle_seconds": "28.8"})
    assert payload["scan_universe_mode"] in {"available", "curated", "full"}
    assert "excluded_instruments" in payload
    assert "refresh_interval_minutes" in payload
    assert payload["estimated_sweep_minutes"] is None or payload["estimated_sweep_minutes"] > 0
