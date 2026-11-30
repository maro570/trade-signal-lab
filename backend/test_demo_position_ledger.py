import demo_position_ledger


def _deal(deal_id, kind, position_id="700", volume=None, profit=None,
          commission="0.00", order_id=None):
    deal = {"deal_id": str(deal_id), "type": kind}
    if position_id is not None:
        deal["position_id"] = str(position_id)
    if volume is not None:
        deal["volume"] = str(volume)
    if profit is not None:
        deal["profit"] = {"amount": str(profit), "currency": "USD"}
    elif kind in {"open", "close"}:
        deal["profit"] = {"amount": "0.00", "currency": "USD"}
    if commission is not None:
        deal["commission"] = str(commission)
    if order_id is not None:
        deal["order_id"] = str(order_id)
    return {"event_time": "2026-01-01T00:00:00Z", "deal": deal}


def test_position_ledger_aggregates_partial_closes_and_all_cost_components():
    events = [
        _deal(1, "open", volume="0.03", commission="-0.03", order_id=11),
        _deal(2, "close", volume="0.01", profit="1.20", commission="-0.01", order_id=12),
        _deal(3, "close", volume="0.02", profit="2.40", commission="-0.02", order_id=13),
        _deal(4, "swap_fee", profit="-0.05", commission=None),
        _deal(5, "admin_fee", profit="-0.02", commission=None),
    ]
    report = demo_position_ledger.build_position_ledger(events)
    position = report["positions"][0]
    assert position["open_volume"] == "0.03"
    assert position["close_volume"] == "0.03"
    assert position["fully_closed"] is True
    assert position["gross_close_profit_by_currency"] == {"USD": "3.60"}
    assert position["commission_signed_by_currency"] == {"USD": "-0.06"}
    assert position["swap_fees_by_currency"] == {"USD": "-0.05"}
    assert position["admin_fees_by_currency"] == {"USD": "-0.02"}
    assert position["cost_components_complete"] is True
    assert position["net_pnl"] is None
    assert report["net_pnl_calculated"] is False


def test_partial_position_is_not_marked_cost_complete():
    report = demo_position_ledger.build_position_ledger([
        _deal(1, "open", volume="0.02", commission="-0.02"),
        _deal(2, "close", volume="0.01", profit="0.50", commission="-0.01"),
    ])
    position = report["positions"][0]
    assert position["fully_closed"] is False
    assert position["cost_components_complete"] is False
    assert position["missing_components"]["position_not_fully_closed"] == 1


def test_missing_commission_or_fee_position_id_is_never_assumed_zero():
    report = demo_position_ledger.build_position_ledger([
        _deal(1, "open", volume="0.01", commission=None),
        _deal(2, "close", volume="0.01", profit="0.80", commission="-0.01"),
        _deal(3, "swap_fee", position_id=None, profit="-0.03", commission=None),
    ])
    position = report["positions"][0]
    assert position["cost_components_complete"] is False
    assert position["missing_components"]["missing_or_invalid_commission"] == 1
    assert report["unallocated_position_fee_events"] == 1


def test_duplicate_deal_ids_are_ignored_and_volume_overclose_is_flagged():
    event = _deal(1, "open", volume="0.01", commission="-0.01")
    report = demo_position_ledger.build_position_ledger([
        event, event,
        _deal(2, "close", volume="0.02", profit="1.00", commission="-0.01"),
    ])
    assert report["duplicate_deal_events_ignored"] == 1
    assert report["positions"][0]["fully_closed"] is False
    assert report["positions"][0]["missing_components"]["close_volume_exceeds_open_volume"] == 1
