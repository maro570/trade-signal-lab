"""Single-process guard for a backend sharing durable state and background workers."""
from __future__ import annotations

import fcntl
import os
from pathlib import Path
from typing import IO

_LOCK_FILE: IO[bytes] | None = None


def _lock_path() -> Path:
    configured = os.getenv("TSL_DATA_DIR", "").strip()
    data_dir = Path(configured).expanduser() if configured else Path(__file__).resolve().parent / "data"
    return data_dir / "backend_instance.lock"


def acquire_instance_lock() -> Path:
    """Acquire a non-blocking exclusive flock; fail startup if another instance owns it."""
    global _LOCK_FILE
    if _LOCK_FILE is not None:
        return _lock_path()
    path = _lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_file = path.open("a+b")
    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock_file.close()
        raise RuntimeError("backend_instance_already_running") from None
    except Exception:
        lock_file.close()
        raise
    _LOCK_FILE = lock_file
    return path


def release_instance_lock() -> None:
    """Release the process lock during orderly application shutdown."""
    global _LOCK_FILE
    lock_file, _LOCK_FILE = _LOCK_FILE, None
    if lock_file is None:
        return
    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
    finally:
        lock_file.close()
