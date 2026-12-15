#!/usr/bin/env python3
"""Build a small, sanitized research evidence bundle for the Trade Signal Lab API.

Runs only in the isolated research worker. It reads JSON summaries, never raw
account history, and optionally posts the bounded bundle to the authenticated API.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPORTS = {
    "forecast_benchmark": "forecast-benchmark.json",
    "evidently_drift": "evidently-drift-summary.json",
    "page_hinkley_drift": "forecast-drift.page-hinkley.json",
    "statsforecast_baseline": "statsforecast-baseline.json",
    "optuna_search": "optuna-summary.json",
    "mlflow_summary": "mlflow-summary.json",
    "quantstats": "quantstats-summary.json",
    "duckdb_quality": "duckdb-quality-summary.json",
    "engine_weight_proposals": "engine-weight-proposals.json",
    "strategy_proposals": "strategy-proposals.json",
    "strategy_parameter_optimizer": "strategy-parameter-optimizer.json",
}
FORBIDDEN = ("key", "token", "password", "secret", "account", "deal", "order",
             "position", "email", "phone", "credential", "authorization", "url", "path")


def _safe(value: Any, depth: int = 0) -> Any:
    if depth > 8:
        raise ValueError("report nesting too deep")
    if isinstance(value, dict):
        if len(value) > 100:
            raise ValueError("report object too large")
        result = {}
        for key, item in value.items():
            if not isinstance(key, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,48}", key):
                continue
            if (any(part in key for part in FORBIDDEN)
                    and key not in {"account_mode", "credentials_included", "orders_sent"}) or key.endswith("_id"):
                continue
            result[key] = _safe(item, depth + 1)
        return result
    if isinstance(value, list):
        return [_safe(item, depth + 1) for item in value[:100]]
    if isinstance(value, str):
        if (re.search(r"(?i)(https?://|www\.|\bBearer\s|AIza[0-9A-Za-z_-]{20,}|gsk_[0-9A-Za-z]{20,}|sk-[A-Za-z0-9_-]{16,}|[0-9]{20,})", value)
                or "@" in value):
            return None
        return value[:160]
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return None


def build_bundle(directory: Path) -> dict[str, Any]:
    reports = {}
    for name, filename in REPORTS.items():
        source = directory / filename
        if not source.is_file():
            reports[name] = {"status": "not_provided"}
            continue
        try:
            raw = json.loads(source.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("report root must be an object")
            reports[name] = {"status": "available", "summary": _safe(raw)}
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            reports[name] = {"status": "invalid", "error_type": type(exc).__name__}
    snapshot = {"status": "not_provided"}
    snapshot_path = directory / "forecast-snapshot-metadata.json"
    if snapshot_path.is_file():
        try:
            raw_snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
            if isinstance(raw_snapshot, dict):
                snapshot = {"status": raw_snapshot.get("status", "invalid"), "summary": _safe(raw_snapshot)}
            else:
                snapshot = {"status": "invalid"}
        except (OSError, ValueError, json.JSONDecodeError):
            snapshot = {"status": "invalid"}
    return {
        "schema_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "source": "isolated_research_worker",
        "snapshot": snapshot,
        "reports": reports,
        "safety": {
            "raw_trades_included": False,
            "credentials_included": False,
            "orders_sent": False,
            "production_settings_changed": False,
            "holdout_used_for_tuning": False,
        },
    }


def post_bundle(bundle: dict[str, Any], endpoint: str, token: str) -> None:
    from urllib.parse import urlparse
    parsed = urlparse(endpoint)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.port not in (None, 443)
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path.rstrip("/") != "/ai/supervisor/research-evidence"):
        raise ValueError("research evidence upload requires the HTTPS evidence route")
    allowed_hosts = {
        item.strip().lower() for item in os.getenv("TSL_PUBLIC_EDGE_ALLOWED_HOSTS", "").split(",")
        if item.strip()
    }
    if not allowed_hosts or parsed.hostname.lower() not in allowed_hosts:
        raise ValueError("research evidence host is not allowlisted")
    if not token or not 32 <= len(token) <= 128:
        raise ValueError("TSL_RESEARCH_WORKER_TOKEN (32 to 128 characters) is required")
    body = json.dumps({"bundle": bundle}, ensure_ascii=False, allow_nan=False).encode("utf-8")
    request = urllib.request.Request(endpoint, data=body, headers={
        "Content-Type": "application/json", "X-Research-Worker-Token": token
    }, method="POST")

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    try:
        opener = urllib.request.build_opener(_NoRedirect)
        with opener.open(request, timeout=20) as response:
            if response.status < 200 or response.status >= 300:
                raise RuntimeError("research evidence upload failed")
    except Exception:
        raise RuntimeError("research evidence upload request failed") from None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("research-output/ai-evidence-bundle.json"))
    parser.add_argument("--upload", action="store_true")
    args = parser.parse_args()
    bundle = build_bundle(args.input_dir)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(args.output.suffix + ".tmp")
    temporary.write_text(json.dumps(bundle, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(args.output)
    if args.upload:
        endpoint = os.getenv("TSL_RESEARCH_EVIDENCE_API_URL", "").strip()
        token = os.getenv("TSL_RESEARCH_WORKER_TOKEN", "").strip()
        if not endpoint:
            raise ValueError("TSL_RESEARCH_EVIDENCE_API_URL is required for upload")
        post_bundle(bundle, endpoint, token)
    print(json.dumps({"reports": {key: value["status"] for key, value in bundle["reports"].items()}}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
