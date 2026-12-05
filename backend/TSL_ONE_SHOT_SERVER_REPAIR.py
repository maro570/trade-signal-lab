#!/usr/bin/env python3
"""One-shot, non-destructive Trade Signal Lab server repair/audit.
No installs, downloads, broker requests, orders, credential output, or model inference.
"""
from __future__ import annotations
import compileall, importlib.util, json, os, sqlite3, sys, time, urllib.request
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent
DATA = Path(os.getenv("TSL_DATA_DIR", str(ROOT / "data"))).resolve()
REPORT_DIR = DATA / "tsl-ml-runtime" / "engine-state"
REPORT = REPORT_DIR / "one-shot-server-repair.json"
result = {
    "started_utc": datetime.now(timezone.utc).isoformat(),
    "root": str(ROOT), "data_dir": str(DATA),
    "broker_requests": 0, "orders_sent": 0, "live_trading_changed": False,
    "repairs": [], "checks": {}, "warnings": []
}

def save():
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = REPORT.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, REPORT)

def main():
    # 1) Compile project Python files without importing heavy ML models.
    excluded = {".git", ".venv", "venv", "__pycache__", "site-packages", "models"}
    py_files = [p for p in ROOT.rglob("*.py") if not any(x in excluded for x in p.parts)]
    failures = []
    for path in py_files:
        try:
            if not compileall.compile_file(str(path), quiet=1, force=False):
                failures.append(str(path.relative_to(ROOT)))
        except Exception as exc:
            failures.append(str(path.relative_to(ROOT)) + ":" + type(exc).__name__)
    result["checks"]["python_compile"] = {"files": len(py_files), "failed": failures, "pass": not failures}

    # 2) Check encrypted Exness profile status without printing secrets or contacting Exness.
    try:
        from exness_profiles import profile_status
        result["checks"]["exness_profiles"] = profile_status()
    except Exception as exc:
        result["checks"]["exness_profiles"] = {"error": type(exc).__name__}
        result["warnings"].append("Exness profile status could not be read; verify APP_CONFIG_TOKEN and durable profile file.")

    # 3) Repair only an EXPIRED market-data cooldown. An active broker rate-limit cooldown is preserved.
    try:
        import auto_live
        state = auto_live.get_state()
        until = int(state.get("market_data_cooldown_until", "0") or 0)
        now = int(time.time())
        if until and until <= now:
            auto_live.set_state(market_data_cooldown_until="0")
            result["repairs"].append("Cleared expired Exness market-data cooldown.")
            cooldown = {"state": "expired_cooldown_cleared"}
        elif until > now:
            cooldown = {"state": "active_cooldown_preserved", "retry_after_seconds": until - now}
            result["warnings"].append("Exness rate-limit cooldown is still active and was not bypassed.")
        else:
            cooldown = {"state": "not_active"}
        result["checks"]["market_data_cooldown"] = cooldown
    except Exception as exc:
        result["checks"]["market_data_cooldown"] = {"error": type(exc).__name__}

    # 4) SQLite read-only integrity checks; never alter or delete databases.
    db_results = []
    if DATA.exists():
        for path in list(DATA.rglob("*.sqlite3"))[:40] + list(DATA.rglob("*.db"))[:40]:
            try:
                uri = "file:" + str(path) + "?mode=ro"
                con = sqlite3.connect(uri, uri=True, timeout=3)
                try:
                    check = con.execute("PRAGMA quick_check").fetchone()[0]
                finally:
                    con.close()
                db_results.append({"file": str(path.relative_to(DATA)), "quick_check": check})
            except Exception as exc:
                db_results.append({"file": str(path.relative_to(DATA)), "error": type(exc).__name__})
    result["checks"]["sqlite"] = {
        "databases_checked": len(db_results), "results": db_results,
        "pass": all(x.get("quick_check") == "ok" for x in db_results)
    }

    # 5) Check the existing local llama.cpp health endpoint without restarting it.
    try:
        req = urllib.request.Request("http://127.0.0.1:8088/health", headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=2) as response:
            result["checks"]["local_ai"] = {"http_status": response.status, "pass": response.status == 200}
    except Exception as exc:
        result["checks"]["local_ai"] = {"pass": False, "error": type(exc).__name__}
        result["warnings"].append("Local AI health endpoint did not answer; no process was killed or restarted.")

    # 6) Confirm core runtime modules exist.
    modules = ["main", "exness_api", "exness_profiles", "auto_live", "ai_supervisor", "local_ai_runtime"]
    result["checks"]["core_modules"] = {name: bool(importlib.util.find_spec(name)) for name in modules}

    result["finished_utc"] = datetime.now(timezone.utc).isoformat()
    result["status"] = "PASS_WITH_WARNINGS" if result["warnings"] or failures else "PASS"
    result["report"] = str(REPORT)
    save()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not failures else 2

if __name__ == "__main__":
    raise SystemExit(main())
