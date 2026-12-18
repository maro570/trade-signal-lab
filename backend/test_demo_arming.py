"""Demo arming may skip the confirmation token; Real never may."""
from __future__ import annotations

import pytest

import auth_tokens

TOKEN = "c" * 40


@pytest.fixture(autouse=True)
def _confirmation_token(monkeypatch):
    monkeypatch.setenv("TSL_LIVE_CONFIRMATION_TOKEN", TOKEN)
    monkeypatch.delenv("TSL_DEMO_ARMING_REQUIRES_CONFIRMATION_TOKEN", raising=False)


def test_real_always_needs_the_token(monkeypatch):
    assert auth_tokens.live_arming_authorized("real", "", True) is False
    assert auth_tokens.live_arming_authorized("real", "", False) is False
    assert auth_tokens.live_arming_authorized("real", TOKEN, False) is True
    monkeypatch.setenv("TSL_DEMO_ARMING_REQUIRES_CONFIRMATION_TOKEN", "false")
    assert auth_tokens.live_arming_authorized("real", "", True) is False


def test_demo_needs_only_the_app_key_and_an_explicit_confirm():
    assert auth_tokens.live_arming_authorized("demo", "", True) is True
    assert auth_tokens.live_arming_authorized("demo", TOKEN, False) is True


def test_demo_without_an_explicit_confirm_is_refused():
    assert auth_tokens.live_arming_authorized("demo", "", False) is False
    assert auth_tokens.live_arming_authorized("demo", "", None) is False


@pytest.mark.parametrize("mode", ["", "Demo", "DEMO", "real ", "unknown", "live"])
def test_any_mode_other_than_exactly_demo_cannot_use_the_exemption(mode):
    assert auth_tokens.live_arming_authorized(mode, "", True) is False


def test_the_operator_can_require_the_token_for_demo_again(monkeypatch):
    monkeypatch.setenv("TSL_DEMO_ARMING_REQUIRES_CONFIRMATION_TOKEN", "true")
    assert auth_tokens.live_arming_authorized("demo", "", True) is False
    assert auth_tokens.live_arming_authorized("demo", TOKEN, True) is True


def _client():
    from fastapi.testclient import TestClient
    from main import app
    return TestClient(app)


def test_demo_start_accepts_the_app_key_with_an_explicit_confirm():
    response = _client().post("/exness/live/auto/start",
                              json={"account_mode": "demo", "confirm": True})
    assert response.status_code != 403


def test_demo_start_without_confirm_is_refused():
    response = _client().post("/exness/live/auto/start", json={"account_mode": "demo"})
    assert response.status_code in {403, 422}


def test_real_start_without_the_token_is_refused():
    response = _client().post("/exness/live/auto/start",
                              json={"account_mode": "real", "confirm": True})
    assert response.status_code == 403


def test_omitted_mode_defaults_to_demo_but_never_buys_the_exemption():
    """The documented default still applies, yet only an explicit demo gets the exemption."""
    assert auth_tokens.live_arming_authorized("demo", "", True, explicit_mode=False) is False
    response = _client().post("/exness/live/auto/start", json={"confirm": True})
    assert response.status_code == 403


def _arm_with_candidate(mode: str) -> str:
    import json
    import time

    import auto_live

    candidate_id = f"cand-{mode}-0001"
    candidate = {
        "candidate_id": candidate_id, "account_mode": mode, "instrument": "EURUSD",
        "timeframe": "5m", "expires_at": int(time.time()) + 120, "candle_timestamp": 1,
    }
    auto_live.set_state(armed="1", account_mode=mode, research_only="0",
                        pending_candidate=json.dumps(candidate),
                        pending_expires_at=str(candidate["expires_at"]),
                        pending_candidate_id=candidate_id)
    return candidate_id


def test_demo_candidate_approval_does_not_need_the_token():
    candidate_id = _arm_with_candidate("demo")
    response = _client().post("/exness/live/auto/approve",
                              json={"candidate_id": candidate_id, "account_mode": "demo", "confirm": True})
    assert response.status_code != 403


def test_demo_candidate_approval_without_confirm_is_refused():
    candidate_id = _arm_with_candidate("demo")
    response = _client().post("/exness/live/auto/approve",
                              json={"candidate_id": candidate_id, "account_mode": "demo"})
    assert response.status_code in {403, 422}


def test_a_real_candidate_can_never_use_the_demo_exemption():
    """The candidate's own mode is what authorizes, and real never qualifies."""
    assert auth_tokens.live_arming_authorized("real", "", True) is False
    assert auth_tokens.live_arming_authorized("real", TOKEN, False) is True


def test_demo_policy_change_does_not_need_the_token():
    response = _client().post("/exness/live/auto/approval-mode",
                              json={"require_trade_approval": True, "account_mode": "demo", "confirm": True})
    assert response.status_code != 403


def test_demo_policy_change_without_confirm_is_refused():
    response = _client().post("/exness/live/auto/approval-mode",
                              json={"require_trade_approval": True, "account_mode": "demo"})
    assert response.status_code in {403, 422}


def test_real_policy_change_still_needs_the_token():
    response = _client().post("/exness/live/auto/approval-mode",
                              json={"require_trade_approval": True, "account_mode": "real", "confirm": True})
    assert response.status_code == 403


def test_arming_records_the_scan_slot_count_not_the_instrument_count(tmp_path, monkeypatch):
    """A sweep is one slot per instrument per frame, so the status must count slots.

    Storing the instrument count made the status report 11 slots and a five-minute
    sweep for a curated list that is really 44 slots.
    """
    import auto_live
    import main
    from fastapi.testclient import TestClient
    from timeframe_catalog import scan_timeframes

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "slots.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "u" * 40)
    monkeypatch.setattr(main, "_auto_live_flags", lambda mode: None)
    monkeypatch.setattr(
        main, "exness_profile_status",
        lambda: {"demo": {"configured": True}, "real": {"configured": False}},
    )

    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            return cls()

        def read_account(self):
            return {"settings": {"currency": "USD", "trade_mode": "enabled",
                                 "account_status": "active"}}

        def read_snapshot(self):
            return {"account_state": {"balance": "1000.00", "equity": "1000.00"}}

        def read_deals(self, **kwargs):
            return {"items": [], "has_more": False}

    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    monkeypatch.setattr(main, "_auto_scan_universe",
                        lambda client, mode: ["EURUSD", "GBPUSD", "XAUUSD"])
    response = TestClient(main.app).post(
        "/exness/live/auto/start",
        headers={"X-Live-Trade-Confirm": "u" * 40},
        json={"account_mode": "demo", "instrument": "EURUSD", "timeframe": "5m",
              "scan_all_assets": True, "confirm": True},
    )
    assert response.status_code == 200, response.text
    # One slot per instrument per scanned frame. The count is derived from the configured
    # set, with the default set's arithmetic checked as a literal: 3 instruments x 1 frame.
    expected_slots = 3 * len(scan_timeframes())
    assert expected_slots == 3
    assert auto_live.get_state()["scan_total"] == str(expected_slots)
    assert response.json()["scan_scope"]["scan_slots"] == expected_slots
    # The automated path trades one frame: a 5m request arms on 1h and the status says so.
    assert auto_live.get_state()["timeframe"] == "1h"
    assert response.json()["timeframe_requested"] == "5m"
    assert "1h frame only" in response.json()["start_notice"]
    auto_live.halt("test_cleanup")
