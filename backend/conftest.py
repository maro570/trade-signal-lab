"""Hermetic environment defaults for the backend test suite only."""
from __future__ import annotations

import os
import shutil
import tempfile

_TEST_DATA_DIR: str | None = None


def pytest_configure(config):
    """Keep local tests isolated from deployment credentials and durable data."""
    global _TEST_DATA_DIR
    os.environ["TSL_ALLOW_INSECURE_LOCAL_DEV"] = "true"
    _TEST_DATA_DIR = tempfile.mkdtemp(prefix="trade-signal-lab-pytest-")
    os.environ["TSL_DATA_DIR"] = _TEST_DATA_DIR


def pytest_unconfigure(config):
    """Remove the per-session scratch data directory after all tests finish."""
    if _TEST_DATA_DIR:
        shutil.rmtree(_TEST_DATA_DIR, ignore_errors=True)
