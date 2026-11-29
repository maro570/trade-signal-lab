from execution_cost_monitor import build_execution_cost_report


def test_spread_and_commission_are_measured_from_broker_fields_without_fake_slippage():
    quotes = {"candles": [
        {"time": "2026-01-01T00:00:00Z",
         "bid": {"open": 1.1000, "high": 1.1010, "low": 1.0990, "close": 1.1005},
         "ask": {"open": 1.1002, "high": 1.1012, "low": 1.0992, "close": 1.1007}}
        for _ in range(40)
    ]}
    deals = {"items": [
        {"deal": {"deal_id": str(i), "instrument": "EURUSD",
                  "volume": "0.01", "commission": "0.03"}}
        for i in range(35)
    ], "has_more": False}
    report = build_execution_cost_report(
        candle_payload=quotes, deal_payload=deals,
        point_digits=5, account_currency="USD")
    assert report["spread"]["samples"] == 160
    assert report["spread"]["mean_price"] == 0.0002
    assert report["spread"]["mean_points"] == 2.0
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
