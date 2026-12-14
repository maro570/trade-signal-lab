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

    monkeypatch.setattr(main.research_evidence_store, "latest_bundle", lambda account_mode="demo": {
        "status": "available",
        "generated_at_utc": "2026-12-09T00:00:00Z",
        "reports": {
            "engine_weight_proposals": {
                "status": "available",
                "summary": {
                    "status": "available", "cohort_count": 2,
                    "proposals": [
                        {"cohort": {"account_mode": "demo", "symbol": "EURUSD",
                                    "timeframe": "5m", "horizon_candles": 1},
                         "candidates": [{"engine": "chronos_2"}]},
                        {"cohort": {"account_mode": "real", "symbol": "EURUSD",
                                    "timeframe": "5m", "horizon_candles": 1},
                         "candidates": [{"engine": "tirex"}]},
                    ],
                },
            },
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
    assert packet["engine_weight_research"]["cohort_count"] == 1
    assert len(packet["engine_weight_research"]["groups"]) == 1
    assert packet["engine_weight_research"]["groups"][0]["account_mode"] == "demo"
    assert packet["block_reason"] == "research_worker_summary_is_not_server_verified_exness_demo_cost_evidence"



def test_latest_bundle_filters_forecast_and_engine_evidence_by_account_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_RESEARCH_EVIDENCE_DB_PATH", str(tmp_path / "account-evidence.sqlite3"))
    value = bundle()
    value["reports"]["forecast_benchmark"]["summary"] = {
        "rows_seen": 100, "verified_rows": 80, "unverified_rows": 20,
        "valid_rows": 80, "invalid_rows": 0,
        "groups": [
            {"cohort": {"account_mode": "demo", "symbol": "EURUSD"},
             "total": {"samples": 30}},
            {"cohort": {"account_mode": "real", "symbol": "EURUSD"},
             "total": {"samples": 50}},
        ],
    }
    value["reports"]["engine_weight_proposals"] = {
        "status": "available",
        "summary": {
            "status": "available", "cohort_count": 2,
            "proposals": [
                {"cohort": {"account_mode": "demo", "symbol": "EURUSD"}, "candidates": []},
                {"cohort": {"account_mode": "real", "symbol": "EURUSD"}, "candidates": []},
            ],
        },
    }
    value["reports"]["strategy_parameter_optimizer"]["summary"] = {
        "status": "candidates_available",
        "account_mode": "research_dataset_unverified",
        "changes": [],
    }
    store.save_bundle(value)

    demo = store.latest_bundle(account_mode="demo")
    real = store.latest_bundle(account_mode="real")

    assert demo["account_mode"] == "demo"
    assert [row["cohort"]["account_mode"] for row in
            demo["reports"]["forecast_benchmark"]["summary"]["groups"]] == ["demo"]
    assert demo["reports"]["forecast_benchmark"]["summary"]["account_verified_samples"] == 30
    assert "unverified_rows" not in demo["reports"]["forecast_benchmark"]["summary"]
    assert [row["cohort"]["account_mode"] for row in
            demo["reports"]["engine_weight_proposals"]["summary"]["proposals"]] == ["demo"]
    assert "strategy_parameter_optimizer" in demo["reports"]

    assert real["account_mode"] == "real"
    assert [row["cohort"]["account_mode"] for row in
            real["reports"]["forecast_benchmark"]["summary"]["groups"]] == ["real"]
    assert [row["cohort"]["account_mode"] for row in
            real["reports"]["engine_weight_proposals"]["summary"]["proposals"]] == ["real"]
    assert "strategy_parameter_optimizer" not in real["reports"]


def test_latest_bundle_rejects_invalid_account_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_RESEARCH_EVIDENCE_DB_PATH", str(tmp_path / "invalid-account-mode.sqlite3"))
    store.save_bundle(bundle())
    with pytest.raises(ValueError, match="account_mode must be demo or real"):
        store.latest_bundle(account_mode="all")


def test_drift_reports_are_filtered_to_the_requested_account(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_RESEARCH_EVIDENCE_DB_PATH", str(tmp_path / "drift-evidence.sqlite3"))
    value = bundle()
    value["reports"]["evidently_drift"] = {
        "status": "available", "summary": {"cohort": {"account_mode": "demo", "symbol": "EURUSD"}}
    }
    value["reports"]["page_hinkley_drift"] = {
        "status": "available", "summary": {
            "cohort": {"account_mode": "demo", "symbol": "EURUSD"},
            "drift_detected": True, "advisory_only": True,
        }
    }
    store.save_bundle(value)
    demo = store.latest_bundle(account_mode="demo")
    real = store.latest_bundle(account_mode="real")
    assert "page_hinkley_drift" in demo["reports"]
    assert "evidently_drift" in demo["reports"]
    assert "page_hinkley_drift" not in real["reports"]
    assert "evidently_drift" not in real["reports"]
