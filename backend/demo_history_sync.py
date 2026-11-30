"""Durable, account-scoped Exness Demo deal-history ingestion.

Stores every broker deal event before advancing the opaque pagination cursor.
The ledger is evidence storage only; it never submits or modifies broker orders.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable


def _db_path() -> Path:
    configured = os.getenv("TSL_DEMO_HISTORY_DB_PATH", "").strip()
    if configured:
        return Path(configured)
    data_dir = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    return data_dir / "demo_history.sqlite3"


def account_fingerprint(account_id: str) -> str:
    value = str(account_id).strip()
    if not value or len(value) > 20 or not value.isdigit():
        raise ValueError("invalid_demo_account_identity")
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=20, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=20000")
    db.execute("""CREATE TABLE IF NOT EXISTS demo_history_state (
        account_fingerprint TEXT PRIMARY KEY,
        state_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS demo_history_deals (
        account_fingerprint TEXT NOT NULL,
        deal_id TEXT NOT NULL,
        event_time TEXT NOT NULL,
        deal_type TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        learning_processed INTEGER NOT NULL DEFAULT 0,
        first_seen_at TEXT NOT NULL,
        PRIMARY KEY(account_fingerprint, deal_id)
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_demo_history_event_time ON demo_history_deals(account_fingerprint,event_time)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_demo_history_learning ON demo_history_deals(account_fingerprint,learning_processed,deal_type)")
    return db


def extract_deal_history_limits(response: dict[str, Any]) -> tuple[int, int]:
    """Return only explicitly published Exness getDealsHistory age/range limits."""
    limits = response.get("limits") if isinstance(response, dict) else None
    rest = limits.get("rest") if isinstance(limits, dict) else None
    methods = rest.get("methods") if isinstance(rest, dict) else None
    if not isinstance(methods, list):
        raise ValueError("exness_deal_history_limits_unavailable")
    method = next((item for item in methods if isinstance(item, dict)
                   and item.get("api_operation_id") == "getDealsHistory"), None)
    shape = method.get("limits") if isinstance(method, dict) else None
    age = shape.get("history_age_days") if isinstance(shape, dict) else None
    span = shape.get("history_range_days") if isinstance(shape, dict) else None
    if (not isinstance(age, int) or isinstance(age, bool) or age < 1
            or not isinstance(span, int) or isinstance(span, bool) or span < 1):
        raise ValueError("exness_deal_history_age_or_range_limit_not_published")
    return age, span


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _read_state(db: sqlite3.Connection, account_key: str) -> dict[str, Any] | None:
    row = db.execute("SELECT state_json FROM demo_history_state WHERE account_fingerprint=?",
                     (account_key,)).fetchone()
    if not row:
        return None
    try:
        value = json.loads(row["state_json"])
    except (TypeError, ValueError):
        raise ValueError("demo_history_checkpoint_corrupt") from None
    if not isinstance(value, dict):
        raise ValueError("demo_history_checkpoint_corrupt")
    return value


def _write_state(db: sqlite3.Connection, account_key: str, state: dict[str, Any]) -> None:
    db.execute("""INSERT INTO demo_history_state(account_fingerprint,state_json,updated_at)
        VALUES(?,?,?) ON CONFLICT(account_fingerprint) DO UPDATE SET
        state_json=excluded.state_json, updated_at=excluded.updated_at""",
        (account_key, json.dumps(state, sort_keys=True, separators=(",", ":")),
         datetime.now(timezone.utc).isoformat()))


def _new_plan(now: datetime, age_days: int, range_days: int, previous: dict[str, Any] | None) -> dict[str, Any]:
    if previous and previous.get("completed"):
        try:
            start = datetime.fromisoformat(str(previous["coverage_end"]).replace("Z", "+00:00")) - timedelta(minutes=5)
        except (KeyError, TypeError, ValueError):
            raise ValueError("demo_history_checkpoint_corrupt") from None
        # Keep incremental sync strictly inside the currently published age window.
        earliest = now - timedelta(days=age_days) + timedelta(minutes=5)
        if start < earliest:
            start = earliest
    else:
        # Leave a small server-clock safety margin; Exness enforces history_age_days.
        start = now - timedelta(days=age_days) + timedelta(minutes=5)
    end = now.replace(microsecond=0)
    if start >= end:
        raise ValueError("demo_history_allowed_window_is_empty")
    window_end = min(start + timedelta(days=range_days), end)
    return {
        "status": "in_progress", "completed": False,
        "coverage_start": _iso(start), "coverage_end": _iso(end),
        "window_start": _iso(start), "window_end": _iso(window_end),
        "cursor": None, "pages_total": 0, "items_total": 0,
        "history_age_days": age_days, "history_range_days": range_days,
        "started_at": _iso(now),
    }


def status(account_id: str) -> dict[str, Any]:
    account_key = account_fingerprint(account_id)
    db = _connect()
    try:
        state = _read_state(db, account_key)
        totals = db.execute("""SELECT COUNT(*) AS total, MIN(event_time) AS oldest,
            MAX(event_time) AS newest FROM demo_history_deals WHERE account_fingerprint=?""",
            (account_key,)).fetchone()
        by_type = {row["deal_type"]: row["n"] for row in db.execute(
            """SELECT deal_type,COUNT(*) AS n FROM demo_history_deals
               WHERE account_fingerprint=? GROUP BY deal_type""", (account_key,)).fetchall()}
        pending = db.execute("""SELECT COUNT(*) FROM demo_history_deals
            WHERE account_fingerprint=? AND deal_type='close' AND learning_processed=0""",
            (account_key,)).fetchone()[0]
        return {"account_mode": "demo", "account_fingerprint": account_key[:12],
                "sync_state": state or {"status": "not_started", "completed": False},
                "deals_stored": int(totals["total"]), "deal_types": by_type,
                "oldest_event_time": totals["oldest"], "newest_event_time": totals["newest"],
                "close_deals_pending_learning": int(pending),
                "api_allowed_window_complete": bool(state and state.get("completed")),
                "account_lifetime_complete": False,
                "coverage_scope": "current_exness_published_history_age_window_only",
                "coverage_note": "Completion covers only the current API-published history_age_days window; it does not prove lifetime history retention or account-lifetime completeness.",
                "account_lifetime_complete": False,
                "coverage_scope": "current_exness_published_history_age_window_only",
                "execution": "read_only_history_no_orders_sent"}
    finally:
        db.close()


def sync(
    account_id: str,
    limits_response: dict[str, Any],
    read_page: Callable[..., dict[str, Any]],
    ingest_closes: Callable[[list[dict[str, Any]]], dict[str, int]],
    max_pages: int = 10,
) -> dict[str, Any]:
    """Read a bounded number of pages and atomically persist each page + its cursor."""
    if not isinstance(max_pages, int) or isinstance(max_pages, bool) or not 1 <= max_pages <= 50:
        raise ValueError("demo_history_max_pages_must_be_1_to_50")
    age_days, range_days = extract_deal_history_limits(limits_response)
    account_key = account_fingerprint(account_id)
    now = datetime.now(timezone.utc)
    db = _connect()
    pages_read = items_scanned = 0
    total_imported = total_skipped = total_observed = 0
    try:
        def process_pending_closes() -> tuple[int, int, int]:
            imported = skipped = observed = 0
            while True:
                pending_rows = db.execute("""SELECT payload_json FROM demo_history_deals
                    WHERE account_fingerprint=? AND deal_type='close' AND learning_processed=0
                    ORDER BY event_time ASC LIMIT 1000""", (account_key,)).fetchall()
                if not pending_rows:
                    break
                pending_items = [json.loads(row["payload_json"]) for row in pending_rows]
                outcome = ingest_closes(pending_items)
                imported += int(outcome.get("outcomes_imported", 0))
                skipped += int(outcome.get("outcomes_skipped", 0))
                observed += int(outcome.get("closed_deals_observed", 0))
                pending_ids = [str(item["deal"]["deal_id"]) for item in pending_items]
                db.executemany("""UPDATE demo_history_deals SET learning_processed=1
                    WHERE account_fingerprint=? AND deal_id=?""",
                    [(account_key, deal_id) for deal_id in pending_ids])
            return imported, skipped, observed

        state = _read_state(db, account_key)
        if not state or state.get("completed"):
            state = _new_plan(now, age_days, range_days, state)
            db.execute("BEGIN IMMEDIATE")
            try:
                _write_state(db, account_key, state)
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise
        while pages_read < max_pages and not state.get("completed"):
            cursor = state.get("cursor")
            if cursor:
                page = read_page(cursor=cursor, limit=200)
            else:
                page = read_page(from_time=state["window_start"],
                                 to_time=state["window_end"], limit=200)
            if not isinstance(page, dict) or not isinstance(page.get("items"), list):
                raise ValueError("exness_deal_history_page_shape_invalid")
            items = page["items"]
            has_more = bool(page.get("has_more", False))
            next_cursor = page.get("next_cursor")
            if has_more and (not isinstance(next_cursor, str) or not next_cursor.strip()):
                raise ValueError("demo_history_pagination_cursor_missing")
            normalized = []
            for item in items:
                if not isinstance(item, dict) or not isinstance(item.get("deal"), dict):
                    raise ValueError("exness_deal_history_item_shape_invalid")
                deal = item["deal"]
                deal_id = str(deal.get("deal_id", "")).strip()
                event_time = item.get("event_time")
                deal_type = str(deal.get("type", "")).strip().lower()
                if not deal_id or len(deal_id) > 20 or not deal_id.isdigit():
                    raise ValueError("exness_deal_history_deal_id_invalid")
                if not isinstance(event_time, str) or not event_time.strip():
                    raise ValueError("exness_deal_history_event_time_missing")
                try:
                    stamp = datetime.fromisoformat(event_time.replace("Z", "+00:00"))
                    if stamp.tzinfo is None:
                        raise ValueError
                except ValueError:
                    raise ValueError("exness_deal_history_event_time_invalid") from None
                if not deal_type:
                    raise ValueError("exness_deal_history_deal_type_missing")
                normalized.append((deal_id, _iso(stamp), deal_type,
                                   json.dumps({"event_time": event_time, "deal": deal},
                                              sort_keys=True, separators=(",", ":"), allow_nan=False)))
            # Raw events and cursor checkpoint commit together: a restart cannot skip a page.
            db.execute("BEGIN IMMEDIATE")
            try:
                for deal_id, event_time, deal_type, payload in normalized:
                    db.execute("""INSERT OR IGNORE INTO demo_history_deals
                        (account_fingerprint,deal_id,event_time,deal_type,payload_json,first_seen_at)
                        VALUES(?,?,?,?,?,?)""",
                        (account_key, deal_id, event_time, deal_type, payload, _iso(datetime.now(timezone.utc))))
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
                        state["window_start"] = _iso(next_start)
                        state["window_end"] = _iso(next_end)
                _write_state(db, account_key, state)
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise
            pages_read += 1
            items_scanned += len(items)
            imported, skipped, observed = process_pending_closes()
            total_imported += imported
            total_skipped += skipped
            total_observed += observed
        # Recover any close-event learning work left pending by a previous process crash.
        imported, skipped, observed = process_pending_closes()
        total_imported += imported
        total_skipped += skipped
        total_observed += observed
        current = _read_state(db, account_key) or state
        return {"status": current.get("status", "in_progress"),
                "completed": bool(current.get("completed")), "pages_read": pages_read,
                "items_scanned": items_scanned, "pages_total": int(current.get("pages_total", 0)),
                "items_total": int(current.get("items_total", 0)),
                "coverage_start": current.get("coverage_start"),
                "coverage_end": current.get("coverage_end"),
                "history_age_days": age_days, "history_range_days": range_days,
                "outcomes_imported": total_imported, "outcomes_skipped": total_skipped,
                "closed_deals_observed": total_observed,
                "pagination_resumable": True, "cursor_storage": "durable_sqlite",
                "execution": "read_only_history_no_orders_sent"}
    finally:
        db.close()
