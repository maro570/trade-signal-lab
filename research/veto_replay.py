"""Replay the recorded candidates through the Cloudflare decision model and compare verdicts.

Run this the moment the Worker with the /veto route is live. It answers the two questions that
decide whether clef-2 can be the veto's fallback:

  1. agreement with the remote veto, on the candidates where a remote verdict exists;
  2. median latency of the call.

Nothing here writes to the app or the broker: it reads the recorded candidates from the shadow
ledger and POSTs a state to the Worker. The model id is pinned in the Worker, and the Worker
enforces its own daily cap, so a busy replay cannot spend more than the cap.

Usage:
    python3 research/veto_replay.py --endpoint https://<worker>/veto [--limit 43]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import time
import urllib.error
import urllib.request

LEDGER = "/app/data/candidate_shadow.sqlite3"


def state_for(row: sqlite3.Row) -> str:
    """The evidence the veto sees, as one compact line.

    Deliberately the same facts the live veto is given, minus the engine votes, which the ledger
    does not store per candidate. What is missing is stated in the report rather than filled in
    with a guess.
    """
    parts = [
        f"{row['instrument']} {row['timeframe']} {row['direction']}",
        f"regime {row['market_regime'] or 'unknown'}",
        f"strategy {row['dominant_strategy'] or 'unattributed'}",
        f"strategy_score {row['strategy_score']}",
        f"agreement {row['strategy_agreement']}",
        f"conviction {row['conviction']}",
        f"risk_reward {row['risk_reward']}",
        f"cost_per_r {row['cost_per_r']}",
        f"spread_pct {row['spread_pct']}",
        f"commission_pct {row['commission_pct']}",
    ]
    return " | ".join(str(part) for part in parts)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--endpoint", required=True, help="Worker /veto URL")
    parser.add_argument("--limit", type=int, default=0, help="0 means every recorded candidate")
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args()

    connection = sqlite3.connect(LEDGER)
    connection.row_factory = sqlite3.Row
    query = ("SELECT candidate_id, instrument, timeframe, direction, market_regime, "
             "dominant_strategy, strategy_score, strategy_agreement, conviction, risk_reward, "
             "cost_per_r, spread_pct, commission_pct, veto_verdict, veto_status "
             "FROM shadow_candidates ORDER BY created_at")
    rows = connection.execute(query).fetchall()
    if args.limit:
        rows = rows[: args.limit]

    results = []
    for row in rows:
        payload = json.dumps({"state": state_for(row)}).encode()
        request = urllib.request.Request(args.endpoint, data=payload,
                                         headers={"content-type": "application/json"})
        started = time.time()
        try:
            with urllib.request.urlopen(request, timeout=args.timeout) as response:
                body = json.loads(response.read().decode())
            elapsed_ms = (time.time() - started) * 1000.0
            decision = (body.get("decision") or {}).get("choice")
            probabilities = (body.get("decision") or {}).get("probabilities") or {}
            results.append({"candidate_id": row["candidate_id"], "clef": decision,
                            "probabilities": probabilities, "latency_ms": elapsed_ms,
                            "remote": row["veto_verdict"], "remote_status": row["veto_status"]})
        except urllib.error.HTTPError as error:
            detail = error.read().decode()[:200]
            results.append({"candidate_id": row["candidate_id"], "error": f"http_{error.code}",
                            "detail": detail})
        except Exception as error:  # noqa: BLE001 - a failed call is a result, not a crash
            results.append({"candidate_id": row["candidate_id"],
                            "error": type(error).__name__, "detail": str(error)[:200]})

    answered = [r for r in results if r.get("clef")]
    compared = [r for r in answered if r.get("remote") in {"approve", "veto"}]
    agree = [r for r in compared if r["clef"] == r["remote"]]
    latencies = [r["latency_ms"] for r in answered]

    summary = {
        "candidates": len(results),
        "clef_answered": len(answered),
        "errors": len(results) - len(answered),
        "compared_with_remote": len(compared),
        "agreement": round(len(agree) / len(compared), 3) if compared else None,
        "agreement_count": f"{len(agree)}/{len(compared)}" if compared else "0/0",
        "median_latency_ms": round(statistics.median(latencies), 1) if latencies else None,
        "p95_latency_ms": (round(sorted(latencies)[int(len(latencies) * 0.95)], 1)
                           if latencies else None),
        "note": ("Engine votes are absent from the ledger, so the replayed state carries every "
                 "recorded fact except those. Agreement is only meaningful on candidates where "
                 "the remote provider actually answered."),
    }
    print(json.dumps({"summary": summary, "results": results}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
