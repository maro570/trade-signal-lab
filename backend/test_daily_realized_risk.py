from datetime import datetime, timezone
from decimal import Decimal

import pytest

from daily_realized_risk import fetch_today_deal_pages, evaluate_daily_loss


NOW = datetime(2026, 11, 29, 16, 0, tzinfo=timezone.utc)


def deal(deal_id, deal_type, *, amount=None, commission=None, currency="USD"):
    row = {
        "event_time": "2026-11-29T12:00:00Z",
        "deal": {
            "deal_id": str(deal_id),
            "type": deal_type,
            "commission": commission,
        },
    }
    if amount is not None:
        row["deal"]["profit"] = {"amount": str(amount), "currency": currency}
    if deal_type in {"swap_fee", "admin_fee"}:
        row["deal"]["position_id"] = "12345"
    return row


def evaluate(items, *, balance="983", equity="983", limit="2"):
    return evaluate_daily_loss(
        [{"items": items, "has_more": False}],
        balance=balance,
        equity=equity,
        account_currency="USD",
        max_loss_pct=limit,
        now=NOW,
    )


def test_daily_realized_loss_includes_close_profit_open_and_close_commission():
    rows = [
        deal(1, "open", commission="-0.50"),
        deal(2, "close", amount="-15.00", commission="-0.50"),
        deal(3, "swap_fee", amount="-1.00"),
    ]
    result = evaluate(rows)
    assert Decimal(result["realized_pnl"]) == Decimal("-17.00")
    assert Decimal(result["day_start_balance"]) == Decimal("1000.00")
    assert result["breached"] is False


def test_daily_loss_includes_current_floating_loss_and_trips_limit():
    rows = [
        deal(1, "open", commission="-0.50"),
        deal(2, "close", amount="-15.00", commission="-0.50"),
        deal(3, "swap_fee", amount="-1.00"),
    ]
    result = evaluate(rows, balance="983", equity="978")
    assert Decimal(result["floating_pnl"]) == Decimal("-5")
    assert Decimal(result["daily_total_pnl"]) == Decimal("-22.00")
    assert result["breached"] is True


def test_daily_profit_does_not_trip_loss_limit():
    result = evaluate([deal(1, "close", amount="25.00", commission="-1.00")],
                      balance="1024", equity="1024")
    assert Decimal(result["realized_pnl"]) == Decimal("24.00")
    assert result["breached"] is False


def test_duplicate_deal_across_pages_is_counted_once():
    row = deal(7, "close", amount="-3.00")
    result = evaluate_daily_loss(
        [{"items": [row], "has_more": False}, {"items": [row], "has_more": False}],
        balance="997", equity="997", account_currency="USD",
        max_loss_pct="2", now=NOW,
    )
    assert result["deal_count"] == 1
    assert result["realized_pnl"] == "-3.00"


def test_conflicting_duplicate_deal_fails_closed():
    first = deal(7, "close", amount="-3.00")
    second = deal(7, "close", amount="-4.00")
    with pytest.raises(ValueError, match="duplicate_conflict"):
        evaluate_daily_loss(
            [{"items": [first, second], "has_more": False}],
            balance="993", equity="993", account_currency="USD",
            max_loss_pct="2", now=NOW,
        )


def test_balance_operation_fails_closed():
    with pytest.raises(ValueError, match="balance_operation"):
        evaluate([deal(9, "balance", amount="100")])


def test_missing_profit_or_currency_mismatch_fails_closed():
    with pytest.raises(ValueError, match="profit_unavailable"):
        evaluate([deal(1, "close")])
    with pytest.raises(ValueError, match="currency_mismatch"):
        evaluate([deal(2, "close", amount="-1", currency="EUR")])


def test_history_pagination_is_complete_and_uses_opaque_cursor():
    class Client:
        def __init__(self):
            self.calls = []

        def read_deals(self, **kwargs):
            self.calls.append(kwargs)
            if len(self.calls) == 1:
                return {"items": [], "has_more": True, "next_cursor": "opaque/cursor"}
            return {"items": [], "has_more": False}

    client = Client()
    pages = fetch_today_deal_pages(client, NOW)
    assert len(pages) == 2
    assert client.calls[0]["from_time"] == "2026-11-29T00:00:00Z"
    assert client.calls[0]["to_time"] == "2026-11-29T16:00:00Z"
    assert client.calls[0]["limit"] == 200
    assert client.calls[1] == {"cursor": "opaque/cursor", "limit": 200}


def test_incomplete_or_repeating_history_cursor_fails_closed():
    class Client:
        def __init__(self):
            self.calls = 0

        def read_deals(self, **kwargs):
            self.calls += 1
            return {"items": [], "has_more": True, "next_cursor": "same"}

    with pytest.raises(ValueError, match="cursor_invalid"):
        fetch_today_deal_pages(Client(), NOW)


def test_daily_loss_rejects_naive_clock_and_invalid_balance():
    with pytest.raises(ValueError, match="timezone_aware"):
        evaluate_daily_loss([], balance="100", equity="100", account_currency="USD",
                            max_loss_pct="2", now=datetime(2026, 11, 29))
    with pytest.raises(ValueError, match="account_balance"):
        evaluate_daily_loss([], balance="not-a-number", equity="100", account_currency="USD",
                            max_loss_pct="2", now=NOW)
