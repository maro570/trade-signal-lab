"""A blocked local opinion is recorded as absent with a reason, not as an empty opinion."""
import asyncio

import candidate_shadow
import local_ai_runtime
import trade_veto


def _candidate():
    return {"candidate_id": "c-absence-1", "instrument": "EURUSD", "timeframe": "5m",
            "direction": "BUY", "entry": "1.1000", "stop_loss": "1.0980",
            "take_profit": "1.1040", "strategy_score": 3.2, "candle_timestamp": 1000,
            "expires_at": 4000}


def test_a_memory_refusal_is_absent_with_its_numbers(monkeypatch):
    def refuse(evidence, timeout=None):
        raise RuntimeError("local_ai_memory_guard_blocked")
    monkeypatch.setattr(trade_veto, "ask_local", refuse)
    monkeypatch.setattr(local_ai_runtime, "status", lambda: {
        "reason": "insufficient_memory_headroom", "memory_guard_passed": False,
        "model_configured": True, "minimum_headroom_bytes": 900 * 1024 * 1024,
        "memory": {"available_bytes": 236 * 1024 * 1024,
                   "current_bytes": 1324 * 1024 * 1024,
                   "maximum_bytes": 1560 * 1024 * 1024},
        "inference_control": {"busy": False},
    })
    monkeypatch.setattr(trade_veto, "ask_veto", lambda *a, **k: _async({
        "verdict": "approve", "reason": "", "provider": "groq", "status": "ok", "attempts": []}))
    report = trade_veto.evaluate_candidate(_candidate(), None, None, providers=["groq"])
    local = report["local"]
    assert local["verdict"] == ""
    assert local["absent"] is True
    assert local["status"] == "blocked_memory"
    assert "memory guard refused" in local["reason"]
    assert "236" in local["reason"] and "900" in local["reason"]
    # The provider veto is still the enforced one and is unaffected.
    assert report["verdict"] == "approve"


def _async(value):
    async def run():
        return value
    return run()


def test_the_ledger_counts_absences_by_reason_and_keeps_them_out_of_the_sample(tmp_path):
    path = tmp_path / "shadow.db"
    candidate_shadow.record(_candidate(), created_at=1000, path=path,
                            local_veto={"verdict": "", "status": "blocked_memory",
                                        "reason": "local opinion absent: memory guard refused",
                                        "model": "", "view": ""})
    other = dict(_candidate(), candidate_id="c-absence-2", direction="SELL")
    candidate_shadow.record(other, created_at=1000, path=path,
                            local_veto={"verdict": "approve", "status": "ok",
                                        "reason": "levels look sane", "model": "qwen", "view": ""})
    tally = candidate_shadow.summary(path)
    assert tally["local_absent"] == {"blocked_memory": 1}
    assert tally["local_answered"] == 1
    # An absent opinion never becomes a verdict bucket.
    assert set(tally["by_opinion"]["local"]) == {"approve"}
