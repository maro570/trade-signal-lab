"""The order path must never read a cached loss figure.

A stale realized-loss snapshot is the one thing that could authorise an order the risk
guard should have refused, so the two call sites that sit in front of a broker order pin
`ttl_seconds=0`, and this file fails if either of them ever stops asking for a fresh
fetch or if a fresh fetch ever starts writing the shared cache.
"""
import inspect
from datetime import datetime, timezone

import daily_loss_guard
import main
from daily_realized_risk import fetch_today_deal_pages_cached


NOW = datetime(2026, 12, 16, 19, 0, tzinfo=timezone.utc)


def deal(deal_id, amount, *, commission="-0.50"):
    return {
        "event_time": NOW.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "deal": {
            "deal_id": str(deal_id),
            "type": "close",
            "commission": commission,
            "profit": {"amount": str(amount), "currency": "USD"},
        },
    }


class FakeClient:
    def __init__(self, account_id, items):
        self.account_id = account_id
        self.items = items
        self.calls = 0

    def read_deals(self, from_time=None, to_time=None, cursor=None, limit=100, **_):
        self.calls += 1
        return {"items": list(self.items), "has_more": False}


def verify_fresh(client, account_mode="demo"):
    return daily_loss_guard.verify(
        client, max_loss_pct=2, balance="1000", equity="1000",
        account_currency="USD", now=NOW, account_mode=account_mode, ttl_seconds=0,
    )


def test_a_cached_snapshot_is_not_used_when_the_order_path_asks_for_a_fresh_one():
    client = FakeClient("order-path-1", [deal(1, "-10.00")])
    # A cycle or an arming request has just cached today's history.
    fetch_today_deal_pages_cached(client, now=NOW, ttl_seconds=60)
    assert client.calls == 1

    # The order path must not accept that snapshot: the account has since closed a loss.
    client.items = [deal(1, "-10.00"), deal(2, "-40.00")]
    risk = verify_fresh(client)

    assert client.calls == 2
    assert risk["deal_count"] == 2
    assert risk["realized_pnl"] == "-51.00"  # two closes plus their two commissions
    detail = daily_loss_guard.status("demo", now=NOW)["daily_loss_guard_detail"]
    assert detail["deal_count"] == 2


def test_a_fresh_order_path_fetch_does_not_replace_the_shared_cache():
    client = FakeClient("order-path-2", [deal(1, "-5.00")])
    fetch_today_deal_pages_cached(client, now=NOW, ttl_seconds=60)
    assert client.calls == 1

    verify_fresh(client)
    assert client.calls == 2

    # The cached reader still reads: the fresh fetch above wrote nothing.
    fetch_today_deal_pages_cached(client, now=NOW, ttl_seconds=60)
    assert client.calls == 2
    fetch_today_deal_pages_cached(client, now=NOW, ttl_seconds=0)
    assert client.calls == 3


def test_both_order_path_call_sites_ask_for_a_fresh_fetch():
    sites = {
        "_auto_live_prepare_order": inspect.getsource(main._auto_live_prepare_order),
        "exness_live_auto_start": inspect.getsource(main.exness_live_auto_start),
    }
    for name, source in sites.items():
        assert "verify_daily_loss(" in source, name
        assert "ttl_seconds=0" in source, f"{name} no longer pins ttl_seconds=0"
        # No other ttl at an order call site, and no reliance on the default of 20 s.
        assert source.count("ttl_seconds=") == 1, name
        assert "fetch_today_deal_pages(" not in source, name


def test_the_shared_cache_default_is_still_the_short_one():
    # The default is for callers that only need evidence, never for a broker order.
    signature = inspect.signature(daily_loss_guard.verify)
    assert signature.parameters["ttl_seconds"].default == 20.0
