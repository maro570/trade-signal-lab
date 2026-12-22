"""Push the journal off the host, on the app's own clock, without carrying the keys.

The shape was chosen after two agents refused the alternatives: a browser download never
reaches a task workspace, and a persistent token in a shell command is a credential in the
wrong place. So the app builds its own payload and pushes it out with a credential that
lives in its own Variables panel, next to the other secrets it already holds.

What goes out, by name and nothing else:

    cycles, decisions, engine_runs, costs, engine_forecasts, meta_decisions, engine_skill

Those seven tables are the journal. The payload is built by reading them, not by copying a
directory and hoping, so a file that is not on this list cannot reach it.

What never goes out, also by name: the broker profile, the Exness credentials, the API
tokens and anything that could place an order. `EXCLUDED_BY_NAME` is the list, and
`build_payload` asserts against it rather than trusting that nobody adds a column later.

A backup that carries the keys is a second copy of the keys.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import assembly.journal as journal

SCHEMA_VERSION = 1

# The journal, by table name. Read these, and only these.
JOURNAL_TABLES: tuple[str, ...] = (
    "cycles",
    "decisions",
    "engine_runs",
    "costs",
    "engine_forecasts",
    "meta_decisions",
    "engine_skill",
)

# Names that must never appear in a payload, as a table, a column or a top-level key. This is
# not a filter over content - it is a refusal: if one of these names reaches the builder, the
# builder raises instead of quietly dropping it, because a silent drop is how the next one
# gets added without anyone noticing.
EXCLUDED_BY_NAME: tuple[str, ...] = (
    "exness_profile",
    "exness_profiles",
    "broker_profile",
    "profile_json",
    "credentials",
    "credential",
    "password",
    "passwd",
    "secret",
    "api_key",
    "apikey",
    "api_token",
    "token",
    "private_key",
    "server",
    "login",
    "account_number",
    "tsl_api_token",
    "tsl_control_token",
    "exness_login",
    "exness_password",
    "exness_server",
)

DEFAULT_INTERVAL_SECONDS = 6 * 60 * 60
MIN_INTERVAL_SECONDS = 15 * 60


def interval_seconds() -> int:
    try:
        value = int(os.getenv("TSL_BACKUP_INTERVAL_SECONDS", "") or DEFAULT_INTERVAL_SECONDS)
    except ValueError:
        value = DEFAULT_INTERVAL_SECONDS
    return max(MIN_INTERVAL_SECONDS, value)


def _push_url() -> str:
    return os.getenv("TSL_BACKUP_PUSH_URL", "").strip()


def _push_token() -> str:
    return os.getenv("TSL_BACKUP_PUSH_TOKEN", "").strip()


def enabled() -> bool:
    """Push only when both halves are configured. Half a configuration is not a backup."""
    return bool(_push_url() and len(_push_token()) >= 32)


def _assert_clean(name: str) -> None:
    lowered = name.strip().lower()
    for forbidden in EXCLUDED_BY_NAME:
        if forbidden == lowered:
            raise ValueError(f"refusing to include an excluded name in the backup: {name}")


def _rows(db: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    _assert_clean(table)
    cursor = db.execute(f"SELECT * FROM {table}")
    columns = [description[0] for description in cursor.description or []]
    for column in columns:
        _assert_clean(column)
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def build_payload(*, now: int | None = None, db_path: Path | None = None) -> dict[str, Any]:
    """The journal as one JSON object: rows, counts, and what produced them."""
    stamp = int(now if now is not None else time.time())
    target = db_path or journal.path()
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "kind": "journal",
        "created_at": stamp,
        "source": {
            "host": os.getenv("TSL_BACKUP_SOURCE_LABEL", "trade-signal-lab"),
            "app_version": os.getenv("TSL_SYSTEM_VERSION", ""),
            "database": target.name,
        },
        "tables": {},
        "counts": {},
    }
    _assert_clean("tables")
    _assert_clean("counts")
    db = journal.connect(target)
    try:
        for table in JOURNAL_TABLES:
            rows = _rows(db, table)
            payload["tables"][table] = rows
            payload["counts"][table] = len(rows)
    finally:
        db.close()
    payload["total_rows"] = sum(payload["counts"].values())
    return payload


def push(payload: dict[str, Any], *, url: str | None = None, token: str | None = None,
         timeout: float = 30.0) -> dict[str, Any]:
    """POST the payload to the edge. Returns the edge's answer, never a guess."""
    target = (url or _push_url()).strip()
    bearer = (token or _push_token()).strip()
    if not target or len(bearer) < 32:
        raise ValueError("backup_push_not_configured")
    body = json.dumps(payload, separators=(",", ":"), default=str).encode("utf-8")
    request = urllib.request.Request(
        target, data=body, method="POST",
        headers={"content-type": "application/json",
                 "x-tsl-backup-token": bearer,
                 "user-agent": "trade-signal-lab-backup/1"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8", "replace")
    try:
        return json.loads(raw) if raw else {"status": response.status}
    except json.JSONDecodeError:
        return {"status": response.status, "body": raw[:200]}


def run_once(*, db_path: Path | None = None, url: str | None = None,
             token: str | None = None) -> dict[str, Any]:
    """One backup: build, push, and record what happened on the state row.

    The record is the point. A runner whose last run cannot be read is indistinguishable
    from a runner that stopped a week ago.
    """
    import auto_live

    started = int(time.time())
    try:
        payload = build_payload(db_path=db_path)
        answer = push(payload, url=url, token=token)
        result = {"at": started, "ok": True, "counts": payload["counts"],
                  "total_rows": payload["total_rows"], "edge": answer}
        auto_live.set_state(backup_last_at=str(started),
                            backup_last_ok="1",
                            backup_last_rows=str(payload["total_rows"]),
                            backup_last_error="")
        return result
    except Exception as exc:  # noqa: BLE001 - a failed backup must not stop the cycle
        detail = f"{type(exc).__name__}: {str(exc)[:180]}"
        try:
            auto_live.set_state(backup_last_at=str(started), backup_last_ok="0",
                                backup_last_error=detail)
        except Exception:  # noqa: BLE001 - the state write is best effort
            pass
        return {"at": started, "ok": False, "error": detail}


def restore_payload(payload: dict[str, Any], target_dir: Path) -> dict[str, int]:
    """Rebuild the journal from a payload into an isolated directory.

    This is the half that makes a backup a backup. It writes into `target_dir` and nowhere
    else, and it refuses a payload whose tables are not the journal's own.
    """
    if payload.get("kind") != "journal":
        raise ValueError("not_a_journal_payload")
    unknown = set((payload.get("tables") or {}).keys()) - set(JOURNAL_TABLES)
    if unknown:
        raise ValueError("payload_carries_unknown_tables:" + ",".join(sorted(unknown)))
    target_dir = Path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    db_path = target_dir / "system_journal.sqlite3"
    db = journal.connect(db_path)
    restored: dict[str, int] = {}
    try:
        for table, rows in (payload.get("tables") or {}).items():
            _assert_clean(table)
            if not rows:
                restored[table] = 0
                continue
            columns = list(rows[0].keys())
            for column in columns:
                _assert_clean(column)
            placeholders = ",".join("?" for _ in columns)
            column_sql = ",".join(columns)
            db.executemany(
                f"INSERT OR REPLACE INTO {table} ({column_sql}) VALUES ({placeholders})",
                [tuple(row.get(column) for column in columns) for row in rows])
            restored[table] = len(rows)
    finally:
        db.close()
    return restored


def status() -> dict[str, Any]:
    """What the runner is configured to do, and when it last did it."""
    import auto_live
    try:
        state = auto_live.get_state()
    except Exception:  # noqa: BLE001 - status must not fail because the state is unreadable
        state = {}
    return {
        "enabled": enabled(),
        "url_configured": bool(_push_url()),
        "token_configured": len(_push_token()) >= 32,
        "interval_seconds": interval_seconds(),
        "tables": list(JOURNAL_TABLES),
        "excluded_by_name": list(EXCLUDED_BY_NAME),
        "last_at": state.get("backup_last_at", ""),
        "last_ok": state.get("backup_last_ok", ""),
        "last_rows": state.get("backup_last_rows", ""),
        "last_error": state.get("backup_last_error", ""),
    }


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Journal backup: push, or restore into a directory.")
    parser.add_argument("--once", action="store_true", help="build and push one backup now")
    parser.add_argument("--restore", metavar="PAYLOAD", help="restore a payload JSON file")
    parser.add_argument("--into", metavar="DIR", default="", help="destination for --restore")
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args(argv)

    if args.status:
        print(json.dumps(status(), indent=2))
        return 0
    if args.restore:
        if not args.into:
            print("--restore needs --into DIR", file=sys.stderr)
            return 2
        payload = json.loads(Path(args.restore).read_text())
        restored = restore_payload(payload, Path(args.into))
        print(json.dumps({"restored": restored,
                          "payload_counts": payload.get("counts", {})}, indent=2))
        return 0
    if args.once:
        result = run_once()
        print(json.dumps(result, indent=2, default=str))
        return 0 if result.get("ok") else 1
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
