from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from ai_advisors import provider_status
from model_registry import model_registry
from model_runtime_diagnostics import model_runtime_status


def main():
    providers = provider_status()
    registry = model_registry(providers)
    runtime = model_runtime_status()

    runtime_map = {m["id"]: m for m in runtime["models"]}
    rows = []

    for item in registry["components"]:
        ident = item["id"]
        status = item["status"]
        packages = item.get("packages", [])
        missing = []

        for package in packages:
            try:
                import importlib.util
                if package == "kronos_repo":
                    repo = os.getenv("KRONOS_REPO_PATH", "").strip()
                    ready = bool(repo and (Path(repo).expanduser() / "model.py").is_file())
                else:
                    ready = importlib.util.find_spec(package) is not None
            except (ImportError, ModuleNotFoundError, ValueError):
                ready = False

            if not ready:
                missing.append(package)

        row = {
            "id": ident,
            "name": item["name"],
            "integration_status": status,
            "packages": packages,
            "missing_packages": missing,
            "endpoint": item.get("endpoint"),
        }

        if status == "research_catalog_only":
            row["result"] = "NOT_INTEGRATED"
            row["reason"] = "Catalog entry only; no runtime engine claimed."

        elif status.startswith("adapter_integrated"):
            probe = runtime_map.get(ident, {})
            row["result"] = "SKIPPED"
            row["reason"] = (
                "Foundation-model inference not run: exact checkpoint integrity "
                "and model-specific runtime must be verified separately."
            )
            row["runtime_preflight"] = {
                "packages_ready": probe.get("packages_ready", False),
                "weights_cache_hint": probe.get("weights_cache_hint", False),
                "weights_verified": False,
                "inference_tested_here": False,
                "minimum_candles": probe.get("minimum_candles"),
            }

        elif missing:
            row["result"] = "SKIPPED"
            row["reason"] = "Optional dependencies missing: " + ", ".join(missing)

        else:
            row["result"] = "PASS_IMPORT_PREFLIGHT"
            row["reason"] = (
                "Integrated component dependencies available. "
                "Behavioral verification is provided by the backend test suite."
            )

        rows.append(row)

    api_rows = []
    for name, info in providers.items():
        configured = bool(info.get("configured"))
        api_rows.append({
            "id": name,
            "result": "SKIPPED_NO_API_KEY" if not configured else "SKIPPED_API_NOT_CALLED",
            "configured": configured,
            "reason": "External provider calls are intentionally disabled in this audit."
        })

    counts = {}
    for row in rows:
        counts[row["result"]] = counts.get(row["result"], 0) + 1

    report = {
        "audit": "offline_engine_inventory",
        "python": sys.version,
        "platform": sys.platform,
        "component_count": len(rows),
        "components": rows,
        "component_counts": counts,
        "api_providers": api_rows,
        "api_calls_made": 0,
        "orders_sent": 0,
        "model_downloads": 0,
        "execution": "research_only_no_broker_orders",
        "limitations": [
            "PASS_IMPORT_PREFLIGHT is not proof of profitable forecasts or live inference.",
            "Foundation-model checkpoints are not downloaded or executed.",
            "External AI providers are never called.",
            "Research catalog entries are not treated as integrated engines."
        ]
    }

    Path("engine-audit-report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8"
    )

    print(json.dumps(report, indent=2, ensure_ascii=False))

    print("\n===== ENGINE AUDIT SUMMARY =====")
    for key, value in sorted(counts.items()):
        print(f"{key}: {value}")

    print(f"API providers skipped: {len(api_rows)}")
    print("API calls: 0")
    print("Orders sent: 0")
    print("Model downloads: 0")


if __name__ == "__main__":
    main()
