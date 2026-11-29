from execution_cost_monitor import build_execution_cost_report


def test_spread_and_commission_are_measured_from_broker_fields_without_fake_slippage():
    quotes = {"candles": [
        {"time": "2026-01-01T00:00:00Z",
         "bid": {"open": 1.1000, "high": 1.1010, "low": 1.0990, "close": 1.1005},
         "ask": {"open": 1.1002, "high": 1.1012, "low": 1.0992, "close": 1.1007}}
        for _ in range(70)
    ]}
    deals = {"items": [
        {"deal": {"deal_id": str(i), "instrument": "EURUSD",
                  "volume": "0.01", "commission": "0.03"}}
        for i in range(35)
    ], "has_more": False}
    report = build_execution_cost_report(
        candle_payload=quotes, deal_payload=deals,
        point_digits=5, account_currency="USD")
    assert report["spread"]["samples"] == 140
    assert report["spread"]["mean_price"] == 0.0002
    assert report["spread"]["mean_points"] == 20.0
    assert report["spread"]["validated"] is True
    assert report["commission"]["samples"] == 35
    assert report["commission"]["total_by_currency"]["USD"] == 1.05
    assert report["commission"]["validated"] is True
    assert report["slippage"]["validated"] is False
    assert report["cost_model_validated"] is False
    assert report["live_eligible"] is False


def test_missing_quote_or_commission_fields_remain_unknown_not_zero():
    report = build_execution_cost_report(
        candle_payload={"candles": [{"time": "2026-01-01T00:00:00Z",
                                      "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.1}]},
        deal_payload={"items": [{"deal": {"deal_id": "1", "volume": "0.01"}}],
                      "has_more": True},
        point_digits=5, account_currency="USD")
    assert report["spread"]["samples"] == 0
    assert report["spread"]["mean_price"] is None
    assert report["commission"]["samples"] == 0
    assert report["commission"]["total_by_currency"] == {}
    assert report["deal_history_complete"] is False
    assert report["slippage"]["status"] == "not_measurable"
    assert report["cost_model_validated"] is False


def test_exness_cost_endpoint_is_admin_protected_and_read_only(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("APP_CONFIG_TOKEN", "c" * 40)

    class FakeReadClient:
        account_id = "123456"
        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()
        def read_account(self):
            return {"account_id": "123456", "currency": "USD"}
        def read_instrument_conditions(self, instrument):
            return {"instrument": instrument, "point_digits": 5}
        def read_candles(self, instrument, timeframe, start, count, price_type):
            assert price_type == "both"
            return {"candles": []}
        def read_deals(self, **kwargs):
            if kwargs.get("cursor") is None:
                assert kwargs.get("from_time") == "2026-01-01T00:00:00Z"
                assert kwargs.get("instrument") == "EURUSD"
                return {"items": [], "has_more": True, "next_cursor": "opaque-next"}
            assert kwargs.get("cursor") == "opaque-next"
            assert kwargs.get("from_time") is None
            assert kwargs.get("instrument") is None
            return {"items": [], "has_more": False}

    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    client = TestClient(main.app)
    denied = client.get("/exness/research/execution-costs", params={
        "account_mode": "demo", "instrument": "EURUSD",
        "from_time": "2026-01-01T00:00:00Z"})
    assert denied.status_code == 403

    allowed = client.get("/exness/research/execution-costs",
        headers={"X-Admin-Token": "c" * 40}, params={
            "account_mode": "demo", "instrument": "EURUSD",
            "from_time": "2026-01-01T00:00:00Z"})
    assert allowed.status_code == 200, allowed.text
    payload = allowed.json()
    report = payload["execution_costs"]
    assert payload["deal_history_pages_read"] == 2
    assert report["deal_history_complete"] is True
    assert report["execution"] == "read_only_cost_diagnostics_no_orders_sent"
    assert report["slippage"]["validated"] is False
    assert report["cost_model_validated"] is False


def test_slippage_is_measured_only_from_correlated_decision_quote_and_fill_pairs():
    observations = [{
        "bid": 1.10000, "ask": 1.10020, "fill_price": 1.10025,
        "direction": "buy", "point_digits": 5
    } for _ in range(30)]
    report = build_execution_cost_report(
        candle_payload={"candles": []}, deal_payload={"items": [], "has_more": False},
        point_digits=5, account_currency="USD", slippage_observations=observations)
    assert report["slippage"]["samples"] == 30
    assert report["slippage"]["mean_adverse_points"] == 5.0
    assert report["slippage"]["adverse_fill_rate_pct"] == 100.0
    assert report["slippage"]["validated"] is True
    assert report["cost_model_validated"] is False  # spread/commission evidence is still absent


def test_sell_slippage_uses_decision_bid_and_preserves_price_improvement():
    observations = [{
        "bid": 1.10020, "ask": 1.10040, "fill_price": 1.10015,
        "direction": "sell", "point_digits": 5
    } for _ in range(30)]
    report = build_execution_cost_report(
        candle_payload={"candles": []}, deal_payload={"items": [], "has_more": False},
        point_digits=5, slippage_observations=observations)
    assert report["slippage"]["mean_adverse_points"] == 5.0
    assert report["slippage"]["validated"] is True


def test_execution_quote_and_fill_journal_matches_by_account_and_request(tmp_path, monkeypatch):
    from live_execution_store import (
        record_execution_quote, record_execution_fill, execution_cost_observations,
    )
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "execution-cost.sqlite3"))
    assert record_execution_quote(
        account_mode="demo", client_request_id="open-demo-001",
        instrument="EURUSD", action="open", bid=1.1000, ask=1.1002,
        quote_timestamp="2026-11-29T15:00:00Z", point_digits=5) is True
    assert record_execution_quote(
        account_mode="demo", client_request_id="open-demo-001",
        instrument="EURUSD", action="open", bid=1.1000, ask=1.1002,
        quote_timestamp="2026-11-29T15:00:00Z", point_digits=5) is False
    assert record_execution_fill(
        account_mode="demo", client_request_id="open-demo-001",
        deal_id="1001", position_id="9001", instrument="EURUSD",
        direction="buy", fill_price=1.1003,
        fill_timestamp="2026-11-29T15:00:00.100Z", volume="0.01") is True
    assert record_execution_fill(
        account_mode="demo", client_request_id="open-demo-001",
        deal_id="1001", position_id="9001", instrument="EURUSD",
        direction="buy", fill_price=1.1003,
        fill_timestamp="2026-11-29T15:00:00.100Z", volume="0.01") is False
    observations = execution_cost_observations("demo", "EURUSD")
    assert len(observations) == 1
    assert observations[0]["action"] == "open"
    assert observations[0]["fill_price"] == 1.1003
    assert execution_cost_observations("real", "EURUSD") == []


def test_execution_cost_report_calculates_slippage_only_from_matched_fill_quotes():
    report = build_execution_cost_report(
        candle_payload={"candles": []}, deal_payload={"items": [], "has_more": False},
        point_digits=5, slippage_observations=[
            {"bid": 1.1000, "ask": 1.1002, "fill_price": 1.1003,
             "point_digits": 5, "direction": "buy"},
            {"bid": 1.1000, "ask": 1.1002, "fill_price": 1.0999,
             "point_digits": 5, "direction": "sell"},
        ])
    assert report["slippage"]["samples"] == 2
    assert report["slippage"]["mean_adverse_points"] == 10.0
    assert report["slippage"]["adverse_fill_rate_pct"] == 100.0
    assert report["slippage"]["validated"] is False
    assert report["cost_model_validated"] is False
