"""Demo closed-order history adapter backed by the shared account-scoped ledger."""
from __future__ import annotations

from typing import Any, Callable

import demo_history_sync as history
import order_history_sync_core as core


def _connect():
    return core.connect("demo", history)


def _read_state(db, account_key: str) -> dict[str, Any] | None:
    return core.read_state("demo", db, account_key)


def _write_state(db, account_key: str, state: dict[str, Any]) -> None:
    core.write_state("demo", history, db, account_key, state)


def status(account_id: str) -> dict[str, Any]:
    return core.status("demo", history, account_id)


def sync(account_id: str, limits_response: dict[str, Any],
         read_page: Callable[..., dict[str, Any]], max_pages: int = 10) -> dict[str, Any]:
    return core.sync("demo", history, account_id, limits_response, read_page, max_pages)
