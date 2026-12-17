"""A fill is measured against the price we asked for, and never flattered."""
import execution_quality as eq


def test_slippage_is_signed_so_positive_is_always_bad_for_us():
    assert eq.signed_slippage("BUY", 1.10000, 1.10011) > 0      # filled higher: worse
    assert eq.signed_slippage("BUY", 1.10000, 1.09989) < 0      # filled lower: better
    assert eq.signed_slippage("SELL", 1.10000, 1.09989) > 0     # sold lower: worse
    assert eq.signed_slippage("SELL", 1.10000, 1.10011) < 0
    assert eq.signed_slippage("", 1.1, 1.1) is None


def test_an_unobserved_value_stays_none(tmp_path):
    row = eq.record(record_id="r-1", account_mode="demo", instrument="EURUSD", action="entry",
                    side="BUY", requested_price=1.1, filled_price=None, path=tmp_path / "q.db")
    assert row["slippage"] is None
    assert row["spread_at_request"] is None


def test_time_to_fill_and_the_hour_are_recorded(tmp_path):
    row = eq.record(record_id="r-2", account_mode="demo", instrument="eurusd", action="entry",
                    side="BUY", requested_price=1.1, filled_price=1.1001,
                    requested_at=1_700_000_000.0, filled_at=1_700_000_000.45,
                    spread_at_request=0.00012, path=tmp_path / "q.db")
    assert row["time_to_fill_ms"] == 450.0
    assert row["instrument"] == "EURUSD"
    assert row["hour_utc"] == 22
    assert row["slippage"] > 0


def test_the_same_record_twice_changes_nothing(tmp_path):
    path = tmp_path / "q.db"
    for _ in range(2):
        eq.record(record_id="r-3", account_mode="demo", instrument="EURUSD", action="exit",
                  side="SELL", requested_price=1.1, filled_price=1.0999, path=path)
    assert eq.summary(path=path)["fills"] == 1


def test_the_summary_groups_by_instrument_and_hour(tmp_path):
    path = tmp_path / "q.db"
    eq.record(record_id="a", account_mode="demo", instrument="EURUSD", action="entry", side="BUY",
              requested_price=1.1, filled_price=1.1001, requested_at=1_700_000_000.0,
              filled_at=1_700_000_000.2, spread_at_request=0.00010, path=path)
    eq.record(record_id="b", account_mode="demo", instrument="EURUSD", action="exit", side="SELL",
              requested_price=1.1, filled_price=1.1001, requested_at=1_700_000_100.0,
              filled_at=1_700_000_100.4, spread_at_request=0.00014, path=path)
    eq.record(record_id="c", account_mode="demo", instrument="XAUUSD", action="entry", side="BUY",
              requested_price=2000.0, filled_price=2000.2, requested_at=1_700_000_000.0,
              filled_at=1_700_000_000.6, spread_at_request=0.00030, path=path)
    report = eq.summary(path=path)
    assert report["fills"] == 3
    groups = {(row["instrument"], row["hour_utc"]): row for row in report["by_instrument_hour"]}
    eurusd = groups[("EURUSD", 22)]
    assert eurusd["fills"] == 2
    assert eurusd["average_spread_pct"] > 0
    assert eurusd["adverse_fill_share"] is not None
    assert groups[("XAUUSD", 22)]["average_time_to_fill_ms"] == 600.0


def test_an_empty_ledger_reports_nothing_rather_than_zero(tmp_path):
    report = eq.summary(path=tmp_path / "empty.db")
    assert report["fills"] == 0
    assert report["by_instrument_hour"] == []
