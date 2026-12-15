"""Hermetic environment defaults for the backend test suite only."""
from __future__ import annotations

import os

import pytest


def pytest_configure(config):
    """Enable the local-only API test mode without weakening deployed defaults."""
    os.environ["TSL_ALLOW_INSECURE_LOCAL_DEV"] = "true"


@pytest.fixture(autouse=True)
def _isolate_backend_data_dir(monkeypatch, tmp_path):
    """Give every test its own data directory to prevent encrypted-profile leakage."""
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path / "tsl-data"))
