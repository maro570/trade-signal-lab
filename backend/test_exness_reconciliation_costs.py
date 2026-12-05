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
        deal_id="10001", position_id="position-cost-check",
        instrument="EURUSD", direction="buy", fill_price=1.1001,
        fill_timestamp="2026-01-01T00:00:01Z", volume="0.01",
        commission=0.1, swap=0.0, fee=0.0
    )
    deal = {"event_time": "2026-01-01T00:10:00Z", "deal": {
        "deal_id": "10002", "position_id": "position-cost-check",
        "type": "close", "instrument": "EURUSD", "volume": close_volume,
        "profit": {"amount": "2.00", "currency": "USD"},
        "commission": "0.10", "swap": close_swap, "fee": close_fee,
    }}
    result = main._ingest_demo_closed_deals([deal])
    assert result["outcomes_imported"] == 0
    assert result["outcomes_skipped"] == 1
    assert ai_supervisor.strategy_metrics("strategy-cost-check")["closed_demo_trades"] == 0


@pytest.mark.parametrize("timeframe,expected_broker_frame", [
    ("1m", "M1"), ("5m", "M5"), ("15m", "M15"),
    ("30m", "M30"), ("1h", "H1"), ("4h", "H4"),
])
def test_execution_cost_diagnostics_accepts_all_supported_timeframes(
        monkeypatch, timeframe, expected_broker_frame):
    observed = {}

    class FakeClient:
        account_id = "123456"

        def read_account(self):
            return {"account_id": self.account_id, "currency": "USD"}

        def read_instrument_conditions(self, instrument):
            return {"point_digits": 5}

        def read_candles(self, instrument, broker_frame, start, count, price_type):
            observed["broker_frame"] = broker_frame
            return {"items": []}

        def read_deals(self, **kwargs):
            return {"items": [], "has_more": False}

    monkeypatch.setenv("APP_CONFIG_TOKEN", "x" * 40)
    monkeypatch.setattr(main.ExnessReadOnlyClient, "from_profile",
                        classmethod(lambda cls, mode: FakeClient()))
    monkeypatch.setattr(main, "execution_cost_observations", lambda *args: [])
    import execution_cost_monitor
    monkeypatch.setattr(execution_cost_monitor, "build_execution_cost_report",
                        lambda **kwargs: {"status": "test_only"})

    result = main.exness_execution_cost_diagnostics(
        account_mode="demo", instrument="EURUSD", timeframe=timeframe,
        from_time="2026-01-01T00:00:00Z", x_admin_token="x" * 40)

    assert result["timeframe"] == timeframe
    assert observed["broker_frame"] == expected_broker_frame

