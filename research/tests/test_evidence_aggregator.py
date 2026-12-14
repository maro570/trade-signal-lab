import json
from pathlib import Path

from research.evidence_aggregator import build_bundle, post_bundle


def test_bundle_marks_missing_reports_and_safety(tmp_path):
    bundle = build_bundle(tmp_path)
    assert bundle["source"] == "isolated_research_worker"
    assert bundle["reports"]["forecast_benchmark"]["status"] == "not_provided"
    assert bundle["safety"]["orders_sent"] is False
    assert bundle["safety"]["credentials_included"] is False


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
