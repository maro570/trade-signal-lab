"""Durable read-only Exness closed-order history ingestion for the Real account."""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import real_history_sync as history


def _connect() -> sqlite3.Connection:
    db = history._connect()
    db.execute("""CREATE TABLE IF NOT EXISTS real_history_order_state (
        account_fingerprint TEXT PRIMARY KEY,
        state_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS real_history_orders (
        account_fingerprint TEXT NOT NULL,
        order_id TEXT NOT NULL,
        event_time TEXT NOT NULL,
        order_state TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        first_seen_at TEXT NOT NULL,
        PRIMARY KEY(account_fingerprint, order_id)
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_real_history_orders_time ON real_history_orders(account_fingerprint,event_time)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_real_history_orders_state ON real_history_orders(account_fingerprint,order_state)")
    return db


def _read_state(db: sqlite3.Connection, account_key: str) -> dict[str, Any] | None:
    row = db.execute("SELECT state_json FROM real_history_order_state WHERE account_fingerprint=?",
                     (account_key,)).fetchone()
    return json.loads(row["state_json"]) if row else None


def _write_state(db: sqlite3.Connection, account_key: str, state: dict[str, Any]) -> None:
    db.execute("""INSERT INTO real_history_order_state(account_fingerprint,state_json,updated_at)
        VALUES(?,?,?) ON CONFLICT(account_fingerprint) DO UPDATE SET
        state_json=excluded.state_json,updated_at=excluded.updated_at""",
        (account_key, json.dumps(state, sort_keys=True), history._iso(datetime.now(timezone.utc))))


def status(account_id: str) -> dict[str, Any]:
    account_key = history.account_fingerprint(account_id)
    db = _connect()
    try:
        state = _read_state(db, account_key)
        total = db.execute("SELECT COUNT(*) FROM real_history_orders WHERE account_fingerprint=?",
                           (account_key,)).fetchone()[0]
        rows = db.execute("""SELECT order_state,COUNT(*) AS n FROM real_history_orders
            WHERE account_fingerprint=? GROUP BY order_state ORDER BY order_state""",
            (account_key,)).fetchall()
        bounds = db.execute("""SELECT MIN(event_time),MAX(event_time) FROM real_history_orders
            WHERE account_fingerprint=?""", (account_key,)).fetchone()
        return {
            "account_mode": "real",
            "orders_total": int(total),
            "order_state_counts": {row["order_state"]: int(row["n"]) for row in rows},
            "oldest_event_time": bounds[0],
            "newest_event_time": bounds[1],
            "api_allowed_window_complete": bool(state and state.get("completed")),
            "account_lifetime_complete": False,
            "coverage_start": state.get("coverage_start") if state else None,
            "coverage_end": state.get("coverage_end") if state else None,
            "history_age_days": state.get("history_age_days") if state else None,
            "history_range_days": state.get("history_range_days") if state else None,
            "pages_total": int(state.get("pages_total", 0)) if state else 0,
            "items_total": int(state.get("items_total", 0)) if state else 0,
            "coverage_scope": "current_exness_published_order_history_window_only",
            "execution": "read_only_order_history_no_orders_sent",
        }
    finally:
        db.close()


def sync(account_id: str, limits_response: dict[str, Any],
         read_page: Callable[..., dict[str, Any]], max_pages: int = 10) -> dict[str, Any]:
    """Read a bounded batch of closed order history and persist each page + cursor atomically."""
    if not isinstance(max_pages, int) or isinstance(max_pages, bool) or not 1 <= max_pages <= 50:
        raise ValueError("real_order_history_max_pages_must_be_1_to_50")
    age_days, range_days = history.extract_deal_history_limits(limits_response, "getOrdersHistory", "/v1/history/accounts/{account_id}/orders")
    min_interval = history.extract_deal_history_min_interval(limits_response, "getOrdersHistory", "/v1/history/accounts/{account_id}/orders")
    account_key = history.account_fingerprint(account_id)
    now = datetime.now(timezone.utc)
    db = _connect()
    pages_read = items_scanned = 0
    try:
        state = _read_state(db, account_key)
        if state is None:
            coverage_end = now - timedelta(seconds=2)
            coverage_start = coverage_end - timedelta(days=age_days)
            first_end = min(coverage_start + timedelta(days=range_days), coverage_end)
            state = {
                "status": "in_progress", "completed": False, "cursor": None,
                "coverage_start": history._iso(coverage_start),
                "coverage_end": history._iso(coverage_end),
                "window_start": history._iso(coverage_start),
                "window_end": history._iso(first_end),
                "history_age_days": age_days, "history_range_days": range_days,
                "pages_total": 0, "items_total": 0,
            }
            _write_state(db, account_key, state)

        while pages_read < max_pages and not state.get("completed"):
            last_request = state.get("last_page_requested_at")
            if last_request:
                previous = datetime.fromisoformat(str(last_request).replace("Z", "+00:00"))
                wait_seconds = min_interval - (datetime.now(timezone.utc) - previous).total_seconds()
                if wait_seconds > 0:
                    time.sleep(wait_seconds)
            state["last_page_requested_at"] = datetime.now(timezone.utc).isoformat()
            db.execute("BEGIN IMMEDIATE")
            try:
                _write_state(db, account_key, state)
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise

            cursor = state.get("cursor")
            if cursor:
                page = read_page(cursor=cursor, limit=200)
            else:
                page = read_page(from_time=state["window_start"],
                                 to_time=state["window_end"], limit=200)
            items = page.get("items") if isinstance(page, dict) else None
            has_more = page.get("has_more") if isinstance(page, dict) else None
            next_cursor = page.get("next_cursor") if isinstance(page, dict) else None
            if not isinstance(items, list) or not isinstance(has_more, bool):
                raise ValueError("exness_order_history_response_shape_invalid")
            if has_more and (not isinstance(next_cursor, str) or not next_cursor.strip()):
                raise ValueError("exness_order_history_pagination_cursor_missing")
            if has_more and cursor and next_cursor == cursor:
                raise ValueError("exness_order_history_pagination_cursor_not_advancing")

            normalized = []
            for item in items:
                if not isinstance(item, dict) or not isinstance(item.get("order"), dict):
                    raise ValueError("exness_order_history_item_shape_invalid")
                order = item["order"]
                order_id = str(order.get("order_id", "")).strip()
                event_time = item.get("event_time")
                order_state = str(order.get("state", "")).strip().lower()
                if not order_id or len(order_id) > 20 or not order_id.isdigit():
                    raise ValueError("exness_order_history_order_id_invalid")
                if order_state not in {"filled", "cancelled", "rejected"}:
                    raise ValueError("exness_order_history_closed_state_invalid")
                if not isinstance(event_time, str) or not event_time.strip():
                    raise ValueError("exness_order_history_event_time_missing")
                try:
                    stamp = datetime.fromisoformat(event_time.replace("Z", "+00:00"))
                    if stamp.tzinfo is None:
                        raise ValueError
                except ValueError:
                    raise ValueError("exness_order_history_event_time_invalid") from None
                normalized.append((order_id, history._iso(stamp), order_state,
                    json.dumps({"event_time": event_time, "order": order},
                               sort_keys=True, separators=(",", ":"), allow_nan=False)))

            db.execute("BEGIN IMMEDIATE")
            try:
                for order_id, event_time, order_state, payload in normalized:
                    db.execute("""INSERT OR IGNORE INTO real_history_orders
                        (account_fingerprint,order_id,event_time,order_state,payload_json,first_seen_at)
                        VALUES(?,?,?,?,?,?)""",
                        (account_key, order_id, event_time, order_state, payload,
                         history._iso(datetime.now(timezone.utc))))
                state["pages_total"] = int(state.get("pages_total", 0)) + 1
                state["items_total"] = int(state.get("items_total", 0)) + len(items)
                if has_more:
                    state["cursor"] = next_cursor
                else:
                    state["cursor"] = None
                    next_start = datetime.fromisoformat(state["window_end"].replace("Z", "+00:00"))
                    coverage_end = datetime.fromisoformat(state["coverage_end"].replace("Z", "+00:00"))
                    if next_start >= coverage_end:
                        state["completed"] = True
                        state["status"] = "completed"
                    else:
                        next_end = min(next_start + timedelta(days=range_days), coverage_end)
                        state["window_start"] = history._iso(next_start)
                        state["window_end"] = history._iso(next_end)
                _write_state(db, account_key, state)
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise
            pages_read += 1
            items_scanned += len(items)

        current = _read_state(db, account_key) or state
        return {
            "status": current.get("status", "in_progress"),
            "completed": bool(current.get("completed")),
            "pages_read": pages_read, "items_scanned": items_scanned,
            "pages_total": int(current.get("pages_total", 0)),
            "items_total": int(current.get("items_total", 0)),
            "coverage_start": current.get("coverage_start"),
            "coverage_end": current.get("coverage_end"),
            "history_age_days": age_days, "history_range_days": range_days,
            "minimum_request_interval_seconds": round(min_interval, 3),
            "execution": "read_only_real_order_history_no_orders_sent",
        }
    finally:
        db.close()
