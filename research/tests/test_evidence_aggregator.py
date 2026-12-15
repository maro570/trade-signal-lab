import json
from pathlib import Path
import urllib.request

from research.evidence_aggregator import build_bundle, post_bundle


def test_bundle_marks_missing_reports_and_safety(tmp_path):
    bundle = build_bundle(tmp_path)
    assert bundle["source"] == "isolated_research_worker"
    assert bundle["reports"]["forecast_benchmark"]["status"] == "not_provided"
    assert bundle["safety"]["orders_sent"] is False
    assert bundle["safety"]["credentials_included"] is False
    assert bundle["snapshot"]["status"] == "not_provided"


def test_bundle_keeps_no_verified_rows_status_explicit(tmp_path):
    (tmp_path / "forecast-snapshot-metadata.json").write_text(json.dumps({
        "status": "no_verified_rows",
        "row_count": 0,
        "truncated": False,
        "max_age_days": 365,
        "window_start_utc": "2025-12-15T00:00:00Z",
    }), encoding="utf-8")
    bundle = build_bundle(tmp_path)
    assert bundle["snapshot"]["status"] == "no_verified_rows"
    assert bundle["snapshot"]["summary"]["row_count"] == 0


def test_bundle_sanitizes_identifiers_and_credentials(tmp_path):
    (tmp_path / "forecast-benchmark.json").write_text(json.dumps({
        "valid_rows": 10, "api_key": "secret", "account_id": "123",
        "groups": [{"cohort": {"symbol": "EURUSD", "model": "Chronos-2"},
                    "validation": {"samples": 8, "mae": 0.2}}]
    }), encoding="utf-8")
    bundle = build_bundle(tmp_path)
    summary = bundle["reports"]["forecast_benchmark"]["summary"]
    assert "api_key" not in summary
    assert "account_id" not in summary
    assert summary["groups"][0]["cohort"]["symbol"] == "EURUSD"


def test_upload_requires_https_or_loopback(tmp_path):
    bundle = build_bundle(tmp_path)
    try:
        post_bundle(bundle, "http://example.com/ai/supervisor/research-evidence", "x" * 40)
    except ValueError as exc:
        assert "HTTPS" in str(exc)
    else:
        raise AssertionError("remote HTTP endpoint must be rejected")



def test_upload_uses_only_allowlisted_worker_host_and_scoped_header(tmp_path, monkeypatch):
    bundle = build_bundle(tmp_path)
    monkeypatch.setenv("TSL_PUBLIC_EDGE_ALLOWED_HOSTS", "edge.example.test")
    seen = {}

    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *_args): return None

    class Opener:
        def open(self, request, timeout):
            seen["url"] = request.full_url
            seen["token"] = request.get_header("X-research-worker-token")
            seen["timeout"] = timeout
            return Response()

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_args: Opener())
    post_bundle(
        bundle,
        "https://edge.example.test/ai/supervisor/research-evidence",
        "test-research-worker-" + "w" * 40,
    )
    assert seen["url"].endswith("/ai/supervisor/research-evidence")
    assert seen["token"] == "test-research-worker-" + "w" * 40
    assert seen["timeout"] == 20


def test_upload_rejects_hosts_outside_the_edge_allowlist(tmp_path, monkeypatch):
    bundle = build_bundle(tmp_path)
    monkeypatch.setenv("TSL_PUBLIC_EDGE_ALLOWED_HOSTS", "trusted.example.test")
    try:
        post_bundle(
            bundle,
            "https://untrusted.example.test/ai/supervisor/research-evidence",
            "test-research-worker-" + "w" * 40,
        )
    except ValueError as exc:
        assert "allowlisted" in str(exc)
    else:
        raise AssertionError("untrusted upload host must be rejected")


def test_bundle_preserves_snapshot_freshness_and_truncation_metadata(tmp_path):
    (tmp_path / "forecast-snapshot-metadata.json").write_text(json.dumps({
        "status": "available",
        "row_count": 10000,
        "truncated": True,
        "max_age_days": 365,
        "window_start_utc": "2025-12-15T00:00:00Z",
        "snapshot_generated_at_utc": "2026-12-15T00:00:00Z",
    }), encoding="utf-8")
    bundle = build_bundle(tmp_path)
    snapshot = bundle["snapshot"]["summary"]
    assert bundle["snapshot"]["status"] == "available"
    assert snapshot["truncated"] is True
    assert snapshot["max_age_days"] == 365
    assert snapshot["row_count"] == 10000


def test_bundle_preserves_account_mode_but_still_removes_account_identifiers(tmp_path):
    (tmp_path / "forecast-benchmark.json").write_text(json.dumps({
        "groups": [{"cohort": {"account_mode": "demo", "account_id": "sensitive",
                                "symbol": "EURUSD", "model": "Chronos-2"}}]
    }), encoding="utf-8")

    bundle = build_bundle(tmp_path)
    cohort = bundle["reports"]["forecast_benchmark"]["summary"]["groups"][0]["cohort"]

    assert cohort["account_mode"] == "demo"
    assert "account_id" not in cohort


def test_bundle_accepts_bounded_rolling_origin_report_depth(tmp_path):
    (tmp_path / "forecast-benchmark.json").write_text(json.dumps({
        "groups": [{
            "cohort": {"account_mode": "demo", "symbol": "EURUSD"},
            "rolling_origin": [{
                "fold": 1,
                "validation": {"samples": 5, "mae": 0.01, "smape_pct": 0.2},
                "train_through": 100,
                "validation_from": 101,
                "holdout_used_for_tuning": False,
            }],
        }]
    }), encoding="utf-8")
    bundle = build_bundle(tmp_path)
    report = bundle["reports"]["forecast_benchmark"]
    assert report["status"] == "available"
    fold = report["summary"]["groups"][0]["rolling_origin"][0]
    assert fold["validation"]["samples"] == 5
    assert fold["train_through"] < fold["validation_from"]


def test_bundle_includes_page_hinkley_sidecar(tmp_path):
    (tmp_path / "forecast-drift.page-hinkley.json").write_text(json.dumps({
        "algorithm": "one_sided_page_hinkley",
        "cohort": {"account_mode": "demo", "symbol": "EURUSD"},
        "drift_detected": False,
        "advisory_only": True,
    }), encoding="utf-8")
    bundle = build_bundle(tmp_path)
    report = bundle["reports"]["page_hinkley_drift"]
    assert report["status"] == "available"
    assert report["summary"]["cohort"]["account_mode"] == "demo"
