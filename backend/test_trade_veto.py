"""The AI opinion can refuse a candidate and can do nothing else."""
import asyncio
import json

import pytest

import ai_advisors
import trade_veto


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
    async def fake(name, instructions, user, *, timeout=20.0, max_tokens=300):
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
    async def fake(name, instructions, user, *, timeout=20.0, max_tokens=300):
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


def test_a_timeout_fails_open_and_says_so(monkeypatch):
    async def boom(name, instructions, user, *, timeout=20.0, max_tokens=300):
        raise TimeoutError("read timed out")
    monkeypatch.setattr(ai_advisors, "ask_text", boom)
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["verdict"] == trade_veto.APPROVE
    assert result["status"] == "veto_unavailable"
    assert result["attempts"] and result["attempts"][0]["error_type"] == "TimeoutError"


def test_a_provider_that_answers_nonsense_moves_to_the_next_one(monkeypatch):
    calls = []

    async def fake(name, instructions, user, *, timeout=20.0, max_tokens=300):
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
    async def fake(name, instructions, user, *, timeout=20.0, max_tokens=300):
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
    assert parsed == {"verdict": "veto", "reason": "thin evidence"}


def test_the_parser_reads_json_inside_prose():
    assert trade_veto.parse_verdict('Sure. {"verdict":"approve","reason":"fine"} Hope that helps.') \
        == {"verdict": "approve", "reason": "fine"}


def test_a_verdict_carries_no_power_to_create_or_resize_a_candidate(monkeypatch):
    monkeypatch.setattr(ai_advisors, "ask_text",
                        _answer("groq", '{"verdict": "approve", "volume": "9.99", "direction": "BUY"}'))
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert set(result) <= {"verdict", "reason", "provider", "status", "attempts", "local"}
    assert "volume" not in result and "direction" not in result
    assert set(result["local"]) <= {"verdict", "reason", "status", "model"}


def test_no_provider_answering_fails_open_rather_than_blocking(monkeypatch):
    async def down(name, instructions, user, *, timeout=20.0, max_tokens=300):
        return {"provider": name, "status": "provider_error", "http_status": 503}
    monkeypatch.setattr(ai_advisors, "ask_text", down)
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["verdict"] == trade_veto.APPROVE
    assert result["status"] == "veto_unavailable"
    assert len(result["attempts"]) == len(trade_veto.DEFAULT_PROVIDERS)


def test_a_provider_in_cooldown_is_skipped_rather_than_hammered(monkeypatch):
    monkeypatch.setattr(trade_veto, "_in_cooldown", lambda provider, now: provider == "groq")
    monkeypatch.setattr(ai_advisors, "ask_text",
                        _answer("gemini", '{"verdict": "approve", "reason": "fine"}'))
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["attempts"][0] == {"provider": "groq", "status": "skipped_cooldown"}
    assert result["provider"] == "gemini"


def test_the_veto_cannot_outlast_its_budget(monkeypatch):
    monkeypatch.setattr(trade_veto, "_in_cooldown", lambda provider, now: False)
    result = asyncio.run(trade_veto.ask_veto(_evidence(), budget_seconds=-1))
    assert result["verdict"] == trade_veto.APPROVE
    assert result["status"] == "veto_unavailable"
    assert {row["status"] for row in result["attempts"]} == {"skipped_budget_exhausted"}


def test_the_local_model_answers_on_every_candidate_but_never_blocks(monkeypatch):
    """Its verdict is recorded; only the provider veto is enforced."""
    async def local_chat(messages, *, max_tokens=200, system_prompt=None):
        return {"provider": "local", "model": "qwen2.5-0.5b-instruct",
                "reply": '{"verdict": "veto", "reason": "no clear structure"}'}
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
    async def local_chat(messages, *, max_tokens=200, system_prompt=None):
        raise RuntimeError("local_ai_busy_engine_batch")
    import local_ai_runtime
    monkeypatch.setattr(local_ai_runtime, "chat", local_chat)
    monkeypatch.setattr(ai_advisors, "ask_text",
                        _answer("groq", '{"verdict": "veto", "reason": "thin"}'))
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["local"]["status"] == "unavailable"
    assert result["local"]["verdict"] == ""
    assert result["verdict"] == trade_veto.VETO


def test_the_local_prompt_carries_only_the_trade_and_the_answer_shape(monkeypatch):
    """A 350M model only earns its place with one narrow job and a fixed output."""
    captured = {}

    async def local_chat(messages, *, max_tokens=200, system_prompt=None):
        captured["messages"] = messages
        captured["system"] = system_prompt
        captured["max_tokens"] = max_tokens
        return {"provider": "local", "model": "m",
                "reply": '{"verdict": "approve", "reason": "ok"}'}
    import local_ai_runtime
    monkeypatch.setattr(local_ai_runtime, "chat", local_chat)
    monkeypatch.setattr(ai_advisors, "ask_text",
                        _answer("groq", '{"verdict": "approve", "reason": "ok"}'))
    trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert captured["system"] == trade_veto.LOCAL_SYSTEM
    assert "nothing else" in captured["system"]
    assert "not an assistant" in captured["system"]
    assert len(captured["messages"]) == 1
    body = captured["messages"][0]["content"]
    assert "EURUSD" in body and "stop_loss" in body
    assert captured["max_tokens"] <= 160


def test_a_local_answer_that_is_not_a_verdict_is_treated_as_no_answer(monkeypatch):
    async def local_chat(messages, *, max_tokens=200, system_prompt=None):
        return {"provider": "local", "model": "m",
                "reply": "Gold looks strong here, I would buy it."}
    import local_ai_runtime
    monkeypatch.setattr(local_ai_runtime, "chat", local_chat)
    monkeypatch.setattr(ai_advisors, "ask_text",
                        _answer("groq", '{"verdict": "approve", "reason": "ok"}'))
    result = trade_veto.evaluate_candidate(_candidate(), _engine(), _strategy())
    assert result["local"]["status"] == "unreadable_answer"
    assert result["local"]["verdict"] == ""
    assert result["verdict"] == trade_veto.APPROVE
