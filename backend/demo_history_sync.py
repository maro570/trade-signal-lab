"""Durable, account-scoped Exness Demo deal-history ingestion.

Stores every broker deal event before advancing the opaque pagination cursor.
The ledger is evidence storage only; it never submits or modifies broker orders.
"""
from __future__ import annotations

import hashlib
import math
import json
import os
import sqlite3
import time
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


def extract_deal_history_limits(response: dict[str, Any], operation_id: str = "getDealsHistory", operation_path: str | None = None) -> tuple[int, int]:
    """Return only explicitly published Exness getDealsHistory age/range limits."""
    limits = response.get("limits") if isinstance(response, dict) else None
    rest = limits.get("rest") if isinstance(limits, dict) else None
    methods = rest.get("methods") if isinstance(rest, dict) else None
    if not isinstance(methods, list):
        raise ValueError("exness_deal_history_limits_unavailable")
    method = next((item for item in methods if isinstance(item, dict)
                   and (item.get("api_operation_id") == operation_id
                        or (operation_path and item.get("path") == operation_path))), None)
    shape = method.get("limits") if isinstance(method, dict) else None
    age = shape.get("history_age_days") if isinstance(shape, dict) else None
    span = shape.get("history_range_days") if isinstance(shape, dict) else None
    if (not isinstance(age, int) or isinstance(age, bool) or age < 1
            or not isinstance(span, int) or isinstance(span, bool) or span < 1):
        raise ValueError("exness_deal_history_age_or_range_limit_not_published")
    return age, span


def extract_deal_history_min_interval(response: dict[str, Any], operation_id: str = "getDealsHistory", operation_path: str | None = None) -> float:
    """Use published account-wide and operation-specific rates with spare capacity."""
    limits = response.get("limits") if isinstance(response, dict) else None
    rest = limits.get("rest") if isinstance(limits, dict) else None
    methods = rest.get("methods") if isinstance(rest, dict) else None
    global_rate = rest.get("global_account_rate") if isinstance(rest, dict) else None
    method = next((item for item in methods if isinstance(item, dict)
                   and (item.get("api_operation_id") == operation_id
                        or (operation_path and item.get("path") == operation_path))), None) if isinstance(methods, list) else None
    operation_rate = method.get("rate_limit") if isinstance(method, dict) else None
    intervals = []
    for rate in (global_rate, operation_rate):
        if not isinstance(rate, dict):
            raise ValueError("exness_deal_history_rate_limit_unavailable")
        try:
            count = float(rate["limit"])
            window = float(rate["window_seconds"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("exness_deal_history_rate_limit_unavailable") from None
        if not math.isfinite(count) or not math.isfinite(window) or count < 1 or window <= 0:
            raise ValueError("exness_deal_history_rate_limit_invalid")
        intervals.append(window / count)
    # Keep a 50% reserve for other app requests sharing the same account/API cluster.
    return max(0.25, max(intervals) * 1.5)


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


def _history_state(state: dict[str, Any] | None, deals_total: int, close_deals: int) -> str:
    if not state or state.get("status") == "not_started":
        return "sync_not_started"
    if not state.get("completed"):
        return "sync_in_progress"
    if deals_total == 0:
        return "no_history_yet"
    if close_deals == 0:
        return "history_without_closed_trades"
    return "history_available"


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
        deals_total = int(totals["total"])
        close_deals = int(by_type.get("close", 0))
        history_state = _history_state(state, deals_total, close_deals)
        return {"account_mode": "demo", "account_fingerprint": account_key[:12],
                "sync_state": state or {"status": "not_started", "completed": False},
                "history_state": history_state,
                "no_deals_found": history_state == "no_history_yet",
                "no_closed_trades": close_deals == 0,
                "deals_stored": deals_total, "deal_types": by_type,
                "oldest_event_time": totals["oldest"], "newest_event_time": totals["newest"],
                "close_deals_pending_learning": int(pending),
                "api_allowed_window_complete": bool(state and state.get("completed")),
                "account_lifetime_complete": False,
                "coverage_scope": "current_exness_published_history_age_window_only",
                "coverage_note": "Completion covers only the current API-published history_age_days window; it does not prove lifetime history retention or account-lifetime completeness.",
                "execution": "read_only_history_no_orders_sent"}
    finally:
        db.close()



def evidence_report(account_id: str) -> dict[str, Any]:
    """Return compact, privacy-minimized Demo deal evidence without inventing net PnL."""
    from collections import Counter
    from decimal import Decimal, InvalidOperation

    account_key = account_fingerprint(account_id)
    db = _connect()
    try:
        rows = db.execute("""SELECT event_time,deal_type,payload_json FROM demo_history_deals
            WHERE account_fingerprint=? ORDER BY event_time ASC""", (account_key,)).fetchall()
        state = _read_state(db, account_key)
    finally:
        db.close()

    type_counts: Counter[str] = Counter()
    instrument_counts: Counter[str] = Counter()
    month_counts: Counter[str] = Counter()
    deal_order_ids: set[str] = set()
    deal_order_positions: dict[str, str] = {}
    deal_position_ids: set[str] = set()
    missing_deal_order_id_count = 0
    missing_deal_position_id_count = 0
    gross_profit: dict[str, Decimal] = {}
    close_cost_gaps = Counter()
    position_events: list[dict[str, Any]] = []
    for row in rows:
        deal_type = str(row["deal_type"])
        type_counts[deal_type] += 1
        try:
            item = json.loads(row["payload_json"])
            deal = item.get("deal", {}) if isinstance(item, dict) else {}
            if isinstance(item, dict) and isinstance(deal, dict):
                position_events.append(item)
        except (TypeError, ValueError):
            close_cost_gaps["malformed_stored_event"] += 1
            continue
        instrument = str(deal.get("instrument", "")).upper()
        if instrument:
            instrument_counts[instrument] += 1
        order_id = str(deal.get("order_id", "")).strip()
        position_id = str(deal.get("position_id", "")).strip()
        if order_id:
            deal_order_ids.add(order_id)
            if position_id:
                deal_order_positions[order_id] = position_id
        else:
            missing_deal_order_id_count += 1
        if position_id:
            deal_position_ids.add(position_id)
        else:
            missing_deal_position_id_count += 1
        month_counts[str(row["event_time"])[:7]] += 1
        if deal_type == "close":
            if not deal.get("position_id"):
                close_cost_gaps["missing_position_id"] += 1
            if deal.get("volume") in (None, ""):
                close_cost_gaps["missing_close_volume"] += 1
            if deal.get("commission") in (None, ""):
                close_cost_gaps["missing_close_commission"] += 1
            profit = deal.get("profit")
            if not isinstance(profit, dict) or profit.get("amount") in (None, ""):
                close_cost_gaps["missing_close_profit"] += 1
            elif not str(profit.get("currency", "")).strip():
                close_cost_gaps["missing_profit_currency"] += 1
            else:
                try:
                    amount = Decimal(str(profit["amount"]))
                    if amount.is_finite():
                        currency = str(profit["currency"]).upper()
                        gross_profit[currency] = gross_profit.get(currency, Decimal("0")) + amount
                    else:
                        close_cost_gaps["non_finite_profit"] += 1
                except (InvalidOperation, TypeError, ValueError):
                    close_cost_gaps["invalid_profit_amount"] += 1

    try:
        import demo_order_history_sync
        order_ledger = demo_order_history_sync.status(account_id)
    except Exception:
        order_ledger = {"orders_total": 0, "api_allowed_window_complete": False,
                        "account_lifetime_complete": False, "order_state_counts": {}}
    try:
        import demo_position_ledger
        position_ledger = demo_position_ledger.build_position_ledger(position_events)
        position_summary = {key: value for key, value in position_ledger.items() if key != "positions"}
    except Exception:
        position_summary = {"positions_seen": 0, "net_pnl_calculated": False,
                            "status": "position_ledger_unavailable"}
    order_ids: set[str] = set()
    order_positions: dict[str, str] = {}
    missing_order_position_id_count = 0
    order_linkage_available = False
    try:
        order_db = demo_order_history_sync._connect()
        try:
            order_rows = order_db.execute(
                "SELECT payload_json FROM demo_history_orders WHERE account_fingerprint=?",
                (account_key,),
            ).fetchall()
        finally:
            order_db.close()
        order_linkage_available = True
        for order_row in order_rows:
            try:
                order_item = json.loads(order_row["payload_json"])
                order = order_item.get("order", {}) if isinstance(order_item, dict) else {}
                order_id = str(order.get("order_id", "")).strip()
                position_id = str(order.get("position_id", "")).strip()
                if order_id:
                    order_ids.add(order_id)
                    if position_id:
                        order_positions[order_id] = position_id
                    else:
                        missing_order_position_id_count += 1
            except (TypeError, ValueError):
                continue
    except Exception:
        order_ids = set()
        order_positions = {}
        missing_order_position_id_count = 0
        order_linkage_available = False

    matched_order_ids = deal_order_ids & order_ids
    matched_position_ids = deal_position_ids & set(order_positions.values())
    mismatched_order_position_links = sum(
        1 for order_id in matched_order_ids
        if deal_order_positions.get(order_id) and order_positions.get(order_id)
        and deal_order_positions[order_id] != order_positions[order_id]
    )
    order_deal_linkage = {
        "status": "available" if order_linkage_available else "unavailable",
        "deal_order_id_count": len(deal_order_ids) if order_linkage_available else None,
        "closed_order_id_count": len(order_ids) if order_linkage_available else None,
        "matched_order_id_count": len(matched_order_ids) if order_linkage_available else None,
        "unmatched_deal_order_id_count": len(deal_order_ids - order_ids) if order_linkage_available else None,
        "closed_orders_without_deal_match_count": len(order_ids - deal_order_ids) if order_linkage_available else None,
        "deal_position_id_count": len(deal_position_ids) if order_linkage_available else None,
        "closed_order_position_id_count": len(set(order_positions.values())) if order_linkage_available else None,
        "matched_position_id_count": len(matched_position_ids) if order_linkage_available else None,
        "missing_deal_order_id_count": missing_deal_order_id_count if order_linkage_available else None,
        "missing_deal_position_id_count": missing_deal_position_id_count if order_linkage_available else None,
        "missing_order_position_id_count": missing_order_position_id_count if order_linkage_available else None,
        "mismatched_order_position_link_count": mismatched_order_position_links if order_linkage_available else None,
        "raw_identifiers_exposed": False,
    }
    coverage = {
        "api_allowed_window_complete": bool(state and state.get("completed")),
        "account_lifetime_complete": False,
        "scope": "current_exness_published_history_age_window_only",
        "from": state.get("coverage_start") if state else None,
        "to": state.get("coverage_end") if state else None,
        "history_age_days": state.get("history_age_days") if state else None,
        "history_range_days": state.get("history_range_days") if state else None,
    }
    return {
        "account_mode": "demo",
        "account_fingerprint": account_key[:12],
        "coverage": coverage,
        "order_history_api_window_complete": bool(order_ledger.get("api_allowed_window_complete")),
        "order_history_account_lifetime_complete": False,
        "deals_total": len(rows),
        "deal_type_counts": dict(sorted(type_counts.items())),
        "instrument_activity_counts": dict(instrument_counts.most_common(25)),
        "monthly_event_counts": dict(sorted(month_counts.items())[-24:]),
        "gross_close_profit_by_currency": {
            currency: format(amount, "f") for currency, amount in sorted(gross_profit.items())
        },
        "gross_profit_is_not_net_pnl": True,
        "close_cost_completeness_gaps": dict(sorted(close_cost_gaps.items())),
        "position_lifecycle_summary": position_summary,
        "historical_closed_orders_total": order_ledger.get("orders_total", 0),
        "historical_order_state_counts": order_ledger.get("order_state_counts", {}),
        "order_deal_linkage": order_deal_linkage,
        "order_history_api_window_complete": order_ledger.get("api_allowed_window_complete", False),
        "order_history_account_lifetime_complete": False,
        "unattributed_or_manual_activity_included_in_raw_ledger": True,
        "raw_deals_and_identifiers_sent_to_ai": False,
        "execution": "read_only_evidence_report_no_orders_sent",
        "limitations": [
            "Gross close profit is not net PnL and excludes any unverified costs.",
            "Swap-fee and admin-fee events are allocated by position_id when Exness supplies it; missing position IDs remain explicitly unallocated.",
            "Historical order history covers only closed orders; active/pending orders remain available only through the current trading snapshot.",
            "Exness API age limits do not prove account-lifetime history retention.",
        ],
    }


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
    min_request_interval = extract_deal_history_min_interval(limits_response)
    account_key = account_fingerprint(account_id)
    now = datetime.now(timezone.utc)
    db = _connect()
    pages_read = items_scanned = 0
    total_imported = total_skipped = total_observed = 0
    try:
        learning_deferred = False

        def process_pending_closes() -> tuple[int, int, int]:
            nonlocal learning_deferred
            imported = skipped = observed = 0
            if learning_deferred:
                return imported, skipped, observed
            while True:
                pending_rows = db.execute("""SELECT deal_id,payload_json FROM demo_history_deals
                    WHERE account_fingerprint=? AND deal_type='close' AND learning_processed=0
                    ORDER BY event_time ASC LIMIT 1000""", (account_key,)).fetchall()
                if not pending_rows:
                    break
                pending_items = [json.loads(row["payload_json"]) for row in pending_rows]
                outcome = ingest_closes(pending_items)
                imported += int(outcome.get("outcomes_imported", 0))
                skipped += int(outcome.get("outcomes_skipped", 0))
                observed += int(outcome.get("closed_deals_observed", 0))
                if outcome.get("deferred") is True:
                    # Keep these rows pending so a later code/config fix can reprocess them.
                    # Stop this batch to avoid repeatedly invoking a known-blocked learner.
                    learning_deferred = True
                    break
                pending_ids = [str(row["deal_id"]) for row in pending_rows]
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
            last_request = state.get("last_page_requested_at")
            if last_request:
                try:
                    previous_request = datetime.fromisoformat(str(last_request).replace("Z", "+00:00"))
                    wait_seconds = min_request_interval - (datetime.now(timezone.utc) - previous_request).total_seconds()
                except (TypeError, ValueError):
                    raise ValueError("demo_history_rate_limit_checkpoint_corrupt") from None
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
            if not isinstance(page, dict) or not isinstance(page.get("items"), list):
                raise ValueError("exness_deal_history_page_shape_invalid")
            items = page["items"]
            has_more = page.get("has_more")
            if not isinstance(has_more, bool):
                raise ValueError("exness_deal_history_completion_unknown")
            next_cursor = page.get("next_cursor")
            if has_more and (not isinstance(next_cursor, str) or not next_cursor.strip()):
                raise ValueError("demo_history_pagination_cursor_missing")
            if has_more and cursor and next_cursor == cursor:
                raise ValueError("demo_history_pagination_cursor_not_advancing")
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
        current_total = int(current.get("items_total", 0))
        close_total = int(db.execute(
            "SELECT COUNT(*) FROM demo_history_deals WHERE account_fingerprint=? AND deal_type=?",
            (account_key, "close"),
        ).fetchone()[0])
        history_state = _history_state(current, current_total, close_total)
        return {"status": current.get("status", "in_progress"),
                "history_state": history_state,
                "no_deals_found": history_state == "no_history_yet",
                "no_closed_trades": close_total == 0,
                "completed": bool(current.get("completed")), "pages_read": pages_read,
                "items_scanned": items_scanned, "pages_total": int(current.get("pages_total", 0)),
                "items_total": int(current.get("items_total", 0)),
                "coverage_start": current.get("coverage_start"),
                "coverage_end": current.get("coverage_end"),
                "history_age_days": age_days, "history_range_days": range_days,
                "minimum_request_interval_seconds": round(min_request_interval, 3),
                "outcomes_imported": total_imported, "outcomes_skipped": total_skipped,
                "closed_deals_observed": total_observed,
                "learning_deferred": learning_deferred,
                "pagination_resumable": True, "cursor_storage": "durable_sqlite",
                "account_lifetime_complete": False,
                "coverage_scope": "current_exness_published_history_age_window_only",
                "execution": "read_only_history_no_orders_sent"}
    finally:
        db.close()
