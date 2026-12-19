"""The demo auto-arm retries a throttled broker instead of giving up on the first try.

On 19 Dec 2026 at 10:15Z the app woke, the resume's live broker read hit an HTTP 429, and
the demo stayed disarmed until a person noticed. The resume is correct to refuse when it
cannot verify the account, so the fix is to ask again rather than to weaken the check.
These tests hold the two halves that matter: a transient failure is retried, and a reason
that retrying cannot change stops it at once.
"""
import asyncio

import main


def _run(monkeypatch, script, attempts=15):
    calls = []

    def fake_resume():
        calls.append(1)
        return script.pop(0) if script else {"resumed": False,
                                             "reason": "broker_read_failed:ExnessAPIError"}

    monkeypatch.setattr(main, "_demo_autoresume_after_restart", fake_resume)
    asyncio.run(main._demo_autoresume_with_retry(attempts=attempts, delay=0))
    return len(calls)


def test_a_throttled_broker_is_retried_until_the_book_arms(monkeypatch):
    script = [{"resumed": False, "reason": "broker_read_failed:ExnessAPIError"},
              {"resumed": False, "reason": "broker_read_failed:ExnessAPIError"},
              {"resumed": True, "reason": "armed_demo_after_restart"}]
    assert _run(monkeypatch, script) == 3


def test_a_user_stop_is_never_retried(monkeypatch):
    assert _run(monkeypatch, [{"resumed": False, "reason": "stopped_by_user"}]) == 1


def test_an_armed_book_is_never_retried(monkeypatch):
    assert _run(monkeypatch, [{"resumed": False, "reason": "already_armed"}]) == 1


def test_closed_gates_stop_the_retries(monkeypatch):
    assert _run(monkeypatch, [{"resumed": False, "reason": "demo_gates_closed:['x']"}]) == 1


def test_a_broker_that_never_recovers_stops_at_the_cap(monkeypatch):
    assert _run(monkeypatch, [], attempts=4) == 4
