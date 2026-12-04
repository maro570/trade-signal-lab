"""Persistent, conservative routing for optional AI advisory providers.

Only one provider is selected for a normal review. Providers are rotated by
persisted request counts; 429 and transient 5xx responses open a circuit breaker.
"""
from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from typing import Iterable

# Keep the original four providers first. New providers are opt-in fallbacks only.
PROVIDER_ORDER = ("gemini", "groq", "cloudflare", "zai", "fortytwo", "deepseek")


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
            tokens_today INTEGER NOT NULL DEFAULT 0,
            input_tokens_today INTEGER NOT NULL DEFAULT 0,
            output_tokens_today INTEGER NOT NULL DEFAULT 0,
            reserved_requests_today INTEGER NOT NULL DEFAULT 0,
            reserved_tokens_today INTEGER NOT NULL DEFAULT 0,
            last_input_tokens INTEGER NOT NULL DEFAULT 0,
            last_output_tokens INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL
        )"""
    )
    existing = {row["name"] for row in db.execute("PRAGMA table_info(provider_state)").fetchall()}
    migrations = {
        "tokens_today": "INTEGER NOT NULL DEFAULT 0",
        "input_tokens_today": "INTEGER NOT NULL DEFAULT 0",
        "output_tokens_today": "INTEGER NOT NULL DEFAULT 0",
        "reserved_requests_today": "INTEGER NOT NULL DEFAULT 0",
        "reserved_tokens_today": "INTEGER NOT NULL DEFAULT 0",
        "last_input_tokens": "INTEGER NOT NULL DEFAULT 0",
        "last_output_tokens": "INTEGER NOT NULL DEFAULT 0",
    }
    for column, declaration in migrations.items():
        if column not in existing:
            db.execute(f"ALTER TABLE provider_state ADD COLUMN {column} {declaration}")
    db.execute("""CREATE TABLE IF NOT EXISTS provider_request_events (
        provider TEXT NOT NULL, requested_at REAL NOT NULL,
        estimated_tokens INTEGER NOT NULL DEFAULT 0
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_provider_request_events_time ON provider_request_events(provider, requested_at)")
    return db


def _cap(provider: str, kind: str) -> int:
    key = f"TSL_AI_{provider.upper()}_DAILY_{kind.upper()}_CAP"
    # Conservative app-local ceilings for the four approved free-tier chat providers.
    # Explicit environment values (including 0) always override these defaults.
    defaults = {
        ("gemini", "request"): "25", ("gemini", "token"): "40000",
        ("groq", "request"): "25", ("groq", "token"): "40000",
        ("cloudflare", "request"): "25", ("cloudflare", "token"): "40000",
        ("zai", "request"): "25", ("zai", "token"): "40000",
        ("fortytwo", "token"): "3500000",
    }
    raw = os.getenv(key)
    if raw is None:
        raw = defaults.get((provider, kind), "0")
    try:
        return max(0, int(raw.strip()))
    except (TypeError, ValueError):
        return 0


def _usage_counts(usage: dict | None) -> tuple[int, int]:
    if not isinstance(usage, dict):
        return 0, 0
    prompt = usage.get("prompt_tokens", usage.get("input_tokens", 0))
    completion = usage.get("completion_tokens", usage.get("output_tokens", 0))
    if not prompt and isinstance(usage.get("prompt_tokens_details"), dict):
        prompt = usage["prompt_tokens_details"].get("total", 0)
    if not completion and isinstance(usage.get("output_tokens_details"), dict):
        completion = usage["output_tokens_details"].get("total", 0)
    if not prompt and isinstance(usage.get("usageMetadata"), dict):
        prompt = usage["usageMetadata"].get("promptTokenCount", 0)
        completion = usage["usageMetadata"].get("candidatesTokenCount", 0)
    try:
        return max(0, int(prompt or 0)), max(0, int(completion or 0))
    except (TypeError, ValueError):
        return 0, 0


def _confirmed_set(env_name: str) -> set[str]:
    return {item.strip().lower() for item in os.getenv(env_name, "").split(",") if item.strip()}


def provider_api_allowed(name: str) -> bool:
    """Require explicit billing/privacy opt-in; paid DeepSeek is never treated as free."""
    if name not in PROVIDER_ORDER:
        return False
    if name == "deepseek":
        # Paid use requires both explicit consent and finite local daily guardrails.
        return (name in _confirmed_set("TSL_AI_PAID_USAGE_CONFIRMED_PROVIDERS")
                and _cap(name, "request") > 0 and _cap(name, "token") > 0)
    if name == "fortytwo":
        privacy_accepted = os.getenv("TSL_AI_FORTYTWO_FREE_DATA_SHARING_ACCEPTED", "").strip().lower() in {"1", "true", "yes", "on"}
        return privacy_accepted and name in _confirmed_set("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS")
    return name in _confirmed_set("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS")




def available_providers(configured: dict[str, dict]) -> list[str]:
    """Return configured providers in safe priority order after explicit free-tier allowlisting."""
    result = []
    for name in PROVIDER_ORDER:
        if not provider_api_allowed(name):
            continue
        if configured.get(name, {}).get("configured", False):
            result.append(name)
    return result


def select_provider(providers: Iterable[str], now: float | None = None) -> str | None:
    """Prefer providers with more quota headroom and healthier recent outcomes."""
    candidates = [p for p in providers if p in PROVIDER_ORDER and provider_api_allowed(p)]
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
            if float(row.get("cooldown_until", 0) or 0) > moment:
                continue
            same_day = row.get("request_day") == day
            requests = int(row.get("requests_today", 0)) if same_day else 0
            tokens = int(row.get("tokens_today", 0)) if same_day else 0
            reserved_requests = int(row.get("reserved_requests_today", 0)) if same_day else 0
            reserved_tokens = int(row.get("reserved_tokens_today", 0)) if same_day else 0
            request_cap, token_cap = _cap(name, "request"), _cap(name, "token")
            if request_cap and requests + reserved_requests >= request_cap:
                continue
            if token_cap and tokens + reserved_tokens >= token_cap:
                continue
            ratios = []
            if request_cap:
                ratios.append((requests + reserved_requests) / request_cap)
            if token_cap:
                ratios.append((tokens + reserved_tokens) / token_cap)
            quota_use = max(ratios) if ratios else 0.0
            successes, failures = int(row.get("successes", 0)), int(row.get("failures", 0))
            failure_rate = failures / max(1, successes + failures)
            latency = int(row.get("last_latency_ms") or 0)
            eligible.append((quota_use, requests, failure_rate, latency, priority, name))
        return min(eligible)[-1] if eligible else None
    finally:
        db.close()


def reserve_request(provider: str, estimated_tokens: int = 0,
                    now: float | None = None) -> bool:
    """Atomically reserve daily request/token headroom before contacting a provider."""
    if provider not in PROVIDER_ORDER or not provider_api_allowed(provider):
        return False
    moment = time.time() if now is None else float(now)
    day = time.strftime("%Y-%m-%d", time.gmtime(moment))
    estimate = max(0, int(estimated_tokens))
    request_cap, token_cap = _cap(provider, "request"), _cap(provider, "token")
    db = _connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM provider_state WHERE provider=?", (provider,)).fetchone()
        values = dict(row) if row else {}
        if row and float(values.get("cooldown_until", 0) or 0) > moment:
            db.rollback()
            return False
        same_day = values.get("request_day") == day
        requests = int(values.get("requests_today", 0)) if same_day else 0
        tokens = int(values.get("tokens_today", 0)) if same_day else 0
        reserved_requests = int(values.get("reserved_requests_today", 0)) if same_day else 0
        reserved_tokens = int(values.get("reserved_tokens_today", 0)) if same_day else 0
        if request_cap and requests + reserved_requests >= request_cap:
            db.rollback()
            return False
        if token_cap and tokens + reserved_tokens + estimate > token_cap:
            db.rollback()
            return False
        if provider == "fortytwo":
            # Fortytwo Free uses rolling account-level limits. Keep conservative local
            # headroom below the published 10 RPM / 250 RPH ceilings.
            rpm = max(1, int(os.getenv("TSL_AI_FORTYTWO_MAX_REQUESTS_PER_MINUTE", "8")))
            rph = max(1, int(os.getenv("TSL_AI_FORTYTWO_MAX_REQUESTS_PER_HOUR", "200")))
            hourly_token_cap = max(1, int(os.getenv("TSL_AI_FORTYTWO_HOURLY_TOKEN_CAP", "500000")))
            db.execute("DELETE FROM provider_request_events WHERE requested_at < ?", (moment - 86400,))
            recent_minute = db.execute(
                "SELECT COUNT(*) FROM provider_request_events WHERE provider=? AND requested_at>?",
                (provider, moment - 60)
            ).fetchone()[0]
            recent_hour = db.execute(
                "SELECT COUNT(*) FROM provider_request_events WHERE provider=? AND requested_at>?",
                (provider, moment - 3600)
            ).fetchone()[0]
            hourly_tokens = db.execute(
                "SELECT COALESCE(SUM(estimated_tokens),0) FROM provider_request_events WHERE provider=? AND requested_at>?",
                (provider, moment - 3600)
            ).fetchone()[0]
            if recent_minute >= rpm or recent_hour >= rph or hourly_tokens + estimate > hourly_token_cap:
                db.rollback()
                return False
            db.execute("INSERT INTO provider_request_events(provider,requested_at,estimated_tokens) VALUES(?,?,?)",
                       (provider, moment, estimate))
        if row:
            db.execute(
                """UPDATE provider_state SET request_day=?,
                   requests_today=?, tokens_today=?, input_tokens_today=?, output_tokens_today=?,
                   reserved_requests_today=?, reserved_tokens_today=?, updated_at=?
                   WHERE provider=?""",
                (day, requests, tokens, int(values.get("input_tokens_today", 0)) if same_day else 0,
                 int(values.get("output_tokens_today", 0)) if same_day else 0,
                 reserved_requests + 1, reserved_tokens + estimate, moment, provider)
            )
        else:
            db.execute(
                """INSERT INTO provider_state
                   (provider,request_day,reserved_requests_today,reserved_tokens_today,updated_at)
                   VALUES(?,?,?,?,?)""",
                (provider, day, 1, estimate, moment)
            )
        db.commit()
        return True
    finally:
        db.close()


def record_result(provider: str, status: str, http_status: int | None = None,
                  latency_ms: int | None = None, now: float | None = None,
                  usage: dict | None = None, estimated_tokens: int = 0,
                  reserved: bool = False, retry_after_seconds: int | None = None) -> None:
    if provider not in PROVIDER_ORDER:
        raise ValueError("unsupported_provider")
    moment = time.time() if now is None else float(now)
    day = time.strftime("%Y-%m-%d", time.gmtime(moment))
    transient = http_status is not None and (http_status in {408, 425, 429} or 500 <= http_status <= 599)
    retry_delay = max(0, min(3600, int(retry_after_seconds or 0)))
    cooldown_seconds = retry_delay if retry_delay else (900 if http_status == 429 else 120 if transient else 60 if status in {"review_failed", "connection_failed"} else 0)
    cooldown = moment + cooldown_seconds
    ok = status in {"ok", "reviewed"}
    input_tokens, output_tokens = _usage_counts(usage)
    actual_tokens = input_tokens + output_tokens
    estimate = max(0, int(estimated_tokens))
    # When providers omit usage metadata, retain the reservation estimate conservatively.
    counted_tokens = actual_tokens if actual_tokens else estimate
    db = _connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM provider_state WHERE provider=?", (provider,)).fetchone()
        values = dict(row) if row else {}
        same_day = values.get("request_day") == day
        requests = int(values.get("requests_today", 0)) if same_day else 0
        tokens = int(values.get("tokens_today", 0)) if same_day else 0
        input_today = int(values.get("input_tokens_today", 0)) if same_day else 0
        output_today = int(values.get("output_tokens_today", 0)) if same_day else 0
        reserved_requests = int(values.get("reserved_requests_today", 0)) if same_day else 0
        reserved_tokens = int(values.get("reserved_tokens_today", 0)) if same_day else 0
        db.execute(
            """INSERT INTO provider_state
            (provider,request_day,requests_today,successes,failures,last_status,last_http_status,
             last_latency_ms,cooldown_until,tokens_today,input_tokens_today,output_tokens_today,
             reserved_requests_today,reserved_tokens_today,last_input_tokens,last_output_tokens,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(provider) DO UPDATE SET
              request_day=excluded.request_day,
              requests_today=excluded.requests_today,
              successes=provider_state.successes+excluded.successes,
              failures=provider_state.failures+excluded.failures,
              last_status=excluded.last_status,
              last_http_status=excluded.last_http_status,
              last_latency_ms=excluded.last_latency_ms,
              cooldown_until=CASE WHEN excluded.cooldown_until>excluded.updated_at
                                  THEN excluded.cooldown_until ELSE 0 END,
              tokens_today=excluded.tokens_today,
              input_tokens_today=excluded.input_tokens_today,
              output_tokens_today=excluded.output_tokens_today,
              reserved_requests_today=excluded.reserved_requests_today,
              reserved_tokens_today=excluded.reserved_tokens_today,
              last_input_tokens=excluded.last_input_tokens,
              last_output_tokens=excluded.last_output_tokens,
              updated_at=excluded.updated_at""",
            (provider, day, requests + 1, int(ok), int(not ok), status, http_status,
             max(0, int(latency_ms)) if latency_ms is not None else None, cooldown,
             tokens + counted_tokens, input_today + input_tokens,
             output_today + output_tokens, max(0, reserved_requests - (1 if reserved else 0)),
             max(0, reserved_tokens - estimate) if reserved else reserved_tokens,
             input_tokens, output_tokens, moment)
        )
        db.commit()
    finally:
        db.close()


def status(now: float | None = None) -> dict[str, dict]:
    moment = time.time() if now is None else float(now)
    day = time.strftime("%Y-%m-%d", time.gmtime(moment))
    db = _connect()
    try:
        rows = {item["provider"]: item for item in db.execute("SELECT * FROM provider_state").fetchall()}
        durable = os.getenv("TSL_AI_ROUTER_PERSISTENT", "false").strip().lower() in {"1", "true", "yes", "on"}
        result = {}
        for name in PROVIDER_ORDER:
            row = rows.get(name)
            same_day = bool(row and row["request_day"] == day)
            request_cap, token_cap = _cap(name, "request"), _cap(name, "token")
            requests = row["requests_today"] if same_day else 0
            tokens = row["tokens_today"] if same_day else 0
            reserved_requests = row["reserved_requests_today"] if same_day else 0
            reserved_tokens = row["reserved_tokens_today"] if same_day else 0
            cooldown_until = float(row["cooldown_until"] or 0) if row else 0
            request_remaining = max(0, request_cap - requests - reserved_requests) if request_cap else None
            token_remaining = max(0, token_cap - tokens - reserved_tokens) if token_cap else None
            fortytwo_limits = None
            if name == "fortytwo":
                recent_minute = db.execute(
                    "SELECT COUNT(*) FROM provider_request_events WHERE provider=? AND requested_at>?",
                    (name, moment - 60)
                ).fetchone()[0]
                recent_hour = db.execute(
                    "SELECT COUNT(*) FROM provider_request_events WHERE provider=? AND requested_at>?",
                    (name, moment - 3600)
                ).fetchone()[0]
                hourly_tokens = db.execute(
                    "SELECT COALESCE(SUM(estimated_tokens),0) FROM provider_request_events WHERE provider=? AND requested_at>?",
                    (name, moment - 3600)
                ).fetchone()[0]
                fortytwo_limits = {
                    "requests_last_minute": recent_minute, "requests_last_hour": recent_hour,
                    "local_requests_per_minute_cap": int(os.getenv("TSL_AI_FORTYTWO_MAX_REQUESTS_PER_MINUTE", "8")),
                    "local_requests_per_hour_cap": int(os.getenv("TSL_AI_FORTYTWO_MAX_REQUESTS_PER_HOUR", "200")),
                    "estimated_tokens_last_hour": hourly_tokens,
                    "local_hourly_token_cap": int(os.getenv("TSL_AI_FORTYTWO_HOURLY_TOKEN_CAP", "500000")),
                    "rate_limited": bool(
                        recent_minute >= int(os.getenv("TSL_AI_FORTYTWO_MAX_REQUESTS_PER_MINUTE", "8"))
                        or recent_hour >= int(os.getenv("TSL_AI_FORTYTWO_MAX_REQUESTS_PER_HOUR", "200"))
                        or hourly_tokens >= int(os.getenv("TSL_AI_FORTYTWO_HOURLY_TOKEN_CAP", "500000"))
                    ),
                    "limits_scope": "this_app_instance_and_configured_sqlite_database_only"
                }
            result[name] = {
                "requests_today": requests, "successes": row["successes"] if row else 0,
                "failures": row["failures"] if row else 0,
                "last_status": row["last_status"] if row else "not_called",
                "last_http_status": row["last_http_status"] if row else None,
                "last_latency_ms": row["last_latency_ms"] if row else None,
                "tokens_today": tokens,
                "input_tokens_today": row["input_tokens_today"] if same_day else 0,
                "output_tokens_today": row["output_tokens_today"] if same_day else 0,
                "reserved_requests_today": reserved_requests,
                "reserved_tokens_today": reserved_tokens,
                "daily_request_cap": request_cap or None,
                "daily_token_cap": token_cap or None,
                "requests_remaining": request_remaining, "tokens_remaining": token_remaining,
                "quota_cap_configured": bool(request_cap or token_cap),
                "quota_limited": bool((request_cap and requests + reserved_requests >= request_cap) or
                                      (token_cap and tokens + reserved_tokens >= token_cap) or
                                      (fortytwo_limits and fortytwo_limits.get("rate_limited"))),
                "circuit_open": cooldown_until > moment,
                "cooldown_until": cooldown_until or None,
                "storage": "sqlite_configured_path",
                "durability_confirmed": durable,
                "durability_warning": None if durable else "Verify the SQLite path is on a durable mounted volume before setting TSL_AI_ROUTER_PERSISTENT=true.",
                "rolling_limits": fortytwo_limits,
            }
        return result
    finally:
        db.close()
