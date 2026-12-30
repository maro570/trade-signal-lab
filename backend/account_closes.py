"""The loss brake's input: what this account actually closed, not what paper would have.

The brake used to be fed by `candidate_shadow.recent_closes()` - the simulated ledger. A run
of paper stop-outs then locked entries on an account that had lost nothing, and a run of
paper wins would have unlocked it after real losses. This module reads the account's own
record instead:

* the broker deals this deployment has synced for that account (`demo_history_deals`,
  `real_history_deals`), which is the broker's own account of what filled and closed;
* the positions this app managed and closed (`managed_positions`), which carries the close
  reason the brake needs.

Both are read-only. When neither holds anything the function returns an empty list and says
so in `basis`, because "no closed trades" is a fact about the account, while "the store could
not be read" is a different fact and must not silently unlock or lock the book. The caller
decides what to do with that, and records it.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

DEALS_TABLE_BY_MODE = {"demo": "demo_history_deals", "real": "real_history_deals"}
HISTORY_DB_BY_MODE = {"demo": "demo_history.sqlite3", "real": "real_history.sqlite3"}


def _data_dir() -> Path:
    import os
    return Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))


def _connect(path: Path) -> sqlite3.Connection | None:
    if not path.exists():
        return None
    try:
        return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
    except sqlite3.Error:
        return None


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _first(payload: dict[str, Any], names: tuple[str, ...]) -> Any:
    for name in names:
        if name in payload and payload[name] not in (None, ""):
            return payload[name]
    return None


def _epoch(value: Any) -> float | None:
    """A timestamp as a number, from either an epoch or the ISO string the broker sends.

    `float("2026-12-29T22:29:05Z")` raises, and it raised inside the deal reader the moment the
    rows started getting through: every close deal without a numeric close time took the whole
    diagnostic down with it.
    """
    number = _number(value)
    if number is not None:
        return number
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def _deal_of(payload: Any) -> dict[str, Any]:
    """The deal itself, from the row this deployment stores.

    The history table keeps the broker's envelope - `{"event_time": ..., "deal": {...}}` - so
    every field that matters sits one level down. Reading the envelope as if it were the deal
    found no symbol and no profit on every row, which is why a closed trade never reached the
    loss brake: the store was full and every row was skipped.
    """
    if not isinstance(payload, dict):
        return {}
    inner = payload.get("deal")
    return inner if isinstance(inner, dict) else payload


def deal_rows(mode: str, *, limit: int = 50, data_dir: Path | None = None) -> list[dict[str, Any]]:
    """Closed deals the broker reported for this account, newest first."""
    table = DEALS_TABLE_BY_MODE.get(str(mode))
    if not table:
        return []
    db = _connect((data_dir or _data_dir()) / HISTORY_DB_BY_MODE[str(mode)])
    if db is None:
        return []
    rows: list[dict[str, Any]] = []
    try:
        cursor = db.execute(
            f'SELECT deal_id, event_time, payload_json FROM "{table}" ORDER BY event_time DESC LIMIT ?',
            (max(1, int(limit)) * 2,))
        for deal_id, event_time, payload_json in cursor.fetchall():
            try:
                payload = json.loads(payload_json or "{}")
            except (TypeError, ValueError):
                payload = {}
            payload = _deal_of(payload)
            # Only a closing deal closes a position. An opening deal reports profit as zero,
            # which passed the "has a profit" test and was read as a close at the entry price:
            # that is why four of five sampled closes showed a price move in R and no money.
            deal_type = str(payload.get("type", "") or "").strip().lower()
            if deal_type and deal_type != "close":
                continue
            symbol = str(_first(payload, ("symbol", "instrument")) or "").upper()
            raw_profit = _first(payload, ("profit", "close_profit", "realized_profit",
                                          "net_profit", "gross_profit"))
            if isinstance(raw_profit, dict):
                # The broker reports money as {amount, currency}, not as a bare number. Reading
                # it as one skipped every close deal this account ever made, which is why the
                # deal store looked empty while it held 161 rows.
                raw_profit = _first(raw_profit, ("amount", "value", "net"))
            profit = _number(raw_profit)
            closed_at = _epoch(_first(payload, ("close_time", "closed_at", "time"))) or _epoch(event_time)
            if not symbol or profit is None:
                continue
            rows.append({"symbol": symbol, "timeframe": str(payload.get("timeframe", "") or ""),
                         "status": "stop" if profit < 0 else "target",
                         "closed_at": float(closed_at or 0),
                         "result_pct": None, "net_result_pct": None,
                         "source": "broker_deal", "deal_id": str(deal_id),
                         # What a journal ticket needs to be closed from the broker rather
                         # than from paper: which position it was, what it paid, and the price
                         # it left at when the broker reports one.
                         "position_id": str(payload.get("position_id") or "").strip(),
                         "profit": float(profit),
                         # The side that closed it, which is the opposite of the position's own
                         # side, and the deal type. A ticket opened and closed between two
                         # supervisor passes never gets a position id from a snapshot, so the
                         # deal is the only record that can bind and close it.
                         "side": str(_first(payload, ("side", "direction", "order_side")) or "").lower(),
                         "deal_type": str(payload.get("type", "") or "").lower(),
                         "close_price": _number(_first(payload, ("price", "close_price",
                                                                 "closePrice")))})
            if len(rows) >= max(1, int(limit)):
                break
    except sqlite3.Error:
        return []
    finally:
        db.close()
    return rows


def deal_probe(mode: str, *, limit: int = 3, data_dir: Path | None = None) -> dict[str, Any]:
    """What the synced broker deals actually contain, for the close-recording fix.

    Read-only and deliberately narrow: the journal records a close only from the broker's own
    deal, and matching one to a journal ticket needs the deal's position id and close price.
    This says whether those keys are there, instead of a fix being written on the assumption
    that they are.
    """
    table = DEALS_TABLE_BY_MODE.get(str(mode))
    if not table:
        return {"deals": 0, "reason": "no_table_for_mode"}
    db = _connect((data_dir or _data_dir()) / HISTORY_DB_BY_MODE[str(mode)])
    if db is None:
        return {"deals": 0, "reason": "history_db_unreadable"}
    try:
        rows = db.execute(
            f'SELECT payload_json FROM "{table}" ORDER BY event_time DESC LIMIT ?',
            (max(1, int(limit)),)).fetchall()
    except sqlite3.Error as exc:
        return {"deals": 0, "reason": "sqlite_error_" + type(exc).__name__}
    finally:
        db.close()
    samples = []
    for (payload_json,) in rows:
        try:
            payload = json.loads(payload_json or "{}")
        except (TypeError, ValueError):
            payload = {}
        payload = _deal_of(payload)
        if isinstance(payload, dict):
            samples.append({
                "keys": sorted(payload.keys())[:24],
                "has_position_id": bool(str(payload.get("position_id", "") or "").strip()),
                "has_price": any(key in payload for key in ("price", "close_price", "closePrice")),
                "has_profit": any(key in payload for key in ("profit", "close_profit", "realized_profit")),
            })
    return {"deals": len(samples), "samples": samples}


def managed_rows(*, limit: int = 50, data_dir: Path | None = None) -> list[dict[str, Any]]:
    """Positions this app opened and closed, with the reason the close was recorded."""
    db = _connect((data_dir or _data_dir()) / "managed_positions.sqlite3")
    if db is None:
        return []
    rows: list[dict[str, Any]] = []
    try:
        cursor = db.execute(
            "SELECT position_id, symbol, timeframe, closed_at, close_reason FROM managed_positions"
            " WHERE state = 'closed' AND closed_at IS NOT NULL ORDER BY closed_at DESC LIMIT ?",
            (max(1, int(limit)),))
        for position_id, symbol, timeframe, closed_at, reason in cursor.fetchall():
            rows.append({"symbol": str(symbol or "").upper(), "timeframe": str(timeframe or ""),
                         "status": str(reason or ""), "closed_at": float(closed_at or 0),
                         "result_pct": None, "net_result_pct": None,
                         "source": "managed_position", "deal_id": str(position_id)})
    except sqlite3.Error:
        return []
    finally:
        db.close()
    return rows


def account_closes(mode: str, *, limit: int = 50, data_dir: Path | None = None) -> dict[str, Any]:
    """The brake's input for one account, with the basis that produced it."""
    deals = deal_rows(mode, limit=limit, data_dir=data_dir)
    if deals:
        return {"closes": deals, "basis": "broker_deals", "count": len(deals)}
    managed = managed_rows(limit=limit, data_dir=data_dir)
    if managed:
        return {"closes": managed, "basis": "managed_positions", "count": len(managed)}
    return {"closes": [], "basis": "no_account_closes", "count": 0}
