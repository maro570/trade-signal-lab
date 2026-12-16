"""The daily-loss guard has to report what it measured, not a constant."""
from datetime import datetime, timedelta, timezone

import pytest

import auto_live
import daily_loss_guard
from daily_realized_risk import DealHistoryRateLimited, fetch_today_deal_pages, fetch_today_deal_pages_cached


NOW = datetime(2026, 12, 16, 18, 0, tzinfo=timezone.utc)


def deal(deal_id, deal_type, *, amount=None, commission=None, currency="USD", when=None):
    row = {
        "event_time": (when or NOW).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "deal": {"deal_id": str(deal_id), "type": deal_type, "commission": commission},
    }
    if amount is not None:
        row["deal"]["profit"] = {"amount": str(amount), "currency": currency}
    return row


class FakeClient:
    account_id = "1234567890"

    def __init__(self, pages=None, error=None):
        self.pages = pages if pages is not None else [
            {"items": [deal(1, "open", commission="-0.50"),
                       deal(2, "close", amount="-15.00", commission="-0.50")],
             "has_more": False}
        ]
        self.error = error
        self.calls = 0

    def read_deals(self, from_time=None, to_time=None, cursor=None, limit=100, **_):
        self.calls += 1
        if self.error is not None:
            raise self.error
        if cursor is None:
            return self.pages[0]
        index = int(cursor)
        return self.pages[index]


def verify(client=None, *, now=NOW, account_mode="demo", ttl_seconds=0):
    return daily_loss_guard.verify(
        client or FakeClient(), max_loss_pct=2, balance="983", equity="983",
        account_currency="USD", now=now, account_mode=account_mode, ttl_seconds=ttl_seconds,
    )


def test_a_completed_pagination_is_reported_as_verified_for_the_day():
    risk = verify()
    assert risk["breached"] is False
    status = daily_loss_guard.status("demo", now=NOW)
    assert status["daily_loss_guard_verified"] is True
    assert status["daily_loss_guard_status"] == "verified_today"
    detail = status["daily_loss_guard_detail"]
    assert detail["deal_count"] == 2
    assert detail["last_success_at"].startswith("2026-12-16")
    assert detail["reason"] == ""


def test_yesterdays_success_does_not_count_as_todays_evidence():
    verify()
    later = NOW + timedelta(days=1)
    status = daily_loss_guard.status("demo", now=later)
    assert status["daily_loss_guard_verified"] is False
    assert status["daily_loss_guard_status"] == "not_verified_today"


def test_nothing_measured_yet_is_reported_as_never_run():
    status = daily_loss_guard.status("demo", now=NOW)
    assert status["daily_loss_guard_verified"] is False
    assert status["daily_loss_guard_status"] == "never_run"
    assert status["daily_loss_guard_detail"]["last_attempt_at"] == ""


def test_a_rate_limited_pagination_is_named_and_keeps_the_last_success():
    verify()
    limited = FakeClient(error=RuntimeError("Exness request failed with HTTP 429 retry_after_seconds=42"))
    with pytest.raises(DealHistoryRateLimited) as caught:
        verify(limited)
    assert caught.value.retry_after_seconds == 42
    status = daily_loss_guard.status("demo", now=NOW)
    assert status["daily_loss_guard_status"] == "rate_limited"
    assert status["daily_loss_guard_verified"] is False
    detail = status["daily_loss_guard_detail"]
    assert "retry_in_42s" in detail["reason"]
    # The earlier success stays on record; only the day verdict is withdrawn.
    assert detail["last_success_at"].startswith("2026-12-16")
    assert detail["deal_count"] == 2


def test_a_broken_pagination_is_reported_as_failed_with_its_reason():
    broken = FakeClient(pages=[{"items": [{"deal": {"deal_id": "x1", "type": "close"}}], "has_more": False}])
    with pytest.raises(ValueError):
        verify(broken)
    status = daily_loss_guard.status("demo", now=NOW)
    assert status["daily_loss_guard_status"] == "failed"
    assert status["daily_loss_guard_verified"] is False
    assert "daily_deal_history_id_invalid" in status["daily_loss_guard_detail"]["reason"]


def test_verification_is_due_immediately_then_waits_for_the_interval(monkeypatch):
    monkeypatch.setenv("TSL_DAILY_LOSS_VERIFY_SECONDS", "600")
    assert daily_loss_guard.is_due("demo", now=NOW) is True
    verify()
    assert daily_loss_guard.is_due("demo", now=NOW + timedelta(seconds=60)) is False
    assert daily_loss_guard.is_due("demo", now=NOW + timedelta(seconds=601)) is True


def test_a_fresh_snapshot_is_shared_between_callers():
    client = FakeClient()
    fetch_today_deal_pages_cached(client, now=NOW, ttl_seconds=30)
    fetch_today_deal_pages_cached(client, now=NOW, ttl_seconds=30)
    assert client.calls == 1
    # ttl 0 is the order path: it always re-reads rather than trusting a snapshot.
    fetch_today_deal_pages_cached(client, now=NOW, ttl_seconds=0)
    assert client.calls == 2


def test_pages_are_paced_and_stop_at_the_first_throttle(monkeypatch):
    sleeps = []
    monkeypatch.setattr("daily_realized_risk._time.sleep", lambda seconds: sleeps.append(seconds))

    paged = FakeClient(pages=[
        {"items": [], "has_more": True, "next_cursor": "1"},
        {"items": [], "has_more": False},
    ])
    fetch_today_deal_pages(paged, now=NOW, page_delay_seconds=0.4)
    assert sleeps == [0.4]

    throttled = FakeClient(pages=[
        {"items": [], "has_more": True, "next_cursor": "1"},
        {"items": [], "has_more": False},
    ])

    def rate_limited(**kwargs):
        raise RuntimeError("Exness HTTP 429 cooldown active retry_after_seconds=120")

    throttled.read_deals = rate_limited
    with pytest.raises(DealHistoryRateLimited) as caught:
        fetch_today_deal_pages(throttled, now=NOW, page_delay_seconds=0)
    assert caught.value.retry_after_seconds == 120


def test_the_guard_is_recorded_per_account():
    verify(account_mode="demo")
    assert daily_loss_guard.status("demo", now=NOW)["daily_loss_guard_verified"] is True
    assert daily_loss_guard.status("real", now=NOW)["daily_loss_guard_verified"] is False


def test_guard_state_survives_a_state_read_of_another_account():
    verify(account_mode="real")
    assert auto_live.get_state("real")["daily_loss_guard_status"] == "verified"
    assert auto_live.get_state("demo")["daily_loss_guard_status"] == "never_run"
