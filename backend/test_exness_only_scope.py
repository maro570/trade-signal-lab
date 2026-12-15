def test_legacy_mt5_monitor_route_is_removed():
    import main

    assert "/monitor/analyze" not in main.app.openapi()["paths"]


def test_live_auto_requires_explicit_eight_engine_readiness(monkeypatch):
    import main

    monkeypatch.delenv("LIVE_AUTO_ENGINE_ENSEMBLE_READY", raising=False)
    monkeypatch.setenv("LIVE_TRADING_DEMO_ENABLED", "true")
    assert "Eight-engine live execution readiness is blocked for demo" in main._auto_live_flags("demo")

