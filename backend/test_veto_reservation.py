"""The veto has to be able to reach a provider after the review has run.

Every ledger row was veto_unavailable, and the cause was quota starvation rather than a
broken provider: the review reserved the free tier through the router, the veto's ask path
only checked the cooldown, and by the time a candidate asked, every provider was cooling
down from 429s. These tests hold the two halves of the fix.
"""
import asyncio
import os

import ai_provider_router as router
import trade_veto


def _fresh(tmp_path, monkeypatch, caps):
    monkeypatch.setenv("TSL_AI_PROVIDER_DB_PATH", str(tmp_path / "providers.sqlite3"))
    for name, request_cap in caps.items():
        monkeypatch.setenv(f"TSL_AI_{name.upper()}_DAILY_REQUEST_CAP", str(request_cap))
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "groq,gemini,zai,cloudflare")


def test_a_veto_reservation_holds_the_provider_against_a_general_one(tmp_path, monkeypatch):
    _fresh(tmp_path, monkeypatch, {"groq": 10})
    assert router.reserve_request("groq", 100, now=1_800_000_000, lane="veto")
    assert not router.reserve_request("groq", 100, now=1_800_000_001, lane="general")
    # The veto lane itself is not blocked by its own reservation.
    assert router.reserve_request("groq", 100, now=1_800_000_002, lane="veto")


def test_headroom_reports_what_could_still_serve(tmp_path, monkeypatch):
    _fresh(tmp_path, monkeypatch, {"groq": 1, "gemini": 5})
    assert router.headroom_providers(["groq", "gemini"], now=1_800_000_000) == ["groq", "gemini"]
    router.reserve_request("groq", 10, now=1_800_000_000)
    assert router.headroom_providers(["groq", "gemini"], now=1_800_000_001) == ["gemini"]


def test_a_veto_still_gets_a_provider_after_the_review_has_taken_the_others(tmp_path, monkeypatch):
    _fresh(tmp_path, monkeypatch, {"groq": 5, "gemini": 5})
    # The review takes groq only because gemini still has headroom after it.
    assert router.headroom_providers(["gemini"], now=1_800_000_000) == ["gemini"]
    assert router.reserve_request("groq", 100, now=1_800_000_000)
    # A veto arriving afterwards finds gemini live rather than refused.
    assert router.reserve_request("gemini", 900, now=1_800_000_001, lane="veto")


def test_configured_providers_only_so_an_absent_key_is_not_attempted(monkeypatch):
    for name in ("GROQ_API_KEY", "GEMINI_API_KEY", "ZAI_API_KEY", "CLOUDFLARE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "x")
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "groq,gemini,zai,cloudflare")
    chosen = trade_veto.default_providers()
    assert "groq" in chosen and "gemini" in chosen
    assert "cloudflare" not in chosen


def test_ask_veto_says_so_when_the_router_refuses_the_reservation(tmp_path, monkeypatch):
    _fresh(tmp_path, monkeypatch, {"groq": 0})
    monkeypatch.setattr(router, "reserve_request", lambda *a, **k: False)
    monkeypatch.setattr(trade_veto, "default_providers", lambda: ("groq",))
    result = asyncio.run(trade_veto.ask_veto({"instrument": "EURUSD"}))
    assert result["status"] == "veto_unavailable"
    assert result["attempts"][0]["status"] == "skipped_quota_or_cooldown"


def test_a_veto_reservation_is_released_when_the_veto_finishes(tmp_path, monkeypatch):
    """The bug the reviewer found: a finished veto must not keep the provider stamped.

    Without the release, every provider the veto ever used stayed held by the "veto" lane
    and the supervisor review was refused on it for the rest of the day - a slow silent
    strip of providers out of the review.
    """
    _fresh(tmp_path, monkeypatch, {"groq": 10})
    assert router.reserve_request("groq", 900, now=1_800_000_000, lane="veto")
    router.record_result("groq", "ok", now=1_800_000_001, estimated_tokens=900, reserved=True)
    # The veto is done, so the provider is the review's again.
    assert router.reserve_request("groq", 100, now=1_800_000_002, lane="general")


def test_a_provider_held_by_the_other_lane_is_not_counted_as_headroom(tmp_path, monkeypatch):
    _fresh(tmp_path, monkeypatch, {"groq": 10, "gemini": 10})
    assert router.reserve_request("groq", 900, now=1_800_000_000, lane="veto")
    # The review cannot count the veto's provider, and the veto can still see its own
    # reservation plus the free one.
    assert router.headroom_providers(["groq", "gemini"], now=1_800_000_001) == ["gemini"]
    assert router.headroom_providers(["groq", "gemini"], now=1_800_000_001,
                                     lane="veto") == ["groq", "gemini"]


def test_a_provider_that_raises_releases_its_reservation(tmp_path, monkeypatch):
    """The leak the reviewer found: a raising ask_text never reached record_result, so the
    reservation stayed held with its lane stamped and the other lane could never use it."""
    _fresh(tmp_path, monkeypatch, {"groq": 10})

    async def boom(name, instructions, user, *, timeout=20.0, max_tokens=300, schema=None):
        raise RuntimeError("provider exploded")

    monkeypatch.setattr(trade_veto.ai_advisors, "ask_text", boom)
    monkeypatch.setattr(trade_veto, "default_providers", lambda: ("groq",))

    result = asyncio.run(trade_veto.ask_veto({"instrument": "EURUSD"}))
    assert result["status"] == "veto_unavailable"
    assert result["attempts"][0]["status"] == "error"

    state = router.status()["groq"]
    assert int(state.get("reserved_requests_today", 0) or 0) == 0
    # And the provider is usable by the other lane straight away.
    assert router.reserve_request("groq", 100, lane="general")
