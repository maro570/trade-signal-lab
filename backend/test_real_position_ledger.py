import real_position_ledger


def _event(deal_id, kind, position_id, **fields):
    return {"event_time": "2026-12-05T00:00:00Z",
            "deal": {"deal_id": str(deal_id), "type": kind,
                     "position_id": position_id, **fields}}


def test_real_position_lifecycle_requires_matching_open_close_volume_and_cost_fields():
    result = real_position_ledger.build_position_ledger([
        _event(1, "open", "p1", volume="0.10", commission="-0.25"),
        _event(2, "close", "p1", volume="0.10", commission="-0.25",
               profit={"amount": "4.00", "currency": "USD"}),
        _event(3, "swap_fee", "p1", profit={"amount": "-0.10", "currency": "USD"}),
    ])
    assert result["positions_seen"] == 1
    assert result["closed_positions_reconciled"] == 1
    assert result["net_pnl_calculated"] is False
    assert result["real_learning_eligible_positions"] == 0
    assert result["positions"][0]["volume_fully_reconciled"] is True
    assert result["positions"][0]["commission_values_present"] is True
    assert result["positions"][0]["fee_values_present"] is True
    assert result["raw_identifiers_exposed"] is False
    assert "commission_currency_and_signed_fee_accounting_not_verified" in result["real_learning_blocker"]


def test_real_position_ledger_rejects_unmatched_partial_and_unlinked_fee_events():
    result = real_position_ledger.build_position_ledger([
        _event(1, "open", "p1", volume="0.20", commission="-0.2"),
        _event(2, "close", "p1", volume="0.10", commission="-0.2",
               profit={"amount": "1.0", "currency": "USD"}),
        _event(3, "swap_fee", "", profit={"amount": "-0.1", "currency": "USD"}),
    ])
    assert result["closed_positions_reconciled"] == 0
    assert result["unmatched_or_partial_positions"] == 1
    assert result["unlinked_fee_events"] == 1
    assert result["net_pnl_calculated"] is False


def test_real_position_ledger_handles_malformed_and_empty_events():
    empty = real_position_ledger.build_position_ledger([])
    assert empty["positions_seen"] == 0
    assert empty["net_pnl_calculated"] is False
    malformed = real_position_ledger.build_position_ledger([{}, {"deal": "bad"}])
    assert malformed["malformed_events"] == 2
    assert malformed["raw_identifiers_exposed"] is False
