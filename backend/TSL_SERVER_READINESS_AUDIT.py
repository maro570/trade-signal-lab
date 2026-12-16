#!/usr/bin/env python3
"""Offline server readiness audit. No broker connection, no orders, no installs/downloads."""
from __future__ import annotations
import json, os, sys, time, shutil, traceback
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path("/app")
STATE = ROOT / "data" / "tsl-ml-runtime" / "engine-state"
REPORT = STATE / "server-readiness-audit.json"
MIN_HEADROOM_MB = int(os.getenv("TSL_AUDIT_MIN_HEADROOM_MB", "450"))

def now():
    return datetime.now(timezone.utc).isoformat()

def headroom():
    try:
        limit = Path("/sys/fs/cgroup/memory.max").read_text().strip()
        used = int(Path("/sys/fs/cgroup/memory.current").read_text().strip())
        if limit != "max":
            return max(0, (int(limit)-used)//(1024*1024))
    except Exception:
        pass
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1])//1024
    except Exception:
        pass
    return None

def save(obj):
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = REPORT.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    os.replace(tmp, REPORT)

def synthetic_candles(n=640):
    rows=[]
    base=1.08
    for i in range(n):
        close=base + i*0.000012 + 0.00018*__import__("math").sin(i/8)
        op=close-0.000025
        rows.append({"timestamp":1760000000+i*60,"open":op,"high":close+0.00009,
                     "low":op-0.00008,"close":close,"volume":100+i%17})
    return rows

def main():
    report={"started_utc":now(),"mode":"offline_synthetic_only","broker_connection_attempted":False,
            "broker_orders_sent":False,"live_trading_enabled":False,"checks":{},"engine_results":[],
            "report_path":str(REPORT)}
    try:
        from strategy_engine import evaluate_strategies, STRATEGIES
        from decision_fusion import fuse_research_decisions
        from eight_engine_runtime import run_eight_engine_ensemble, ENGINE_IDS
        candles=synthetic_candles()
        strategy=evaluate_strategies(candles,"1m")
        names={x["strategy"] for x in strategy["strategy_signals"]}
        report["checks"]["six_strategy_families"]={"pass":len(STRATEGIES)==6 and names==set(STRATEGIES),"count":len(names),"names":sorted(names)}
        if not report["checks"]["six_strategy_families"]["pass"]:
            raise RuntimeError("six_strategy_family_inventory_failed")
        approved=list(ENGINE_IDS)
        source={"instrument":"EURUSD","timeframe":"1m","candle_timestamp":int(candles[-1]["timestamp"]),
                "candle_count":512,"config_revision":0,"finished_at":now()}
        good={"engines_expected":len(approved),"engines_succeeded":len(approved),
              "minimum_active_engines":len(approved),"active_engine_ids":approved,
              "complete":True,"failures":[],
              "engines":[{"engine_id":x,"source":dict(source)} for x in approved],
              "source":source,"live_eligible":False,"execution":"research_only_no_orders_sent",
              "research_direction":"BUY"}
        aligned=fuse_research_decisions(good,{"direction":"BUY","market_regime":"trend","agreement_ratio":0.8,"score":5})
        blocked=fuse_research_decisions({**good,"complete":False}, {"direction":"BUY","market_regime":"trend"})
        report["checks"]["fusion_fail_closed"]={"pass":aligned["direction"]=="BUY" and blocked["direction"]=="WAIT","aligned":aligned["direction"],"incomplete":blocked["direction"]}
        if not report["checks"]["fusion_fail_closed"]["pass"]:
            raise RuntimeError("fusion_fail_closed_test_failed")
        available=headroom()
        report["memory_headroom_mb"]=available
        if available is not None and available < MIN_HEADROOM_MB:
            report["status"]="BLOCKED_LOW_MEMORY"
            report["error"]="memory_headroom_below_safe_threshold"
            save(report)
            print(json.dumps(report,ensure_ascii=False))
            return 4
        report["checks"]["eight_engine_inference"]={"started":True,"expected":len(ENGINE_IDS)}
        ensemble=run_eight_engine_ensemble(candles,"1m",prediction_length=3)
        report["engine_results"]=ensemble
        report["checks"]["eight_engine_inference"]={"pass":ensemble.get("complete") is True and ensemble.get("engines_succeeded")==len(ENGINE_IDS),
            "succeeded":ensemble.get("engines_succeeded"),"failures":ensemble.get("failures",[])}
        if not report["checks"]["eight_engine_inference"]["pass"]:
            report["status"]="INCOMPLETE"
        else:
            report["status"]="RESEARCH_PIPELINE_PASS_NOT_LIVE_READY"
        report["strategy_current"]={"direction":strategy["direction"],"regime":strategy["market_regime"],
            "agreement_ratio":strategy["agreement_ratio"]}
        report["fusion_current"]=fuse_research_decisions(ensemble,strategy)
        report["live_eligibility"]={"ready":False,"reason":"This offline audit does not validate market-data freshness, out-of-sample performance, costs, account risk limits, broker order execution or reconciliation."}
        report["finished_utc"]=now()
        save(report)
        print(json.dumps({"status":report["status"],"strategy_families":len(names),
            "engines_passed":ensemble.get("engines_succeeded"),"engines_expected":len(approved),
            "fusion":report["fusion_current"]["direction"],"live_ready":False,
            "broker_connection_attempted":False,"broker_orders_sent":False,"report":str(REPORT)},ensure_ascii=False))
        return 0 if report["status"]=="RESEARCH_PIPELINE_PASS_NOT_LIVE_READY" else 2
    except Exception as exc:
        report.update({"status":"ERROR","error":type(exc).__name__+": "+str(exc)[:1200],
                       "traceback":traceback.format_exc()[-5000:],"finished_utc":now()})
        save(report)
        print(json.dumps({"status":"ERROR","error":report["error"],"report":str(REPORT),
                          "broker_connection_attempted":False,"broker_orders_sent":False},ensure_ascii=False))
        return 3

if __name__=="__main__":
    raise SystemExit(main())
