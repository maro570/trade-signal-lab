import time
from types import SimpleNamespace

import auto_live
import main


def _candles_with_latest_open(timeframe_seconds=60):
    now = int(time.time())
    rows = []
    first = now - 30 - 512 * timeframe_seconds
    for index in range(513):
        close = 1.1 + index * 0.000001
        rows.append(SimpleNamespace(
            timestamp=first + index * timeframe_seconds,
            open=close - 0.00001,
            high=close + 0.00002,
            low=close - 0.00002,
            close=close,
            volume=100.0,
        ))
    return rows


def _complete_engine_report(direction="BUY"):
    from eight_engine_runtime import ENGINE_IDS
    return {
        "engines_expected": 8,
        "engines_succeeded": 8,
        "complete": True,
        "engines": [{"engine_id": engine_id} for engine_id in ENGINE_IDS],
        "failures": [],
        "research_direction": direction,
        "live_eligible": False,
        "execution": "research_only_no_orders_sent",
    }


def test_auto_cycle_integrates_eight_engines_and_six_strategies_without_orders(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "research-cycle.db"))
    monkeypatch.setattr(main, "_auto_live_flags", lambda mode: (_ for _ in ()).throw(AssertionError("research mode must not consult live-order readiness")))
    monkeypatch.setattr(
        main.ExnessReadOnlyClient,
        "from_profile",
        classmethod(lambda cls, mode: object()),
    )
    candles = _candles_with_latest_open()
    monkeypatch.setattr(
        main, "_auto_live_candles",
        lambda client, instrument, timeframe, count: candles,
    )

    import eight_engine_runtime
    import strategy_engine

    monkeypatch.setattr(
        eight_engine_runtime, "run_eight_engine_ensemble",
        lambda rows, timeframe, prediction_length=3: _complete_engine_report("BUY"),
    )
    monkeypatch.setattr(
        strategy_engine, "evaluate_strategies",
        lambda rows, timeframe: {
            "direction": "BUY", "market_regime": "trend",
            "agreement_ratio": 0.8, "score": 5,
            "score_interpretation": "rule_confluence_points_not_probability",
        },
    )
    auto_live.set_state(
        armed="1", research_only="1", account_mode="demo", instrument="EURUSD", timeframe="1m",
        last_candle_ts="0", pending_candidate="", orders_sent="0",
    )

    result = main._auto_live_cycle()
    state = auto_live.get_state()

    assert result["decision"] == "RESEARCH_ONLY"
    assert result["consensus"]["direction"] == "BUY"
    assert result["execution"] == "research_only_no_orders_sent"
    assert result["candidate_created"] is False
    assert result["orders_sent"] is False
    assert state["pending_candidate"] == ""
    assert state["orders_sent"] == "0"
    assert int(state["last_candle_ts"]) == candles[-2].timestamp


def test_auto_cycle_waits_on_incomplete_engine_batch_and_creates_no_candidate(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "incomplete-cycle.db"))
    monkeypatch.setattr(main, "_auto_live_flags", lambda mode: None)
    monkeypatch.setattr(
        main.ExnessReadOnlyClient,
        "from_profile",
        classmethod(lambda cls, mode: object()),
    )
    candles = _candles_with_latest_open()
    monkeypatch.setattr(
        main, "_auto_live_candles",
        lambda client, instrument, timeframe, count: candles,
    )

    import eight_engine_runtime
    import strategy_engine

    broken = _complete_engine_report("BUY")
    broken.update({"complete": False, "engines_succeeded": 7,
                   "engines": broken["engines"][:-1],
                   "failures": [{"engine_id": "sundial_base_128m"}]})
    monkeypatch.setattr(
        eight_engine_runtime, "run_eight_engine_ensemble",
        lambda rows, timeframe, prediction_length=3: broken,
    )
    monkeypatch.setattr(
        strategy_engine, "evaluate_strategies",
        lambda rows, timeframe: {
            "direction": "BUY", "market_regime": "trend",
            "agreement_ratio": 0.8, "score": 5,
        },
    )
    auto_live.set_state(
        armed="1", account_mode="demo", instrument="EURUSD", timeframe="1m",
        last_candle_ts="0", pending_candidate="", orders_sent="0",
    )

    result = main._auto_live_cycle()
    state = auto_live.get_state()

    assert result["decision"] == "WAIT"
    assert result["consensus"]["direction"] == "WAIT"
    assert result["consensus"]["live_eligible"] is False
    assert result["candidate_created"] is False
    assert result["orders_sent"] is False
    assert state["pending_candidate"] == ""
    assert state["orders_sent"] == "0"


def test_research_start_route_only_arms_read_only_mode_without_broker_connection(
    tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "research-start.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "r" * 40)
    monkeypatch.setattr(
        main, "exness_profile_status",
        lambda: {"demo": {"configured": True}, "real": {"configured": False}},
    )
    monkeypatch.setattr(
        main.ExnessReadOnlyClient,
        "from_profile",
        classmethod(lambda cls, mode: (_ for _ in ()).throw(
            AssertionError("research start must not connect to Exness")
        )),
    )

    response = TestClient(main.app).post(
        "/exness/live/auto/research/start",
        headers={"X-Admin-Token": "r" * 40},
        json={"account_mode": "demo", "instrument": "EURUSD", "timeframe": "1m"},
    )

    assert response.status_code == 200
    assert response.json()["armed"] is True
    assert response.json()["research_only"] is True
    assert response.json()["demo_auto_allowed"] is False
    state = auto_live.get_state()
    assert state["research_only"] == "1"
    assert state["pending_candidate"] == ""
    assert state["orders_sent"] == "0"


def test_low_memory_blocks_before_exness_read_only_request(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "low-memory-cycle.db"))
    monkeypatch.setattr(
        main, "_auto_live_flags",
        lambda mode: (_ for _ in ()).throw(AssertionError("research-only mode must bypass live gate")),
    )
    import eight_engine_runtime
    monkeypatch.setattr(eight_engine_runtime, "memory_headroom_mb", lambda: 139)
    monkeypatch.setattr(
        main.ExnessReadOnlyClient,
        "from_profile",
        classmethod(lambda cls, mode: (_ for _ in ()).throw(
            AssertionError("must not contact Exness when memory is below threshold")
        )),
    )
    auto_live.set_state(
        armed="1", research_only="1", account_mode="demo", instrument="EURUSD",
        timeframe="1m", last_candle_ts="0", pending_candidate="", orders_sent="0",
    )

    result = main._auto_live_cycle()

    assert result["decision"] == "WAIT"
    assert "memory_headroom_low:139MB" in result["reason"]
    assert auto_live.get_state()["orders_sent"] == "0"
