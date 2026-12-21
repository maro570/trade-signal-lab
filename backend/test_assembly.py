"""The assembled system: every layer present, every absence named, nothing invented.

These tests are about the two things that make this package worth anything: that a missing
engine reports the missing piece instead of a forecast, and that a decision is stored with the
cost that was measured for it - with NULL and a reason when it was not measured. A test that
only checked the routes return 200 would leave both of those unverified.
"""
from __future__ import annotations

import json

import pytest

from assembly import engines, journal, meta, page, pipeline, risk


def test_registry_holds_every_approved_engine():
    ids = [entry["engine_id"] for entry in engines.ENGINE_SLOTS]
    assert len(ids) == 9
    assert len(set(ids)) == len(ids)
    assert "chronos_3_mini" in ids
    for expected in ("chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini",
                     "toto_2_22m", "toto_2_4m", "tirex", "flowstate_r1"):
        assert expected in ids
    assert engines.slot("tirex")["license"] == "NX-AI Community License"


def test_unknown_engine_is_refused_by_name():
    with pytest.raises(ValueError) as excinfo:
        engines.slot("sundial_base_128m")
    assert "unknown_engine_id" in str(excinfo.value)


def test_probe_names_the_missing_piece_and_never_claims_a_forecast(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_APP_ROOT", str(tmp_path / "app"))
    state = engines.probe(engines.slot("chronos_bolt_tiny"), headroom_mb=4096)
    assert state["status"] == "unavailable"
    assert any(item.startswith("model_venv:") for item in state["missing"])
    assert any(item.startswith("model_checkpoint:") for item in state["missing"])
    assert state["execution"] == "research_only_no_orders_sent"


def test_probe_reports_memory_shortage_separately(monkeypatch, tmp_path):
    root = tmp_path / "app"
    env = root / "data" / "tsl-ml-runtime" / "model-envs" / "chronos" / "bin"
    env.mkdir(parents=True)
    (env / "python").write_text("", encoding="utf-8")
    checkpoint = root / "data" / "models" / "chronos-bolt-tiny"
    checkpoint.mkdir(parents=True)
    (checkpoint / "model.safetensors").write_text("weights", encoding="utf-8")
    (checkpoint / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("TSL_APP_ROOT", str(root))
    enough = engines.probe(engines.slot("chronos_bolt_tiny"), headroom_mb=4096)
    assert enough["status"] == "available"
    tight = engines.probe(engines.slot("chronos_bolt_tiny"), headroom_mb=200)
    assert tight["status"] == "unavailable"
    assert any(item.startswith("memory:") for item in tight["missing"])


def test_run_panel_records_the_engines_it_could_not_run(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_APP_ROOT", str(tmp_path / "app"))
    candles = pipeline.synthetic_candles("EURUSD", "1h", count=520)
    panel = engines.run_panel(candles, "1h")
    assert panel["requested"] == 9
    assert panel["running"] == 0
    assert panel["unavailable"] == 9
    assert all(row["status"] == "unavailable" for row in panel["results"])


def test_journal_keeps_an_unmeasured_cost_as_null(tmp_path):
    target = tmp_path / "j.sqlite3"
    cycle = journal.start_cycle("synthetic", target=target)
    journal.record_decision(
        cycle_id=cycle, instrument="EURUSD", timeframe="1h", direction="WAIT",
        entry=1.1, atr_pct=0.12, stop_pct=0.24,
        cost={"cost_pct": None, "basis": "unobserved", "source": "unmeasured"},
        risk={"allowed": False, "blocked": ["no_direction"], "gates": {}},
        sizing={"units": None, "notional": None}, votes={}, engines={},
        data_source="synthetic", target=target)
    journal.finish_cycle(cycle, pairs=1, decisions=1, target=target)
    summary = journal.summary(target=target)
    assert summary["decisions"] == 1
    assert summary["unmeasured_cost"] == 1
    assert summary["mean_cost_pct"] is None
    assert summary["cycles"] == 1


def test_cost_store_round_trip(tmp_path):
    target = tmp_path / "j.sqlite3"
    journal.record_cost("EURUSD", "1h", 0.012, "feed_recorder", target=target)
    stored = journal.latest_cost("EURUSD", target=target)
    assert stored is not None
    assert stored["spread_pct"] == pytest.approx(0.012)
    assert journal.latest_cost("GBPUSD", target=target) is None


def test_stop_floor_refuses_a_stop_inside_the_cost():
    verdict = risk.assess("BUY", pipeline.synthetic_candles("EURUSD", "1h", count=200),
                          entry=1.10, atr_pct=0.01, equity=500, spread_pct=0.004)
    assert verdict["stop_pct"] == pytest.approx(0.02)
    assert verdict["gates"]["stop_distance_floor"]["blocked"] is True
    assert verdict["allowed"] is False
    assert "stop_distance_floor" in verdict["blocked"]


def test_stop_floor_abstains_when_cost_is_unmeasured():
    verdict = risk.assess("BUY", pipeline.synthetic_candles("EURUSD", "1h", count=200),
                          entry=1.10, atr_pct=0.5, equity=500, spread_pct=None)
    gate = verdict["gates"]["stop_distance_floor"]
    assert gate["measured"] is False
    assert gate["blocked"] is False
    assert verdict["cost_basis"] == "unobserved"
    assert verdict["cost_pct"] is None


def test_sizing_shrinks_when_volatility_rises():
    calm = risk.volatility_size(500, 0.5, 1.10, 0.20)
    wild = risk.volatility_size(500, 0.5, 1.10, 2.00)
    assert calm["units"] > wild["units"]
    assert calm["risk_amount"] == pytest.approx(wild["risk_amount"])
    assert calm["risk_amount"] == pytest.approx(2.5)


def test_sizing_refuses_to_invent_lots():
    empty = risk.volatility_size(None, 0.5, 1.10, 0.2)
    assert empty["units"] is None
    assert empty["reason"] == "sizing_inputs_unmeasured"


def test_strategy_layer_is_back_with_six_families():
    import strategy_engine
    result = strategy_engine.evaluate_strategies(
        pipeline.synthetic_candles("EURUSD", "1h", count=300), "1h", market="forex")
    assert set(result["family_votes"]) == set(strategy_engine.STRATEGY_FAMILY_BY_KEY.values())
    assert len(result["family_votes"]) == 6
    assert result["execution"] == "research_only"
    assert result["direction"] in {"BUY", "SELL", "WAIT"}


def test_one_cycle_records_a_decision_with_its_source(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    result = pipeline.run_cycle("EURUSD", "1h", equity=500)
    assert result["data_source"] == "synthetic"
    assert result["decision_id"]
    assert result["execution"] == "analysis_only_no_orders_sent"
    assert result["combined"]["direction"] in {"BUY", "SELL", "WAIT"}
    stored = journal.recent_decisions(1)
    assert stored[0]["instrument"] == "EURUSD"
    assert stored[0]["data_source"] == "synthetic"
    assert "no result from it is evidence" in stored[0]["note"]


def test_a_system_cycle_writes_the_cycle_and_its_decisions(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    result = pipeline.run_system_cycle(pairs=(("EURUSD", "1h"), ("GBPUSD", "1h")),
                                       record_synthetic=True)
    assert result["targets"] == 2
    assert result["decisions"] == 2
    summary = journal.summary()
    assert summary["decisions"] == 2
    assert summary["cycles"] == 1
    assert summary["last_cycle_finished"] is not None


def test_the_universe_walks_every_open_symbol_and_skips_shut_ones(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TSL_SYSTEM_BTC_SEED", "0")
    from datetime import datetime, timezone
    saturday = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    plan = pipeline.universe.plan(moment=saturday)
    assert plan["count"] == len(pipeline.universe.STATIC_UNIVERSE)
    assert "BTCUSD" in plan["open"]
    assert "EURUSD" not in plan["open"]
    result = pipeline.run_system_cycle(frames=("1h",), moment=saturday, budget_seconds=60)
    assert result["universe"]["open_count"] == len(pipeline.universe.CRYPTO)
    assert result["no_data"] > 0
    assert result["decisions"] == 0
    assert result["execution"] == "analysis_only_no_orders_sent"


def test_overview_states_every_layer_and_the_honest_line(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    data = pipeline.overview()
    assert data["engines"]["count"] == 9
    assert data["strategies"]["families"] == 6
    assert data["risk_layer"]["gates"] == 5
    assert data["risk_layer"]["stop_floor_k"] == 8
    assert data["execution"] == "analysis_only_no_orders_sent"
    assert data["honest"] == pipeline.HONEST_LINE
    assert data["journal"]["decisions"] == 0


def test_page_carries_the_payload_and_the_honest_line(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    html = page.render(pipeline.overview())
    assert "render(" in html
    assert "system/overview" in html
    assert pipeline.HONEST_LINE in html
    assert "تحليل فقط" in html


def test_panel_results_survive_json(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TSL_APP_ROOT", str(tmp_path / "app"))
    result = pipeline.run_cycle("EURUSD", "1h", run_engines=True)
    json.dumps(result, default=str)
    assert result["engines"]["requested"] == 9
    assert result["votes"]["engines"]["direction"] == "WAIT"


def test_the_screen_is_public_and_the_journal_is_not(monkeypatch, tmp_path):
    """The one screen opens on his phone; the journal and the cycle stay behind the token."""
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TSL_REQUIRE_AUTH", "true")
    monkeypatch.setenv("TSL_API_TOKEN", "t" * 40)
    client = TestClient(main.app)
    assert client.get("/system").status_code == 200
    assert client.get("/system/overview").status_code == 200
    assert client.get("/system/journal").status_code == 401
    assert client.get("/health").status_code == 200


def test_the_public_payload_carries_no_paths_and_no_pnl(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TSL_SYSTEM_BTC_SEED", "0")
    public = pipeline.overview(public=True)
    blob = json.dumps(public, default=str)
    assert "/app" not in blob
    assert '"/app' not in blob
    assert "sqlite3" not in blob
    assert "system_journal" not in blob
    assert public["engines"]["count"] == 9
    assert public["universe"]["count"] > 0
    full = pipeline.overview(public=False)
    assert "checkpoint" in json.dumps(full["engines"], default=str)


def _panel(rows):
    return {"results": rows}


def _run(engine_id, move):
    return {"engine_id": engine_id, "status": "running", "return_pct": move,
            "last_close": 100.0, "forecast_close": [100.0 * (1 + move / 100)]}


def test_meta_engine_with_no_engine_says_so_and_stays_flat():
    out = meta.combine(_panel([]))
    assert out["available"] is False
    assert out["direction"] == "WAIT"
    assert out["reason"] == "no_engine_was_asked"
    assert out["caveat"] == meta.CAVEAT


def test_meta_engine_works_with_one_engine_loaded():
    out = meta.combine(_panel([_run("chronos_bolt_tiny", 0.4)]))
    assert out["available"] is True
    assert out["direction"] == "BUY"
    assert out["engines_used"] == ["chronos_bolt_tiny"]
    assert out["contributions"][0]["weight"] == 1.0
    assert out["basis"] == "equal_weight"


def test_meta_engine_weights_by_measured_skill():
    skill = {"a": {"samples": 10, "mae": 0.1}, "b": {"samples": 10, "mae": 0.2}}
    out = meta.combine(_panel([_run("a", 1.0), _run("b", 1.0)]), skill)
    weights = {item["engine_id"]: item["weight"] for item in out["contributions"]}
    assert out["basis"] == "measured_skill"
    assert weights["a"] == pytest.approx(2 / 3, rel=1e-3)
    assert weights["b"] == pytest.approx(1 / 3, rel=1e-3)


def test_meta_engine_gives_an_unmeasured_engine_the_average_weight():
    skill = {"a": {"samples": 10, "mae": 0.1}}
    out = meta.combine(_panel([_run("a", 1.0), _run("b", 1.0)]), skill)
    weights = {item["engine_id"]: item["weight"] for item in out["contributions"]}
    assert weights["b"] == pytest.approx(weights["a"])
    assert out["engines_measured"] == ["a"]


def test_meta_engine_drops_unavailable_engines_and_names_them():
    out = meta.combine(_panel([
        _run("a", 0.5),
        {"engine_id": "b", "status": "unavailable", "missing": ["model_venv:/x"]},
        {"engine_id": "c", "status": "failed", "detail": "RuntimeError: boom"},
    ]))
    assert out["engines_used"] == ["a"]
    dropped = {row["engine_id"]: row["reason"] for row in out["dropped"]}
    assert "model_venv:/x" in dropped["b"]
    assert "boom" in dropped["c"]


def test_meta_engine_refuses_a_blend_that_disagrees_with_itself():
    out = meta.combine(_panel([_run("a", 2.0), _run("b", -2.0)]))
    assert out["direction"] == "WAIT"
    assert out["reason"] in {"blend_disagrees_with_itself", "expected_move_inside_deadband"}


def test_meta_engine_refuses_a_move_inside_the_deadband():
    out = meta.combine(_panel([_run("a", 0.002)]))
    assert out["direction"] == "WAIT"
    assert out["reason"] == "expected_move_inside_deadband"


def test_forecasts_are_recorded_and_resolve_into_skill(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    journal.record_forecasts("dec1", "EURUSD", "1h", [_run("a", 0.5)], bar_timestamp=1_000)
    assert journal.skill_map() == {}
    # The bar the forecast was made on is not a resolution: that close is what it was made from.
    same_bar = journal.resolve_forecasts("EURUSD", "1h", 100.0, bar_timestamp=1_000)
    assert same_bar["resolved"] == 0
    out = journal.resolve_forecasts("EURUSD", "1h", 100.5, bar_timestamp=2_000)
    assert out["resolved"] == 1
    skill = journal.skill_map()
    assert skill["a"]["samples"] == 1
    assert skill["a"]["direction_accuracy"] == 1.0
    again = journal.resolve_forecasts("EURUSD", "1h", 101.0, bar_timestamp=3_000)
    assert again["resolved"] == 0


def test_a_cycle_with_one_engine_records_the_combined_number(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TSL_APP_ROOT", str(tmp_path / "app"))
    panel = {"results": [_run("chronos_bolt_tiny", 0.6)]}
    monkeypatch.setattr(pipeline.engine_layer, "run_panel", lambda *a, **k: panel)
    result = pipeline.run_cycle("EURUSD", "1h", run_engines=True)
    assert result["meta"]["available"] is True
    assert result["votes"]["engines"]["direction"] == result["meta"]["direction"]
    stored = journal.last_meta()
    assert stored is not None
    assert stored["engines_used"] == ["chronos_bolt_tiny"]


def test_the_public_payload_includes_the_combined_engine(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TSL_SYSTEM_BTC_SEED", "0")
    public = pipeline.overview(public=True)
    assert "meta_engine" in public
    assert public["meta_engine"]["engines_total"] == 9
    assert public["meta_engine"]["caveat"] == meta.CAVEAT
    assert "skill" not in public["meta_engine"]


def test_a_forecast_resolved_on_a_later_bar_records_the_real_move(tmp_path, monkeypatch):
    """The realized return must be the move after the forecast, never zero by construction.

    Every resolved pair carried realized_return_pct = 0, so baseline_mae was 0 for every engine
    and the skill gate could not score anything. A forecast on one bar resolved against a later
    bar has to record the move between them.
    """
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    panel = [{"engine_id": "e1", "status": "running", "last_close": 100.0,
              "forecast_close": [101.0], "return_pct": 1.0}]
    journal.record_forecasts("d1", "EURUSD", "1h", panel, bar_timestamp=1000)
    assert journal.resolve_forecasts("EURUSD", "1h", 110.0, bar_timestamp=2000)["resolved"] == 1
    pairs = journal.resolved_pairs("EURUSD", "1h")
    assert pairs and pairs[0]["realized_return_pct"] == pytest.approx(10.0)


def test_a_forecast_is_not_resolved_against_its_own_bar(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    panel = [{"engine_id": "e1", "status": "running", "last_close": 100.0,
              "forecast_close": [101.0], "return_pct": 1.0}]
    journal.record_forecasts("d1", "EURUSD", "1h", panel, bar_timestamp=1000)
    assert journal.resolve_forecasts("EURUSD", "1h", 100.0, bar_timestamp=1000)["resolved"] == 0
    assert journal.resolved_pairs("EURUSD", "1h") == []
