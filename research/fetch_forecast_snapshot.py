#!/usr/bin/env python3
"""Fetch the bounded, identifier-free forecast snapshot into a local read-only research DB."""
from __future__ import annotations

import json
import math
import os
import sqlite3
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

# Mirrors backend/timeframe_catalog.py, which is the source of truth. 30m and 4h
# were cancelled by the owner on 16 December 2026, so a snapshot naming them is
# refused instead of being written into the research journal.
TIMEFRAMES = {"1m", "5m", "15m", "1h"}
FIELDS = {
    "symbol", "timeframe", "model", "horizon_candles", "origin_close",
    "forecast_close", "actual_close", "created_at", "resolved_at",
    "account_mode", "ensemble_complete", "target_timestamp", "market_regime",
}


def _validate_snapshot(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        raise ValueError("research_snapshot_schema_invalid")
    if payload.get("source") != "forecast_monitor_read_only":
        raise ValueError("research_snapshot_source_invalid")
    if payload.get("status") not in {"available", "no_verified_rows", "not_provided"}:
        raise ValueError("research_snapshot_status_invalid")
    max_age_days = payload.get("max_age_days")
    if isinstance(max_age_days, bool) or not isinstance(max_age_days, int) or not 1 <= max_age_days <= 3650:
        raise ValueError("research_snapshot_max_age_invalid")
    window_start = payload.get("window_start_utc")
    if not isinstance(window_start, str) or not window_start.endswith("Z"):
        raise ValueError("research_snapshot_window_invalid")
    if not isinstance(payload.get("truncated"), bool):
        raise ValueError("research_snapshot_truncated_flag_invalid")
    rows = payload.get("rows")
    if not isinstance(rows, list) or len(rows) > 10000:
        raise ValueError("research_snapshot_rows_invalid")
    clean: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != FIELDS:
            raise ValueError("research_snapshot_fields_invalid")
        if row.get("account_mode") not in {"demo", "real"}:
            raise ValueError("research_snapshot_account_mode_invalid")
        if row.get("ensemble_complete") not in (1, True):
            raise ValueError("research_snapshot_ensemble_incomplete")
        if row.get("timeframe") not in TIMEFRAMES:
            raise ValueError("research_snapshot_timeframe_invalid")
        if not isinstance(row.get("symbol"), str) or not 1 <= len(row["symbol"]) <= 32:
            raise ValueError("research_snapshot_symbol_invalid")
        if not isinstance(row.get("model"), str) or not 1 <= len(row["model"]) <= 64:
            raise ValueError("research_snapshot_model_invalid")
        horizon = row.get("horizon_candles")
        if isinstance(horizon, bool) or not isinstance(horizon, int) or not 1 <= horizon <= 12:
            raise ValueError("research_snapshot_horizon_invalid")
        for field in ("origin_close", "forecast_close", "actual_close"):
            value = row.get(field)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError("research_snapshot_price_invalid")
        for field in ("created_at", "resolved_at", "target_timestamp"):
            value = row.get(field)
            if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
                raise ValueError("research_snapshot_timestamp_invalid")
        regime = row.get("market_regime")
        if not isinstance(regime, str) or len(regime) > 32:
            raise ValueError("research_snapshot_regime_invalid")
        clean.append({key: row[key] for key in FIELDS})
    if payload.get("row_count") != len(clean):
        raise ValueError("research_snapshot_row_count_mismatch")
    return clean


def fetch_forecast_snapshot(endpoint: str, token: str, output_db: Path, timeout: int = 30) -> dict[str, Any]:
    parsed = urlparse(endpoint)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.port not in (None, 443)
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path.rstrip("/") != "/ai/supervisor/research-snapshot"):
        raise ValueError("research_snapshot_url_must_be_https_snapshot_path")
    allowed_hosts = {
        item.strip().lower() for item in os.getenv("TSL_PUBLIC_EDGE_ALLOWED_HOSTS", "").split(",")
        if item.strip()
    }
    if not allowed_hosts or parsed.hostname.lower() not in allowed_hosts:
        raise ValueError("research_snapshot_host_not_allowlisted")
    if not token or not 32 <= len(token) <= 128:
        raise ValueError("TSL_RESEARCH_WORKER_TOKEN_must_be_32_to_128_characters")
    request = urllib.request.Request(endpoint, headers={
        "Accept": "application/json",
        "X-Research-Worker-Token": token,
    }, method="GET")

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    try:
        opener = urllib.request.build_opener(_NoRedirect)
        with opener.open(request, timeout=timeout) as response:
            if response.status != 200:
                raise RuntimeError("research_snapshot_download_failed")
            raw = response.read(8 * 1024 * 1024 + 1)
    except Exception:
        raise RuntimeError("research_snapshot_request_failed") from None
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError("research_snapshot_exceeds_8_mib")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("research_snapshot_json_invalid") from None
    rows = _validate_snapshot(payload)

    output_db.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_db.with_suffix(output_db.suffix + ".tmp")
    temporary.unlink(missing_ok=True)
    connection = sqlite3.connect(temporary)
    try:
        connection.execute("""CREATE TABLE forecast_observations (
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            model TEXT NOT NULL,
            horizon_candles INTEGER NOT NULL,
            origin_close REAL NOT NULL,
            forecast_close REAL NOT NULL,
            actual_close REAL,
            created_at INTEGER NOT NULL,
            resolved_at INTEGER,
            account_mode TEXT NOT NULL,
            ensemble_complete INTEGER NOT NULL,
            target_timestamp INTEGER,
            market_regime TEXT NOT NULL
        )""")
        connection.executemany(
            """INSERT INTO forecast_observations (
                symbol,timeframe,model,horizon_candles,origin_close,forecast_close,
                actual_close,created_at,resolved_at,account_mode,ensemble_complete,
                target_timestamp,market_regime
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [(
                row["symbol"], row["timeframe"], row["model"], row["horizon_candles"],
                row["origin_close"], row["forecast_close"], row["actual_close"],
                row["created_at"], row["resolved_at"], row["account_mode"],
                int(row["ensemble_complete"]), row["target_timestamp"], row["market_regime"],
            ) for row in rows],
        )
        connection.commit()
    finally:
        connection.close()
    os.replace(temporary, output_db)
    return {
        "status": payload["status"],
        "row_count": len(rows),
        "truncated": payload["truncated"],
        "max_age_days": payload["max_age_days"],
        "window_start_utc": payload["window_start_utc"],
        "snapshot_generated_at_utc": payload.get("generated_at_utc"),
        "database_path": str(output_db),
    }
