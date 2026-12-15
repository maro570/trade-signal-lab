"""Tests for the durable backend single-instance guard."""
import pytest

import instance_guard


def test_instance_guard_rejects_second_owner_and_releases_for_restart(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    instance_guard.release_instance_lock()
    path = instance_guard.acquire_instance_lock()
    assert path == tmp_path / "backend_instance.lock"
    assert path.is_file()

    second = path.open("a+b")
    try:
        import fcntl
        with pytest.raises(BlockingIOError):
            fcntl.flock(second.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        second.close()

    instance_guard.release_instance_lock()
    assert instance_guard.acquire_instance_lock() == path
    instance_guard.release_instance_lock()
