"""Validated storage for sanitized evidence exported by the isolated research worker."""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SCHEMA_VERSION = 1
_FORBIDDEN_KEY_PARTS = ("key", "token", "password", "secret", "account", "deal", "order",
                        "position", "email", "phone", "credential", "authorization", "url", "path")


def _db_path() -> Path:
    configured = os.getenv("TSL_RESEARCH_EVIDENCE_DB_PATH", "").strip()
    if configured:
        return Path(configured)
    root = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    return root / "research_evidence.sqlite3"


def _clean(value: Any, depth: int = 0) -> Any:
    if depth > 5:
        raise ValueError("research_evidence_nesting_too_deep")
    if isinstance(value, dict):
        if len(value) > 100:
            raise ValueError("research_evidence_object_too_large")
        result = {}
        for key, item in value.items():
            if not isinstance(key, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,48}", key):
                raise ValueError("research_evidence_invalid_field_name")
            if (any(part in key for part in _FORBIDDEN_KEY_PARTS) and key not in {"account_mode", "credentials_included", "orders_sent"}) or key.endswith("_id"):
                raise ValueError("research_evidence_sensitive_field_rejected")
            result[key] = _clean(item, depth + 1)
        return result
    if isinstance(value, list):
        if len(value) > 100:
            raise ValueError("research_evidence_list_too_large")
        return [_clean(item, depth + 1) for item in value]
    if isinstance(value, str):
        if (len(value) > 160 or any(ord(ch) < 32 and ch not in "\n\t" for ch in value)
                or re.search(r"(?i)(https?://|www\.|\bBearer\s|AIza[0-9A-Za-z_-]{20,}|gsk_[0-9A-Za-z]{20,}|sk-[A-Za-z0-9_-]{16,}|[0-9]{20,})", value)
                or "@" in value):
            raise ValueError("research_evidence_string_invalid_or_sensitive")
        return value
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        import math
        if not math.isfinite(value):
            raise ValueError("research_evidence_non_finite_number")
        return value
    raise ValueError("research_evidence_value_type_invalid")


def validate_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(bundle, dict) or len(json.dumps(bundle, ensure_ascii=False, allow_nan=False)) > 60000:
        raise ValueError("research_evidence_bundle_invalid_or_too_large")
    if bundle.get("schema_version") != _SCHEMA_VERSION:
        raise ValueError("research_evidence_schema_version_unsupported")
    if bundle.get("source") != "isolated_research_worker":
        raise ValueError("research_evidence_source_invalid")
    generated = bundle.get("generated_at_utc")
    if not isinstance(generated, str):
        raise ValueError("research_evidence_timestamp_missing")
    try:
        parsed = datetime.fromisoformat(generated.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError
    except ValueError:
        raise ValueError("research_evidence_timestamp_invalid") from None
    reports = bundle.get("reports")
    allowed_reports = {"forecast_benchmark", "evidently_drift", "statsforecast_baseline",
                       "optuna_search", "mlflow_summary", "quantstats", "duckdb_quality",
                       "engine_weight_proposals", "strategy_proposals", "strategy_parameter_optimizer"}
    if not isinstance(reports, dict) or set(reports) - allowed_reports:
        raise ValueError("research_evidence_reports_invalid")
    clean = _clean(bundle)
    if set(clean) != {"schema_version", "generated_at_utc", "source", "reports", "safety"}:
        raise ValueError("research_evidence_top_level_fields_invalid")
    safety = clean.get("safety")
    if safety != {"raw_trades_included": False, "credentials_included": False,
                  "orders_sent": False, "production_settings_changed": False,
                  "holdout_used_for_tuning": False}:
        raise ValueError("research_evidence_safety_contract_invalid")
    return clean


def save_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    clean = validate_bundle(bundle)
    payload = json.dumps(clean, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    created = clean["generated_at_utc"]
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS research_evidence (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            generated_at_utc TEXT NOT NULL,
            payload_json TEXT NOT NULL
        )""")
        db.execute("INSERT INTO research_evidence(generated_at_utc,payload_json) VALUES(?,?)",
                   (created, payload))
        db.execute("""DELETE FROM research_evidence WHERE id NOT IN
                      (SELECT id FROM research_evidence ORDER BY id DESC LIMIT 20)""")
        db.commit()
    finally:
        db.close()
    return {"status": "stored", "generated_at_utc": created, "reports": sorted(clean["reports"])}


def latest_bundle() -> dict[str, Any]:
    path = _db_path()
    if not path.is_file():
        return {"status": "not_provided", "reports": {}}
    db = sqlite3.connect(path, timeout=5)
    try:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT payload_json FROM research_evidence ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            return {"status": "not_provided", "reports": {}}
        bundle = json.loads(row["payload_json"])
        return {"status": "available", **bundle}
    finally:
        db.close()
