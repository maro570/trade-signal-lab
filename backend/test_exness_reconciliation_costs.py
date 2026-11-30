import pytest
import ai_supervisor
import main
from live_execution_store import record_execution_quote, record_execution_fill


@pytest.mark.parametrize("close_volume,close_fee,close_swap", [
    ("0.005", "0.00", "0.00"),
    ("0.01", None, "0.00"),
    ("0.01", "0.00", None),
])
def test_demo_reconciler_rejects_partial_or_cost_incomplete_close(
        tmp_path, monkeypatch, close_volume, close_fee, close_swap):
    monkeypatch.setenv("TSL_AI_LEARNING_DB_PATH", str(tmp_path / "learning.sqlite3"))
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "execution.sqlite3"))
    assert ai_supervisor.record_candidate_attribution(
        "candidate-cost-check", "request-cost-check", "strategy-cost-check",
        "EURUSD", "5m", "buy", 1767225600, {"strategy": "test"}
    )
    record_execution_quote(
        account_mode="demo", client_request_id="request-cost-check",
        instrument="EURUSD", action="open", bid=1.1, ask=1.1001,
        quote_timestamp="2026-01-01T00:00:00Z", point_digits=5
    )
    record_execution_fill(
        account_mode="demo", client_request_id="request-cost-check",
        deal_id="open-cost-check", position_id="position-cost-check",
        instrument="EURUSD", direction="buy", fill_price=1.1001,
        fill_timestamp="2026-01-01T00:00:01Z", volume="0.01",
        commission=0.1, swap=0.0, fee=0.0
    )
    deal = {"event_time": "2026-01-01T00:10:00Z", "deal": {
        "deal_id": "close-cost-check", "position_id": "position-cost-check",
        "type": "close", "instrument": "EURUSD", "volume": close_volume,
        "profit": {"amount": "2.00", "currency": "USD"},
        "commission": "0.10", "swap": close_swap, "fee": close_fee,
    }}
    result = main._ingest_demo_closed_deals([deal])
    assert result["outcomes_imported"] == 0
    assert result["outcomes_skipped"] == 1
    assert ai_supervisor.strategy_metrics("strategy-cost-check")["closed_demo_trades"] == 0
