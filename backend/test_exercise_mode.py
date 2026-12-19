"""Exercise mode can only ever run on a broker-verified demo book."""
from __future__ import annotations

import pytest

import exercise_mode


class _Client:
    def __init__(self, account=None, error=None):
        self._account = account
        self._error = error
        self.reads = 0

    def read_account(self):
        self.reads += 1
        if self._error is not None:
            raise self._error
        return self._account


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    exercise_mode.clear_cache()
    monkeypatch.delenv(exercise_mode.EXERCISE_ENV, raising=False)
    yield
    exercise_mode.clear_cache()


def test_off_unless_the_deployment_asks(monkeypatch):
    assert exercise_mode.requested() is False
    assert exercise_mode.active("demo", True) is False
    monkeypatch.setenv(exercise_mode.EXERCISE_ENV, "true")
    assert exercise_mode.active("demo", True) is True


def test_never_on_the_real_book(monkeypatch):
    monkeypatch.setenv(exercise_mode.EXERCISE_ENV, "true")
    assert exercise_mode.active("real", True) is False
    assert exercise_mode.active("real", False) is False
    assert exercise_mode.active("", True) is False
    assert exercise_mode.active(None, True) is False


def test_a_missing_broker_verdict_is_not_a_pass(monkeypatch):
    monkeypatch.setenv(exercise_mode.EXERCISE_ENV, "true")
    assert exercise_mode.active("demo", None) is False
    assert exercise_mode.active("demo", False) is False
    assert exercise_mode.active("demo", "true") is False


def test_switch_parsing_tolerates_case_and_space(monkeypatch):
    for value in ("true", " TRUE ", "True"):
        monkeypatch.setenv(exercise_mode.EXERCISE_ENV, value)
        assert exercise_mode.requested() is True
    for value in ("false", "", "yes", "1"):
        monkeypatch.setenv(exercise_mode.EXERCISE_ENV, value)
        assert exercise_mode.requested() is False


def test_verification_reads_the_broker_and_caches_the_verdict(monkeypatch):
    monkeypatch.setenv(exercise_mode.EXERCISE_ENV, "true")
    client = _Client({"is_demo": True})
    assert exercise_mode.verified(client, "demo") is True
    assert exercise_mode.active("demo", exercise_mode.verified(client, "demo")) is True
    assert exercise_mode.verified(client, "demo") is True
    assert client.reads == 1


def test_a_real_profile_never_verifies_as_demo(monkeypatch):
    monkeypatch.setenv(exercise_mode.EXERCISE_ENV, "true")
    client = _Client({"is_demo": False})
    assert exercise_mode.verified(client, "demo") is False
    assert exercise_mode.active("demo", exercise_mode.verified(client, "demo")) is False


def test_a_failed_read_is_not_cached_and_not_a_pass(monkeypatch):
    monkeypatch.setenv(exercise_mode.EXERCISE_ENV, "true")
    client = _Client(error=RuntimeError("broker down"))
    assert exercise_mode.verified(client, "demo") is False
    assert exercise_mode.verified(client, "demo") is False
    assert client.reads == 2


def test_the_real_mode_is_never_verified_at_all(monkeypatch):
    monkeypatch.setenv(exercise_mode.EXERCISE_ENV, "true")
    client = _Client({"is_demo": True})
    assert exercise_mode.verified(client, "real") is False
    assert client.reads == 0


def test_label_names_the_mode_without_claiming_an_edge():
    assert "no_edge_claim" in exercise_mode.label()
