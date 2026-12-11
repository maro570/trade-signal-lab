import json
from datetime import datetime, timezone

import pytest

import research_evidence_store as store


def bundle():
    return {
        "schema_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source": "isolated_research_worker",
        "reports": {"forecast_benchmark": {"status": "available", "summary": {"valid_rows": 42}},
                    "strategy_parameter_optimizer": {"status": "available", "summary": {"status": "no_qualified_parameter_changes"}}},
        "safety": {"raw_trades_included": False, "credentials_included": False,
                   "orders_sent": False, "production_settings_changed": False,
                   "holdout_used_for_tuning": False},
    }


def test_save_and_read_latest(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_RESEARCH_EVIDENCE_DB_PATH", str(tmp_path / "evidence.sqlite3"))
    saved = store.save_bundle(bundle())
    assert saved["status"] == "stored"
    latest = store.latest_bundle()
    assert latest["status"] == "available"
    assert latest["reports"]["forecast_benchmark"]["summary"]["valid_rows"] == 42


@pytest.mark.parametrize("field", ["api_key", "account_number", "order_id", "position_id"])
def test_sensitive_fields_rejected(field):
    value = bundle()
    value["reports"]["forecast_benchmark"][field] = "must-not-pass"
    with pytest.raises(ValueError):
        store.validate_bundle(value)


def test_wrong_safety_contract_rejected():
    value = bundle()
    value["safety"]["orders_sent"] = True
    with pytest.raises(ValueError):
        store.validate_bundle(value)


def test_non_finite_numbers_rejected():
    value = bundle()
    value["reports"]["forecast_benchmark"]["summary"] = {"mae": float("nan")}
    with pytest.raises(ValueError):
        store.validate_bundle(value)

def test_secret_like_values_rejected():
    value = bundle()
    value["reports"]["forecast_benchmark"]["summary"] = {"note": "Bearer abcdefghijklmnopqrstuvwxyz"}
    with pytest.raises(ValueError):
        store.validate_bundle(value)


def test_safe_account_mode_provenance_is_preserved(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_RESEARCH_EVIDENCE_DB_PATH", str(tmp_path / "evidence.sqlite3"))
    value = bundle()
    value["reports"]["strategy_parameter_optimizer"]["summary"] = {
        "status": "candidates_available",
        "account_mode": "research_dataset_unverified",
        "data_provenance": "caller_supplied_ohlc_not_broker_verified",
        "real_data_used": False,
    }
    store.save_bundle(value)
    latest = store.latest_bundle()
    summary = latest["reports"]["strategy_parameter_optimizer"]["summary"]
    assert summary["account_mode"] == "research_dataset_unverified"
    assert summary["data_provenance"] == "caller_supplied_ohlc_not_broker_verified"


def test_research_optimizer_packet_is_visible_but_never_approval_authority(monkeypatch):
    import main

    monkeypatch.setattr(main.research_evidence_store, "latest_bundle", lambda: {
        "status": "available",
        "generated_at_utc": "2026-12-09T00:00:00Z",
        "reports": {
            "strategy_parameter_optimizer": {
                "status": "available",
                "summary": {
                    "status": "candidates_available",
                    "account_mode": "research_dataset_unverified",
                    "data_provenance": "caller_supplied_ohlc_not_broker_verified",
                    "cost_source": "caller_supplied_estimate_not_broker_reconciled",
                    "changes": [{
                        "strategy_key": "ema_directional_efficiency_trend",
                        "status": "candidate_passed_holdout_research_only",
                        "current_minimum_strength": 1,
                        "candidate_minimum_strength": 2,
                        "validation_samples": 31,
                        "holdout_samples": 30,
                    }],
                },
            }
        },
    })
    packet = main._research_optimizer_review_packet()
    assert packet["holdout_passed_research_candidates"] == 1
    assert packet["candidates"][0]["candidate_minimum_strength"] == 2
    assert packet["approval_eligible"] is False
    assert packet["block_reason"] == "research_worker_summary_is_not_server_verified_exness_demo_cost_evidence"
