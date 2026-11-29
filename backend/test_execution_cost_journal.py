from live_execution_store import (
    record_execution_quote, record_execution_fill, execution_cost_observations,
)


def test_execution_quote_and_fill_are_durable_correlated_and_idempotent(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "execution.sqlite3"))
    assert record_execution_quote(
        account_mode="demo", client_request_id="demo-open-001",
        instrument="EURUSD", action="open", bid=1.1, ask=1.1002,
        quote_timestamp="2026-11-29T15:00:00+00:00", point_digits=5,
    ) is True
    assert record_execution_quote(
        account_mode="demo", client_request_id="demo-open-001",
        instrument="EURUSD", action="open", bid=1.1, ask=1.1002,
        quote_timestamp="2026-11-29T15:00:00+00:00", point_digits=5,
    ) is False
    assert record_execution_fill(
        account_mode="demo", client_request_id="demo-open-001",
        deal_id="12345", position_id="98765", instrument="EURUSD",
        direction="buy", fill_price=1.10025,
        fill_timestamp="2026-11-29T15:00:00.100+00:00", volume="0.01",
    ) is True
    assert record_execution_fill(
        account_mode="demo", client_request_id="demo-open-001",
        deal_id="12345", position_id="98765", instrument="EURUSD",
        direction="buy", fill_price=1.10025,
        fill_timestamp="2026-11-29T15:00:00.100+00:00", volume="0.01",
    ) is False
    rows = execution_cost_observations("demo", "EURUSD")
    assert len(rows) == 1
    assert rows[0]["deal_id"] == "12345"
    assert rows[0]["bid"] == 1.1
    assert rows[0]["ask"] == 1.1002
    assert rows[0]["fill_price"] == 1.10025
    assert execution_cost_observations("real", "EURUSD") == []


def test_execution_fill_without_matching_decision_quote_is_not_counted(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "execution.sqlite3"))
    record_execution_fill(
        account_mode="real", client_request_id="real-open-001",
        deal_id="12346", position_id="98766", instrument="EURUSD",
        direction="sell", fill_price=1.1,
        fill_timestamp="2026-11-29T15:00:00+00:00", volume="0.01",
    )
    assert execution_cost_observations("real", "EURUSD") == []
