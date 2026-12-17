"""The approved engine inventory must be the same number everywhere it is claimed.

The ensemble ran eight engines until sundial_base_128m was excluded on 16 December
2026, and it went back to eight when FlowState joined. This test is the guard
against the number drifting apart again: every module that owns an inventory must
agree with the engine configuration store, and no shipped text may claim a count
that differs from the approved one.
"""
import pathlib
import re

import central_ai_controller
import decision_fusion
import eight_engine_runtime
import engine_config_store
import engine_weight_learning
import forecast_monitor
import model_registry
import model_runtime_diagnostics
from engine_capacity import CAPACITY_ENGINE_IDS

REPO = pathlib.Path(__file__).resolve().parents[1]
# Stated explicitly so adding or removing an engine is a deliberate edit here too.
EXPECTED_APPROVED_COUNT = 8

# Historical identifiers that legitimately keep the word eight: module names, the
# stored journal key, the on-disk report names and the published route paths.
LEGACY_IDENTIFIERS = (
    "eight_engine_runtime",
    "eight_engine_worker",
    "eight_engine_ensemble",
    "eight_engine_direction_not_actionable",
    "eight_engine_batch_incomplete_or_invalid_inventory",
    "eight_engine_",
    "/research/eight-engine-",
    "eight-engine-complete-v1",
    "eight-engine-readiness",
    "eight-engine-manifest",
)

# engines_succeeded and engine_count are live payload values (a run can report
# fewer than the approved count), so the static scan only looks at stated counts.
NUMERIC_CLAIMS = (
    r"\b(\d+)\s*-\s*engine",
    r"\b(\d+)\s+engines?\b",
    r"(\d+)\s*محرك",
    r'"engines_expected":\s*(\d+)',
    r"engineCount\s*==\s*(\d+)",
)

WORD_CLAIMS = (
    ("ثماني", 8),
    ("سبع", 7),
)


def test_every_inventory_module_agrees_on_the_approved_engines():
    approved = set(engine_config_store.ENGINE_IDS)
    assert len(approved) == EXPECTED_APPROVED_COUNT
    assert "sundial_base_128m" not in approved
    assert set(eight_engine_runtime.ENGINE_IDS) == approved
    assert set(eight_engine_runtime.ENGINE_PEAK_RSS_MB) == approved
    assert set(decision_fusion.APPROVED_ENGINE_IDS) == approved
    assert {row["id"] for row in model_registry.ACTIVE_EIGHT_ENGINES} == approved
    assert {row[0] for row in model_runtime_diagnostics.ACTIVE_EIGHT_ENGINE_ARTIFACTS} == approved
    assert set(engine_weight_learning.ENGINE_IDS) == approved
    assert set(forecast_monitor.APPROVED_ENGINE_IDS) == approved
    assert len(eight_engine_runtime.ENGINE_IDS) == EXPECTED_APPROVED_COUNT
    # The catalogue still holds every approved engine; the execution order holds the
    # subset this container can run. test_engine_capacity_set owns that decision.
    assert set(eight_engine_runtime.ensemble_execution_order()) <= set(eight_engine_runtime.ENGINE_IDS)


def test_shipped_text_never_claims_a_count_other_than_the_approved_one():
    offenders = []
    paths = [path for path in sorted((REPO / "backend").glob("*.py"))
             if not path.name.startswith("test_")]
    paths += sorted((REPO / "android").rglob("*.kt"))
    paths.append(REPO / "README.md")
    for path in paths:
        text = path.read_text(encoding="utf-8")
        for identifier in LEGACY_IDENTIFIERS:
            text = text.replace(identifier, "")
        for pattern in NUMERIC_CLAIMS:
            for match in re.finditer(pattern, text, flags=re.IGNORECASE):
                claimed = int(match.group(1))
                # A single-engine Demo report legitimately says one; every other
                # stated count must be the approved inventory.
                if claimed not in (1, EXPECTED_APPROVED_COUNT):
                    line = text[:match.start()].count("\n") + 1
                    offenders.append("%s:%d: %r claims %d"
                                     % (path.relative_to(REPO), line, match.group(0), claimed))
        for word, count in WORD_CLAIMS:
            for match in re.finditer(word, text):
                if count != EXPECTED_APPROVED_COUNT:
                    line = text[:match.start()].count("\n") + 1
                    offenders.append("%s:%d: %r means %d"
                                     % (path.relative_to(REPO), line, word, count))
    assert offenders == [], offenders


def test_android_settings_screen_lists_exactly_the_approved_engines():
    source = (REPO / "android/app/src/main/java/com/example/tradesignallab"
              / "StrategyEngineControlCenter.kt").read_text(encoding="utf-8")
    assert "sundial_base_128m" not in source
    for engine_id in engine_config_store.ENGINE_IDS:
        assert engine_id in source


def test_incomplete_ensemble_payloads_carry_the_approved_engine_count(tmp_path, monkeypatch):
    import strategy_engine
    import strategy_forward_monitor

    monkeypatch.setenv("TSL_ENGINE_CONFIG_DB_PATH", str(tmp_path / "engines.sqlite3"))
    monkeypatch.setenv("TSL_STRATEGY_CONFIG_DB_PATH", str(tmp_path / "strategies.sqlite3"))
    monkeypatch.setattr(eight_engine_runtime, "run_eight_engine_ensemble", lambda *args, **kwargs: {
        "complete": False, "engines_expected": EXPECTED_APPROVED_COUNT,
        "engines_succeeded": EXPECTED_APPROVED_COUNT - 1, "engines": [],
        "failures": [{"engine_id": "tirex", "error": "test_failure"}],
        "research_direction": "WAIT",
    })
    monkeypatch.setattr(strategy_engine, "evaluate_strategies", lambda *args, **kwargs: {
        "direction": "WAIT", "market_regime": "unknown", "agreement_ratio": 0.0,
        "score": 0, "strategy_signals": [],
    })
    monkeypatch.setattr(strategy_forward_monitor, "record_and_resolve",
                        lambda **kwargs: {"recorded": 0})
    candles = [{"timestamp": 1_700_000_000 + index * 300, "open": 1.1, "high": 1.101,
                "low": 1.099, "close": 1.1, "volume": 1.0} for index in range(512)]

    body = central_ai_controller.run_research_analysis(
        symbol="EURUSD", timeframe="5m", candles=candles, account_mode="demo")

    assert body["consensus"]["direction"] == "WAIT"
    assert body["consensus"]["engines_expected"] == len(CAPACITY_ENGINE_IDS)
    assert body["forward_calibration_journal"]["engines_expected"] == len(CAPACITY_ENGINE_IDS)
    assert body["forward_calibration_journal"]["reason"] == "incomplete_eight_engine_ensemble"
