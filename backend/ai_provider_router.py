"""Persistent, conservative routing for optional AI advisory providers.

Only one provider is selected for a normal review. Providers are rotated by
persisted request counts; 429 and transient 5xx responses open a circuit breaker.
OpenAI API calls require an explicit operator opt-in because ChatGPT Free does
not imply free API usage.
"""
from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from typing import Iterable

PROVIDER_ORDER = ("cloudflare", "groq", "gemini", "openai")


def _db_path() -> Path:
    configured = os.getenv("TSL_AI_ROUTER_DB_PATH", "").strip()
    if configured:
        return Path(configured)
    data_dir = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    return data_dir / "ai_provider_router.sqlite3"


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout=10000")
    db.execute(
        """CREATE TABLE IF NOT EXISTS provider_state (
            provider TEXT PRIMARY KEY,
            request_day TEXT NOT NULL,
            requests_today INTEGER NOT NULL DEFAULT 0,
            successes INTEGER NOT NULL DEFAULT 0,
            failures INTEGER NOT NULL DEFAULT 0,
            last_status TEXT NOT NULL DEFAULT 'not_called',
            last_http_status INTEGER,
            last_latency_ms INTEGER,
            cooldown_until REAL NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL
        )"""
    )
    return db


def _openai_allowed() -> bool:
    return os.getenv("TSL_AI_OPENAI_FREE_TIER_CONFIRMED", "false").strip().lower() in {
        "1", "true", "yes", "on"
    }


def openai_api_allowed() -> bool:
    """Whether the owner explicitly confirmed this API account has free quota/credit."""
    return _openai_allowed()

def provider_api_allowed(name: str) -> bool:
    """Require an explicit free-tier allowlist entry for every external API."""
    if name == "openai":
        return _openai_allowed()
    if name not in PROVIDER_ORDER:
        return False
    confirmed = {
        item.strip().lower()
        for item in os.getenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "").split(",")
        if item.strip()
    }
    return name in confirmed




def available_providers(configured: dict[str, dict]) -> list[str]:
    """Return configured providers in safe priority order; OpenAI is opt-in."""
    result = []
    for name in PROVIDER_ORDER:
        if not provider_api_allowed(name):
            continue
        if configured.get(name, {}).get("configured", False):
            result.append(name)
    return result


def select_provider(providers: Iterable[str], now: float | None = None) -> str | None:
    """Choose one least-used eligible provider, excluding open circuit breakers."""
    candidates = [p for p in providers if p in PROVIDER_ORDER]
    candidates = [p for p in candidates if provider_api_allowed(p)]
    if not candidates:
        return None
    moment = time.time() if now is None else float(now)
    day = time.strftime("%Y-%m-%d", time.gmtime(moment))
    db = _connect()
    try:
        rows = {
            row["provider"]: dict(row)
            for row in db.execute(
                "SELECT * FROM provider_state WHERE provider IN (%s)" %
                ",".join("?" for _ in candidates), candidates
            ).fetchall()
        }
        eligible = []
        for priority, name in enumerate(candidates):
            row = rows.get(name, {})
            cooldown = float(row.get("cooldown_until", 0) or 0)
            if cooldown > moment:
                continue
            count = int(row.get("requests_today", 0)) if row.get("request_day") == day else 0
            eligible.append((count, float(row.get("updated_at", 0) or 0), priority, name))
        return min(eligible)[-1] if eligible else None
    finally:
        db.close()


def record_result(provider: str, status: str, http_status: int | None = None,
                  latency_ms: int | None = None, now: float | None = None) -> None:
    if provider not in PROVIDER_ORDER:
        raise ValueError("unsupported_provider")
    moment = time.time() if now is None else float(now)
    day = time.strftime("%Y-%m-%d", time.gmtime(moment))
    transient = http_status is not None and (http_status == 429 or 500 <= http_status <= 599)
    cooldown = moment + (900 if http_status == 429 else 120 if transient else 0)
    ok = status in {"ok", "reviewed"}
    db = _connect()
    try:
        db.execute(
            """INSERT INTO provider_state
            (provider,request_day,requests_today,successes,failures,last_status,
             last_http_status,last_latency_ms,cooldown_until,updated_at)
            VALUES(?,?,1,?,?,?,?,?,?,?)
            ON CONFLICT(provider) DO UPDATE SET
              requests_today=CASE WHEN provider_state.request_day=excluded.request_day
                                  THEN provider_state.requests_today+1 ELSE 1 END,
              request_day=excluded.request_day,
              successes=provider_state.successes+excluded.successes,
              failures=provider_state.failures+excluded.failures,
              last_status=excluded.last_status,
              last_http_status=excluded.last_http_status,
              last_latency_ms=excluded.last_latency_ms,
              cooldown_until=CASE WHEN excluded.cooldown_until>excluded.updated_at
                                  THEN excluded.cooldown_until ELSE 0 END,
              updated_at=excluded.updated_at""",
            (provider, day, int(ok), int(not ok), status, http_status,
             max(0, int(latency_ms)) if latency_ms is not None else None,
             cooldown, moment),
        )
        db.commit()
    finally:
        db.close()


def status(now: float | None = None) -> dict[str, dict]:
    moment = time.time() if now is None else float(now)
    db = _connect()
    try:
        rows = db.execute(
            "SELECT provider,request_day,requests_today,successes,failures,last_status,"
            "last_http_status,last_latency_ms,cooldown_until FROM provider_state"
        ).fetchall()
        durable = os.getenv("TSL_AI_ROUTER_PERSISTENT", "false").strip().lower() in {"1", "true", "yes", "on"}
        return {
            row["provider"]: {
                "requests_today": row["requests_today"] if row["request_day"] == time.strftime("%Y-%m-%d", time.gmtime(moment)) else 0,
                "successes": row["successes"],
                "failures": row["failures"],
                "last_status": row["last_status"],
                "last_http_status": row["last_http_status"],
                "last_latency_ms": row["last_latency_ms"],
                "circuit_open": row["cooldown_until"] > moment,
                "cooldown_until": row["cooldown_until"] or None,
                "storage": "sqlite_configured_path",
                "durability_confirmed": durable,
                "durability_warning": None if durable else "Verify the SQLite path is on a durable mounted volume before setting TSL_AI_ROUTER_PERSISTENT=true.",
            }
            for row in rows
        }
    finally:
        db.close()
