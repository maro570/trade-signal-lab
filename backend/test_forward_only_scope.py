from pathlib import Path

from fastapi.testclient import TestClient
import main


def test_historical_backtest_and_optimizer_routes_are_not_exposed():
    paths = TestClient(main.app).get("/openapi.json").json()["paths"]
    retired = {
        "/research/backtest",
        "/research/walk-forward",
        "/research/optuna-tune",
        "/research/forecast-evaluation",
        "/research/forecast-oos-validation",
        "/research/signal-robustness",
    }
    assert retired.isdisjoint(paths)


def test_historical_optimizer_modules_and_dependency_manifest_are_absent():
    backend = Path(__file__).resolve().parent
    assert not (backend / "TSL_HISTORICAL_ENGINE_OPTIMIZER.py").exists()
    assert not (backend / "ml_research.py").exists()
    assert not (backend / "requirements-ml-optuna.txt").exists()
