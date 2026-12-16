import pytest
from model_runtime_diagnostics import model_preflight, model_runtime_status

def test_runtime_status_is_offline_and_honest():
    report = model_runtime_status()
    assert report["execution"] == "research_only_no_broker_orders"
    assert len(report["models"]) == 8
    assert all(row["weights_verified"] is False for row in report["models"])
    assert all(row["inference_tested_here"] is False for row in report["models"])

def test_chronos_preflight_checks_minimum_history():
    report = model_preflight("chronos2", 63, "1m")
    assert report["enough_data"] is False
    assert report["minimum_candles"] == 64
    assert report["ready_for_inference"] is False

def test_ttm_preflight_checks_512_context():
    report = model_preflight("granite_ttm", 512, "5m")
    assert report["enough_data"] is True
    assert report["minimum_candles"] == 512

@pytest.mark.parametrize("model_id", ["kronos", "timesfm", "tirex", "moirai", "sundial", "toto"])
def test_new_foundation_model_preflight_is_offline_and_explicit(model_id):
    report = model_preflight(model_id, 100, "1m")
    assert report["execution"] == "research_only_no_broker_orders"
    assert report["weights_verified"] is False
    assert report["ready_for_inference"] is False or isinstance(report["ready_for_inference"], bool)

def test_preflight_rejects_unknown_model_and_timeframe():
    with pytest.raises(ValueError):
        model_preflight("not-a-model", 100, "1m")
    with pytest.raises(ValueError):
        model_preflight("chronos2", 100, "30s")


def test_foundation_forecast_route_is_registered_and_rejects_unknown_model():
    from fastapi.testclient import TestClient
    from main import app
    response = TestClient(app).post("/research/foundation-forecast", json={
        "symbol":"EUR/USD", "timeframe":"1m", "mode":"forex", "model_id":"not-real",
        "prediction_length":3, "candles":[{"timestamp":1700000000+i*60,"open":1.1,"high":1.101,"low":1.099,"close":1.1} for i in range(70)]
    })
    assert response.status_code == 422
    assert "/research/foundation-forecast" in app.openapi()["paths"]


def test_foundation_compare_rejects_duplicate_and_unknown_models():
    from fastapi.testclient import TestClient
    from main import app
    base = {"symbol":"EUR/USD", "timeframe":"1m", "mode":"forex",
            "candles":[{"timestamp":1700000000+i*60,"open":1.1,"high":1.101,"low":1.099,"close":1.1} for i in range(70)]}
    client = TestClient(app)
    bad = client.post("/research/foundation-compare", json={**base,"model_ids":["kronos","bad"]})
    duplicate = client.post("/research/foundation-compare", json={**base,"model_ids":["kronos","kronos"]})
    assert bad.status_code == 422
    assert duplicate.status_code == 422
    assert "/research/foundation-compare" in app.openapi()["paths"]


def test_moirai_minimum_history_matches_adapter_context_policy():
    report = model_preflight("moirai", 63, "1m")
    assert report["minimum_candles"] == 64
    assert report["enough_data"] is False


def test_preflight_does_not_treat_config_only_cache_as_weights(tmp_path, monkeypatch):
    from model_runtime_diagnostics import _row, MODELS
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    cache = tmp_path / "hub" / MODELS["timesfm"]["cache_folder"] / "snapshots" / "abc123"
    cache.mkdir(parents=True)
    (cache / "config.json").write_text("{}")
    row = _row("timesfm", MODELS["timesfm"])
    assert row["checkpoint_files_present"] is False
    assert row["weights_cache_hint"] is False


def test_preflight_detects_checkpoint_file_but_does_not_claim_verified_weights(tmp_path, monkeypatch):
    from model_runtime_diagnostics import _row, MODELS
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    cache = tmp_path / "hub" / MODELS["timesfm"]["cache_folder"] / "snapshots" / "abc123"
    cache.mkdir(parents=True)
    (cache / "model.safetensors").write_bytes(b"test")
    row = _row("timesfm", MODELS["timesfm"])
    assert row["checkpoint_files_present"] is True
    assert row["weights_verified"] is False


def test_foundation_specs_keep_kronos_tokenizer_as_required_cache():
    from model_runtime_diagnostics import MODELS, _row
    assert "models--NeoQuasar--Kronos-Tokenizer-base" in MODELS["kronos"]["additional_cache_folders"]

def test_forecast_value_validation_rejects_non_positive_prices():
    from foundation_models_research import _finite
    with pytest.raises(RuntimeError):
        _finite([1.0, 0.0], 2)



def test_exact_active_eight_engine_artifacts_are_reported_without_claiming_inference():
    report = model_runtime_status()
    rows = report["active_eight_engines"]
    assert [row["id"] for row in rows] == [
        "chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini",
        "toto_2_22m", "toto_2_4m", "tirex", "sundial_base_128m",
    ]
    assert all(row["inference_verified"] is False for row in rows)
    assert all(row["live_execution_enabled"] is False for row in rows)
    assert "inference" in report["active_eight_engine_policy"].lower()


def test_missing_runtime_names_the_checkpoint_that_was_asked_for(tmp_path, monkeypatch):
    import foundation_models_research as research

    checkpoint = tmp_path / "toto-2.0-4m"
    checkpoint.mkdir()
    monkeypatch.setenv("TSL_ENGINE_CHECKPOINT", str(checkpoint))
    monkeypatch.setattr(research, "_CACHE", {})
    monkeypatch.setattr(research, "_torch_device",
                        lambda: (_ for _ in ()).throw(ImportError("no torch")))

    with pytest.raises(RuntimeError) as excinfo:
        research._load("toto")

    message = str(excinfo.value)
    assert "toto-2.0-4m runtime is optional" in message
    assert "22M" not in message
