"""The AI opinion can refuse a candidate and can do nothing else."""
import asyncio
import json

import pytest

import ai_advisors
import ai_provider_router
import trade_veto


@pytest.fixture(autouse=True)
def _router_grants_the_reservation(monkeypatch):
    """These tests are about the verdict, not the quota. The veto now reserves through the
    router before it asks, so the reservation is granted here and the quota behaviour is
    covered in test_veto_reservation.py."""
    monkeypatch.setattr(ai_provider_router, "reserve_request", lambda *a, **k: True)
    monkeypatch.setattr(ai_provider_router, "record_result", lambda *a, **k: None)


def _candidate():
    return {"candidate_id": "cand-1", "account_mode": "demo", "instrument": "EURUSD",
            "timeframe": "5m", "direction": "SELL", "entry": "1.10000",
            "stop_loss": "1.10100", "take_profit": "1.09800", "volume": "0.04",
            "notional": "4266.60", "requested_notional": "5000.00",
            "volume_clamped": "none", "risk_reward": 1.31}


def _engine():
    return {"engines_succeeded": 8, "median_return_pct": -0.0022, "return_dispersion_pct": 0.4,
            "votes": {"up": 1, "down": 6, "flat": 1},
            "engines": [{"engine_id": "chronos_2", "return_pct": -0.003}]}


def _strategy():
    return {"market_regime": "trend", "score": 3.0, "agreement_ratio": 1.0,
            "votes": {"BUY": 0, "SELL": 3},
            "strategy_signals": [{"strategy": "macd_roc_momentum", "family": "momentum",
                                  "direction": "SELL", "strength": 1}]}


def _answer(provider, text, model="test-model"):
    """One provider answering, reported under the name the caller expects."""
    async def fake(name, instructions, user, *, timeout=20.0, max_tokens=300, schema=None):
        return {"provider": provider, "status": "ok", "text": text, "model": model}
    return fake


def _evidence():
    return trade_veto.build_evidence(_candidate(), _engine(), _strategy())


def test_the_evidence_carries_the_facts_a_veto_needs():
    evidence = _evidence()
    assert evidence["symbol"] == "EURUSD"
    assert evidence["direction"] == "SELL"
    assert evidence["engine_median_return_pct"] == -0.0022
    assert evidence["strategy_score"] == 3.0
    assert evidence["strategy_signals"][0]["family"] == "momentum"
    assert evidence["volume_clamped"] == "none"
    # Nothing that identifies an account, a person or a credential travels with it.
    blob = json.dumps(evidence).lower()
    for forbidden in ("account_id", "password", "token", "login", "email"):
        assert forbidden not in blob


def test_an_approve_is_returned_and_changes_nothing(monkeypatch):
    monkeypatch.setattr(ai_advisors, "ask_text",
                        _answer("groq", '{"verdict": "approve", "reason": "clean setup"}'))
    candidate = _candidate()
    before = dict(candidate)
    result = trade_veto.evaluate_candidate(candidate, _engine(), _strategy())
    assert result["verdict"] == trade_veto.APPROVE
    assert result["provider"] == "groq"
    assert result["status"] == "ok"
    assert candidate == before


def test_a_veto_is_returned_with_its_reason_and_provider(monkeypatch):
    async def fake(name, instructions, user, *, timeout=20.0, max_tokens=300, schema=None):
        if name != "gemini":
            return {"provider": name, "status": "provider_error", "http_status": 429}
        return {"provider": name, "status": "ok",
                "text": '{"verdict": "veto", "reason": "chasing a stretched move"}',
                "model": "gemini-flash"}
    monkeypatch.setattr(ai_advisors, "ask_text", fake)
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["verdict"] == trade_veto.VETO
    assert result["reason"] == "chasing a stretched move"
    assert result["provider"] == "gemini"


def test_a_timeout_abstains_and_says_so(monkeypatch):
    async def boom(name, instructions, user, *, timeout=20.0, max_tokens=300, schema=None):
        raise TimeoutError("read timed out")
    monkeypatch.setattr(ai_advisors, "ask_text", boom)
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["verdict"] == trade_veto.VETO
    assert result["reason"] == "veto_unavailable"
    assert result["status"] == "veto_unavailable"
    assert result["attempts"] and result["attempts"][0]["error_type"] == "TimeoutError"


def test_a_provider_that_answers_nonsense_moves_to_the_next_one(monkeypatch):
    calls = []

    async def fake(name, instructions, user, *, timeout=20.0, max_tokens=300, schema=None):
        calls.append(name)
        if name == "groq":
            return {"provider": name, "status": "ok", "text": "I think this looks fine!", "model": "m"}
        return {"provider": name, "status": "ok",
                "text": '```json\n{"verdict": "veto", "reason": "no confluence"}\n```', "model": "m"}
    monkeypatch.setattr(ai_advisors, "ask_text", fake)
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert calls[:2] == ["groq", "gemini"]
    assert result["verdict"] == trade_veto.VETO
    assert result["provider"] == "gemini"


def test_an_http_error_is_skipped_and_recorded(monkeypatch):
    async def fake(name, instructions, user, *, timeout=20.0, max_tokens=300, schema=None):
        if name == "groq":
            return {"provider": name, "status": "provider_error", "http_status": 429}
        return {"provider": name, "status": "ok",
                "text": '{"verdict": "approve", "reason": "ok"}', "model": "m"}
    monkeypatch.setattr(ai_advisors, "ask_text", fake)
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["verdict"] == trade_veto.APPROVE
    assert result["attempts"][0] == {"provider": "groq", "status": "provider_error", "http_status": 429}


def test_the_parser_ignores_every_field_it_is_not_allowed_to_use():
    parsed = trade_veto.parse_verdict(
        '{"verdict": "veto", "reason": "thin evidence", "volume": "5.0", '
        '"direction": "BUY", "take_profit": "1.20000"}')
    assert parsed == {"verdict": "veto", "reason": "thin evidence", "view": ""}


def test_the_parser_reads_json_inside_prose():
    assert trade_veto.parse_verdict('Sure. {"verdict":"approve","reason":"fine"} Hope that helps.') \
        == {"verdict": "approve", "reason": "fine", "view": ""}


def test_a_verdict_carries_no_power_to_create_or_resize_a_candidate(monkeypatch):
    monkeypatch.setattr(ai_advisors, "ask_text",
                        _answer("groq", '{"verdict": "approve", "volume": "9.99", "direction": "BUY"}'))
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert set(result) <= {"verdict", "reason", "provider", "status", "attempts", "local"}
    assert "volume" not in result and "direction" not in result
    assert set(result["local"]) <= {"verdict", "reason", "status", "model", "view", "absent"}


def test_no_provider_answering_abstains_rather_than_blocking(monkeypatch):
    async def down(name, instructions, user, *, timeout=20.0, max_tokens=300, schema=None):
        return {"provider": name, "status": "provider_error", "http_status": 503}
    monkeypatch.setattr(ai_advisors, "ask_text", down)
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["verdict"] == trade_veto.VETO
    assert result["reason"] == "veto_unavailable"
    assert result["status"] == "veto_unavailable"
    assert len(result["attempts"]) == len(trade_veto.DEFAULT_PROVIDERS)


def test_a_provider_in_cooldown_is_skipped_rather_than_hammered(monkeypatch):
    monkeypatch.setattr(trade_veto, "_in_cooldown", lambda provider, now: provider == "groq")
    monkeypatch.setattr(ai_advisors, "ask_text",
                        _answer("gemini", '{"verdict": "approve", "reason": "fine"}'))
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["attempts"][0] == {"provider": "groq", "status": "skipped_cooldown"}
    assert result["provider"] == "gemini"


def test_the_veto_cannot_outlast_its_budget_and_abstains(monkeypatch):
    monkeypatch.setattr(trade_veto, "_in_cooldown", lambda provider, now: False)
    result = asyncio.run(trade_veto.ask_veto(_evidence(), budget_seconds=-1))
    assert result["verdict"] == trade_veto.VETO
    assert result["reason"] == "veto_unavailable"
    assert result["status"] == "veto_unavailable"
    assert {row["status"] for row in result["attempts"]} == {"skipped_budget_exhausted"}


def test_the_old_fail_open_behaviour_is_still_reachable_deliberately(monkeypatch):
    """The switch restores the old behaviour for a measured case; it is not a drift path."""
    monkeypatch.setenv(trade_veto.FAIL_CLOSED_ENV, "false")
    async def down(name, instructions, user, *, timeout=20.0, max_tokens=300, schema=None):
        return {"provider": name, "status": "provider_error", "http_status": 503}
    monkeypatch.setattr(ai_advisors, "ask_text", down)
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["verdict"] == trade_veto.APPROVE
    assert result["status"] == "veto_unavailable"


def test_the_local_model_answers_on_every_candidate_but_never_blocks(monkeypatch):
    """Its verdict is recorded; only the provider veto is enforced."""
    async def local_chat(messages, *, max_tokens=80):
        return {"provider": "local", "model": "qwen2.5-0.5b-instruct",
                "reply": "VETO | no clear structure"}
    import local_ai_runtime
    monkeypatch.setattr(local_ai_runtime, "chat", local_chat)
    monkeypatch.setattr(ai_advisors, "ask_text",
                        _answer("groq", '{"verdict": "approve", "reason": "clean"}'))
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["local"]["verdict"] == "veto"
    assert result["local"]["model"] == "qwen2.5-0.5b-instruct"
    assert result["verdict"] == trade_veto.APPROVE          # the provider decides
    assert result["provider"] == "groq"


def test_a_local_model_that_cannot_answer_does_not_stop_the_provider_veto(monkeypatch):
    async def local_chat(messages, *, max_tokens=80):
        raise RuntimeError("local_ai_busy_engine_batch")
    import local_ai_runtime
    monkeypatch.setattr(local_ai_runtime, "chat", local_chat)
    monkeypatch.setattr(ai_advisors, "ask_text",
                        _answer("groq", '{"verdict": "veto", "reason": "thin"}'))
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["local"]["status"] == "unavailable"
    assert result["local"]["verdict"] == ""
    assert result["verdict"] == trade_veto.VETO


def test_the_local_view_is_recorded_beside_the_verdict_and_never_acted_on(monkeypatch):
    async def local_chat(messages, *, max_tokens=80, system_prompt=None):
        return {"provider": "local", "model": "m",
                "reply": "APPROVE | trend continuation after a pullback"}
    import local_ai_runtime
    monkeypatch.setattr(local_ai_runtime, "chat", local_chat)
    monkeypatch.setattr(ai_advisors, "ask_text",
                        _answer("groq", '{"verdict": "approve", "reason": "ok"}'))
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["local"]["view"] == "trend continuation after a pullback"
    assert result["verdict"] == trade_veto.APPROVE
    assert set(result["local"]) == {"verdict", "reason", "status", "model", "view", "absent"}
    assert result["local"]["absent"] is False


def test_a_provider_that_answers_with_no_text_is_recorded_as_a_starved_budget(monkeypatch):
    """A 200 with empty content is what a reasoning model does when the budget is short."""
    async def fake(name, instructions, user, *, timeout=20.0, max_tokens=300, schema=None):
        if name == "groq":
            return {"provider": name, "status": "ok", "text": "", "model": "gpt-oss-20b",
                    "max_tokens": max_tokens}
        return {"provider": name, "status": "ok",
                "text": '{"verdict": "approve", "reason": "fine"}', "model": "m"}
    monkeypatch.setattr(ai_advisors, "ask_text", fake)
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["attempts"][0] == {"provider": "groq", "status": "empty_text",
                                     "model": "gpt-oss-20b",
                                     "max_tokens": trade_veto.VETO_MAX_TOKENS}
    assert result["provider"] == "gemini"


def test_the_veto_budget_leaves_room_for_a_reasoning_model_to_think(monkeypatch):
    seen = {}

    async def fake(name, instructions, user, *, timeout=20.0, max_tokens=300, schema=None):
        seen[name] = {"max_tokens": max_tokens, "schema": schema}
        return {"provider": name, "status": "ok",
                "text": '{"verdict": "approve", "reason": "ok"}', "model": "m"}
    monkeypatch.setattr(ai_advisors, "ask_text", fake)
    trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert seen["groq"]["max_tokens"] == trade_veto.VETO_MAX_TOKENS >= 800
    assert seen["groq"]["schema"] == ai_advisors.VERDICT_SCHEMA


def test_the_verdict_shape_is_asked_for_and_the_review_shape_is_not(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    veto_spec = ai_advisors.request_spec("gemini", "sys", "user", schema=ai_advisors.VERDICT_SCHEMA)
    assert veto_spec["body"]["response_format"]["schema"] == ai_advisors.VERDICT_SCHEMA
    assert "verdict" in veto_spec["body"]["response_format"]["schema"]["required"]
    review_spec = ai_advisors.request_spec("gemini", "sys", "user")
    assert review_spec["body"]["response_format"]["schema"] == ai_advisors.REVIEW_SCHEMA


def test_the_local_prompt_is_the_trade_not_the_dossier():
    prompt = trade_veto.build_local_prompt(_evidence())
    assert "EURUSD" in prompt and "1.10000" in prompt and "APPROVE" in prompt
    assert len(prompt) < 800                    # it was about 2,500 tokens as full JSON
    for forbidden in ("account_id", "password", "token", "login", "email"):
        assert forbidden not in prompt.lower()


def test_a_local_answer_that_says_neither_word_is_unavailable(monkeypatch):
    async def local_chat(messages, *, max_tokens=80):
        return {"provider": "local", "model": "m", "reply": "Hard to say from this alone."}
    import local_ai_runtime
    monkeypatch.setattr(local_ai_runtime, "chat", local_chat)
    monkeypatch.setattr(ai_advisors, "ask_text",
                        _answer("groq", '{"verdict": "approve", "reason": "ok"}'))
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["local"]["status"] == "unreadable_answer"
    assert result["local"]["verdict"] == ""        # never guessed into a verdict


def test_a_local_answer_that_echoes_the_instruction_is_not_a_verdict(monkeypatch):
    async def local_chat(messages, *, max_tokens=80):
        return {"provider": "local", "model": "m", "reply": "APPROVE | why, or VETO | why"}
    import local_ai_runtime
    monkeypatch.setattr(local_ai_runtime, "chat", local_chat)
    monkeypatch.setattr(ai_advisors, "ask_text",
                        _answer("groq", '{"verdict": "approve", "reason": "ok"}'))
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["local"]["status"] == "unreadable_answer"
    assert result["local"]["verdict"] == ""


def test_a_memory_guard_block_is_recorded_as_its_own_reason(monkeypatch):
    """The engine batch holds the memory the local model needs; say that, do not hide it."""
    async def local_chat(messages, *, max_tokens=80):
        raise RuntimeError("local_ai_memory_guard_blocked")
    import local_ai_runtime
    monkeypatch.setattr(local_ai_runtime, "chat", local_chat)
    monkeypatch.setattr(ai_advisors, "ask_text",
                        _answer("groq", '{"verdict": "approve", "reason": "ok"}'))
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["local"]["status"] == "blocked_memory"
    assert result["local"]["verdict"] == ""
    assert result["verdict"] == trade_veto.APPROVE   # the provider veto still decided


def test_a_local_timeout_is_recorded_as_a_timeout(monkeypatch):
    async def local_chat(messages, *, max_tokens=80):
        raise asyncio.TimeoutError()
    import local_ai_runtime
    monkeypatch.setattr(local_ai_runtime, "chat", local_chat)
    monkeypatch.setattr(ai_advisors, "ask_text",
                        _answer("groq", '{"verdict": "veto", "reason": "thin"}'))
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["local"]["status"] == "timeout"
    assert result["verdict"] == trade_veto.VETO
