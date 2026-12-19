from pathlib import Path

from fastapi.testclient import TestClient
import main


def test_historical_backtest_and_optimizer_routes_are_not_exposed():
    paths = TestClient(main.app).get("/openapi.json").json()["paths"]
    retired = {
        "/research/backtest",
        "/research/optuna-tune",
        "/research/forecast-evaluation",
        "/research/forecast-oos-validation",
        "/research/signal-robustness",
    }
    assert retired.isdisjoint(paths)


def test_historical_optimizer_modules_and_dependency_manifest_are_absent():
    backend = Path(__file__).resolve().parent
    retired = (
        "TSL_HISTORICAL_ENGINE_OPTIMIZER.py",
        "TSL_AUDIT_NINE_ENGINES_READONLY.py",
        "TSL_READONLY_AUDIT.py",
        "TSL_TEST_EIGHT_ENGINES.py",
        "TSL_BLITZ_ENGINE_ONE_SHOT.py",
        "ml_research.py",
        "requirements-ml-optuna.txt",
    )
    assert all(not (backend / name).exists() for name in retired)
    # Retired with the eight-engine layer on 2026-12-20: the single engine has no
    # batch preparation script and no readiness audit of its own.
    assert not (backend / "TSL_PREPARE_EIGHT_ENGINES.py").exists()
    assert not (backend / "TSL_SERVER_READINESS_AUDIT.py").exists()
