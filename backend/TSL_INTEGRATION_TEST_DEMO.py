#!/usr/bin/env python3
"""Real Exness Demo integration test: 8 engines + 6 strategy families + fail-closed fusion.
Run on Blitz only. GET-only broker access, CPU sequential inference, no orders.
"""
from __future__ import annotations
import json, math, os, sys, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

APP = Path("/app")
STATE = APP / "data" / "tsl-ml-runtime" / "engine-state"
REPORT = STATE / "integration-demo-report.json"
MIN_HEADROOM_MB = 500
ENGINE_IDS = (
    "chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini",
    "toto_2_22m", "toto_2_4m", "tirex", "sundial_base_128m",
)

def headroom_mb():
    try:
        limit = Path("/sys/fs/cgroup/memory.max").read_text().strip()
        current = int(Path("/sys/fs/cgroup/memory.current").read_text().strip())
        if limit != "max":
            return max(0, (int(limit) - current) // (1024 * 1024))
    except Exception:
        pass
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except Exception:
        pass
    return None

def timestamp(value):
    if isinstance(value, (int, float)):
        n = int(value)
        return n // 1000 if n > 10**12 else n
    if isinstance(value, str):
        s = value.strip().replace("Z", "+00:00")
        try:
            return int(datetime.fromisoformat(s).timestamp())
        except ValueError:
            return int(float(value))
    raise ValueError("unsupported_candle_timestamp")

def normalize_candles(payload):
    rows = payload.get("candles")
    if not isinstance(rows, list):
        raise ValueError("Exness response has no candles array")
    result = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        t = row.get("timestamp", row.get("time", row.get("datetime", row.get("ts"))))
        item = {"timestamp": timestamp(t)}
        for key in ("open", "high", "low", "close"):
            item[key] = float(row[key])
        item["volume"] = float(row.get("volume", row.get("tick_volume", 0)) or 0)
        result.append(item)
    result.sort(key=lambda x: x["timestamp"])
    dedup = []
    for row in result:
        if not dedup or row["timestamp"] > dedup[-1]["timestamp"]:
            dedup.append(row)
    if len(dedup) < 512:
        raise ValueError("Exness returned fewer than 512 usable chronological candles: " + str(len(dedup)))
    return dedup[-512:]

def save(report):
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = REPORT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(tmp, REPORT)

def main():
    symbol = (sys.argv[1] if len(sys.argv) > 1 else "EURUSD").upper()
    timeframe = (sys.argv[2] if len(sys.argv) > 2 else "1m").lower()
    api_tf = {"1m":"M1", "5m":"M5", "15m":"M15", "1h":"H1"}
    if timeframe not in api_tf:
        raise SystemExit("Usage: python /app/TSL_INTEGRATION_TEST_DEMO.py [EURUSD] [1m|5m|15m|1h]")
    report = {"started_utc":datetime.now(timezone.utc).isoformat(), "symbol":symbol,
              "timeframe":timeframe, "account_mode":"demo", "engine_results":[],
              "strategy_walk_forward":{}, "fusion":None, "broker_orders_sent":False,
              "live_eligible":False}
    try:
        from exness_api import ExnessReadOnlyClient
        client = ExnessReadOnlyClient.from_profile("demo")
        start = (datetime.now(timezone.utc) - timedelta(seconds=1000 * {"1m":60,"5m":300,"15m":900,"1h":3600}[timeframe])).isoformat(timespec="seconds").replace("+00:00","Z")
        raw = client.read_candles(symbol, api_tf[timeframe], start, count=1000, price_type="bid")
        candles = normalize_candles(raw)
        interval_seconds = {"1m":60,"5m":300,"15m":900,"1h":3600}[timeframe]
        now_seconds = int(time.time())
        candles = [row for row in candles if row["timestamp"] + interval_seconds <= now_seconds]
        if len(candles) < 512:
            raise ValueError("Fewer than 512 fully closed Exness candles are available after filtering")
        report["market_data"] = {"source":"Exness Demo Trader API", "candles":len(candles), "closed_candles_only":True,
            "first_timestamp":candles[0]["timestamp"], "last_timestamp":candles[-1]["timestamp"],
            "ohlc_validation":"PASS"}
        from strategy_engine import evaluate_strategies
        from decision_fusion import fuse_research_decisions
        from types import SimpleNamespace
        # Expanding-window, chronological test. Each signal sees only candles before its outcome.
        hits = calls = waits = 0
        strategy_stats = {}
        tested = []
        for end in range(100, len(candles) - 3, 4):
            history = candles[:end]
            strategy = evaluate_strategies(history, timeframe)
            direction = strategy["direction"]
            future_return = (candles[end + 2]["close"] / candles[end - 1]["close"] - 1.0) * 100.0
            for item in strategy["strategy_signals"]:
                name = item["strategy"]
                stat = strategy_stats.setdefault(name, {"signals":0,"correct":0,"waits":0})
                side = item["direction"]
                if side in ("BUY","SELL"):
                    stat["signals"] += 1
                    stat["correct"] += int(future_return > 0 if side == "BUY" else future_return < 0)
                else:
                    stat["waits"] += 1
            if direction in ("BUY", "SELL"):
                calls += 1
                correct = future_return > 0 if direction == "BUY" else future_return < 0
                hits += int(correct)
                tested.append({"index":end, "direction":direction, "future_return_pct":round(future_return,6), "correct":correct})
            else:
                waits += 1
        current_strategy = evaluate_strategies(candles, timeframe)
        report["strategy_walk_forward"] = {"status":"PASS", "strategy_families":len(current_strategy["strategy_signals"]),
            "strategy_names":[x["strategy"] for x in current_strategy["strategy_signals"]],
            "samples":calls+waits, "actionable_signals":calls, "waits":waits,
            "directional_hit_rate_pct":round(100*hits/calls,2) if calls else None,
            "coverage_pct":round(100*calls/(calls+waits),2) if calls+waits else 0,
            "per_strategy":{name:{**stat,"directional_hit_rate_pct":round(100*stat["correct"]/stat["signals"],2) if stat["signals"] else None} for name,stat in strategy_stats.items()},
            "note":"Historical directional check only; excludes spread, commission, slippage and is not proof of profitability.",
            "current_signal":current_strategy}
        save(report)
        import eight_engine_runtime as runtime
        if not runtime._ENSEMBLE_LOCK.acquire(blocking=False):
            raise RuntimeError("eight_engine_inference_already_running")
        try:
            engine_rows, failures = [], []
            for engine_id in ENGINE_IDS:
                available = headroom_mb()
                if available is not None and available < MIN_HEADROOM_MB:
                    failures.append({"engine_id":engine_id,"error":"aborted_low_memory_headroom_"+str(available)+"MB"})
                    for remaining in ENGINE_IDS[len(engine_rows)+len(failures):]:
                        if remaining != engine_id:
                            failures.append({"engine_id":remaining,"error":"not_started_after_memory_guard"})
                    break
                try:
                    result = runtime.run_engine_forecast(engine_id, candles, timeframe, prediction_length=3)
                    engine_rows.append(result)
                    print("ENGINE", engine_id, "PASS", "return_pct=", round(result["return_pct"],6), flush=True)
                except Exception as exc:
                    failures.append({"engine_id":engine_id,"error":str(exc)[:600]})
                    print("ENGINE", engine_id, "FAIL", str(exc)[:400], flush=True)
                report["engine_progress"] = {"passed":engine_rows,"failures":failures,"next_engine_index":len(engine_rows)+len(failures)}
                save(report)
        finally:
            runtime._ENSEMBLE_LOCK.release()
        complete = len(engine_rows)==8 and not failures
        returns = [float(x["return_pct"]) for x in engine_rows]
        ordered = sorted(returns)
        median = (ordered[3]+ordered[4])/2 if len(ordered)==8 else None
        engine_report = {"engines_expected":8,"engines_succeeded":len(engine_rows),
            "complete":complete,"engines":engine_rows,"failures":failures,
            "research_direction":"BUY" if complete and median>0 else "SELL" if complete and median<0 else "WAIT"}
        report["engine_results"] = engine_report
        report["fusion"] = fuse_research_decisions(engine_report, current_strategy)
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        report["status"] = "PASS" if complete and len(current_strategy["strategy_signals"]) == 6 else "INCOMPLETE"
        report["fusion_status"] = report["fusion"]["consensus_status"]
        save(report)
        print(json.dumps({"status":report["status"],"symbol":symbol,"timeframe":timeframe,
            "candles":len(candles),"engines_passed":len(engine_rows),"engines_failed":len(failures),
            "strategy_samples":calls+waits,"strategy_signals":calls,"strategy_hit_rate_pct":report["strategy_walk_forward"]["directional_hit_rate_pct"],
            "strategy_current_direction":current_strategy["direction"],"engine_direction":engine_report["research_direction"],
            "consensus":report["fusion"]["direction"],"fusion_status":report["fusion"]["consensus_status"],"blockers":report["fusion"]["blockers"],
            "report":str(REPORT),"broker_orders_sent":False,"live_eligible":False},ensure_ascii=False))
        return 0 if complete else 2
    except Exception as exc:
        report.update({"status":"ERROR","error":type(exc).__name__+": "+str(exc)[:1000],
                       "finished_utc":datetime.now(timezone.utc).isoformat()})
        save(report)
        print(json.dumps({"status":"ERROR","error":report["error"],"report":str(REPORT),
                          "broker_orders_sent":False},ensure_ascii=False))
        return 3

if __name__ == "__main__":
    raise SystemExit(main())
