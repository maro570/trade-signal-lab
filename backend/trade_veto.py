"""Ask a provider for one opinion on a candidate, and let it only ever veto.

The veto runs after the eight engines, the six strategies and the size gate have all
agreed, and before the candidate reaches the approval queue. It can refuse a candidate.
It cannot create one, change its direction, change its size or change its levels: the
only thing it decides is whether the candidate goes on to be shown.

A provider that errors, times out or answers something unreadable fails open. A broken
API must not look like a working veto that silently refuses everything, so the failure
is recorded on the candidate and in the status rather than hidden.
"""
from __future__ import annotations

import asyncio
from typing import Any, Iterable

import ai_advisors

VETO = "veto"
APPROVE = "approve"

APPROVE_WORDS = {"approve", "approved", "allow", "allowed", "pass", "ok", "yes", "accept", "accepted"}
VETO_WORDS = {"veto", "vetoed", "block", "blocked", "reject", "rejected", "no", "decline", "declined"}

# The local model answers first: it has no quota, cannot run out and costs nothing, which
# is the whole reason it was downloaded. Providers are the fallback for when it is
# unavailable, busy or unreadable, fastest first.
DEFAULT_PROVIDERS = ("groq", "gemini", "zai", "cloudflare")
LOCAL_PATH = "local"

SYSTEM = (
    "You are the risk veto on an automated trading system. You are shown one candidate "
    "that has already passed an eight-model ensemble, six rule-based strategy families and "
    "a position-size gate. Your only decision is approve or veto. You cannot create a "
    "trade, change its direction, change its size, or change its stop and target. Be "
    "skeptical: veto when the evidence is thin, contradictory or the setup looks like a "
    "chase. Answer with JSON only, exactly {\"verdict\": \"approve\" or \"veto\", "
    "\"reason\": \"one short line\"}."
)


def build_evidence(candidate: dict[str, Any], engine_report: dict[str, Any] | None,
                   strategy_report: dict[str, Any] | None) -> dict[str, Any]:
    """The facts a veto needs, and nothing that identifies an account or a person."""
    engine_report = engine_report or {}
    strategy_report = strategy_report or {}
    votes = engine_report.get("votes") or {}
    engines = []
    for row in engine_report.get("engines") or []:
        if isinstance(row, dict):
            engines.append({"engine": str(row.get("engine_id", ""))[:40],
                            "return_pct": row.get("return_pct")})
    strategies = []
    for row in strategy_report.get("strategy_signals") or []:
        if isinstance(row, dict):
            strategies.append({"strategy": str(row.get("strategy", ""))[:60],
                               "family": str(row.get("family", ""))[:40],
                               "direction": str(row.get("direction", ""))[:8],
                               "strength": row.get("strength")})
    return {
        "symbol": str(candidate.get("instrument", ""))[:11],
        "timeframe": str(candidate.get("timeframe", ""))[:4],
        "direction": str(candidate.get("direction", ""))[:8],
        "entry": candidate.get("entry"),
        "stop_loss": candidate.get("stop_loss"),
        "take_profit": candidate.get("take_profit"),
        "risk_reward": candidate.get("risk_reward"),
        "volume": candidate.get("volume"),
        "notional": candidate.get("notional"),
        "requested_notional": candidate.get("requested_notional"),
        "volume_clamped": candidate.get("volume_clamped"),
        "market_regime": strategy_report.get("market_regime"),
        "strategy_score": strategy_report.get("score"),
        "strategy_agreement_ratio": strategy_report.get("agreement_ratio"),
        "strategy_votes": strategy_report.get("votes"),
        "strategy_signals": strategies,
        "engine_votes": {"up": votes.get("up"), "down": votes.get("down"), "flat": votes.get("flat")},
        "engine_median_return_pct": engine_report.get("median_return_pct"),
        "engine_return_dispersion_pct": engine_report.get("return_dispersion_pct"),
        "engines_succeeded": engine_report.get("engines_succeeded"),
        "engines": engines,
    }


def parse_verdict(text: str) -> dict[str, Any] | None:
    """Read the one field pair that matters and ignore anything else the model says."""
    try:
        data = ai_advisors.extract_json_object(text)
    except ValueError:
        return None
    raw = str(data.get("verdict", data.get("decision", ""))).strip().lower()
    if raw in APPROVE_WORDS:
        verdict = APPROVE
    elif raw in VETO_WORDS:
        verdict = VETO
    else:
        return None
    reason = str(data.get("reason", data.get("summary", ""))).strip().replace("\n", " ")[:200]
    # A line on the signal itself, recorded beside the verdict and never acted on.
    view = str(data.get("view", "")).strip().replace("\n", " ")[:200]
    return {"verdict": verdict, "reason": reason, "view": view}


def _in_cooldown(provider: str, now: float) -> bool:
    try:
        import ai_provider_router
        state = ai_provider_router.status(now).get(provider) or {}
        return float(state.get("cooldown_until") or 0) > now
    except Exception:
        return False


async def ask_local(evidence: dict[str, Any], timeout: float = 20.0) -> dict[str, Any]:
    """The local model's verdict. It has no quota, so it is asked first."""
    import json

    import local_ai_runtime

    prompt = ("Decide on this trading candidate. Answer with JSON only, exactly "
              "{\"verdict\": \"approve\" or \"veto\", \"reason\": \"one short line\"}. "
              "You may not change the direction, the size, the stop or the target.\n"
              + json.dumps(evidence, ensure_ascii=False, allow_nan=False, sort_keys=True))
    answer = await asyncio.wait_for(
        local_ai_runtime.chat([{"role": "user", "content": prompt}], max_tokens=200),
        timeout=timeout)
    text = str((answer or {}).get("reply", ""))
    parsed = parse_verdict(text)
    if not parsed:
        return {"provider": LOCAL_PATH, "status": "unreadable_answer",
                "model": str((answer or {}).get("model", ""))}
    return {"verdict": parsed["verdict"], "reason": parsed["reason"], "provider": LOCAL_PATH,
            "status": "ok", "model": str((answer or {}).get("model", "")),
            "view": parsed.get("view", "")}


async def ask_veto(evidence: dict[str, Any], providers: Iterable[str] | None = None,
                   timeout: float = 10.0, budget_seconds: float = 20.0) -> dict[str, Any]:
    """One provider's verdict, or a recorded failure that fails open.

    The budget bounds what a veto can cost a cycle: a provider that is slow or hanging
    cannot hold the scan for the sum of every timeout.
    """
    import json
    import time as _time

    prompt = ("Candidate for your veto decision:\n"
              + json.dumps(evidence, ensure_ascii=False, allow_nan=False, sort_keys=True))
    attempts: list[dict[str, Any]] = []
    started = _time.monotonic()
    for provider in (providers or DEFAULT_PROVIDERS):
        if _time.monotonic() - started > budget_seconds:
            attempts.append({"provider": provider, "status": "skipped_budget_exhausted"})
            continue
        if _in_cooldown(provider, _time.time()):
            attempts.append({"provider": provider, "status": "skipped_cooldown"})
            continue
        try:
            answer = await ai_advisors.ask_text(provider, SYSTEM, prompt, timeout=timeout, max_tokens=200)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            attempts.append({"provider": provider, "status": "error", "error_type": type(exc).__name__})
            continue
        status = str(answer.get("status", "unknown"))
        if status != "ok":
            attempts.append({"provider": provider, "status": status,
                             "http_status": answer.get("http_status")})
            continue
        parsed = parse_verdict(str(answer.get("text", "")))
        if not parsed:
            attempts.append({"provider": provider, "status": "unreadable_answer"})
            continue
        return {"verdict": parsed["verdict"], "reason": parsed["reason"],
                "provider": provider, "status": "ok", "model": answer.get("model", ""),
                "attempts": attempts}
    return {"verdict": APPROVE, "reason": "", "provider": "",
            "status": "veto_unavailable", "attempts": attempts}


def _run(coro) -> dict[str, Any]:
    try:
        return asyncio.run(coro)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        return {"verdict": APPROVE, "reason": "", "provider": "", "status": "veto_unavailable",
                "error_type": type(exc).__name__, "attempts": []}


def evaluate_candidate(candidate: dict[str, Any], engine_report: dict[str, Any] | None,
                       strategy_report: dict[str, Any] | None,
                       providers: Iterable[str] | None = None,
                       timeout: float = 10.0, budget_seconds: float = 20.0,
                       ask_local_model: bool = True) -> dict[str, Any]:
    """Both opinions on one candidate: the local model's, and the enforced provider veto.

    The local model answers on every candidate because it has no quota, but its verdict
    is recorded and not enforced: a 350M model's opinion on a trade has to earn the right
    to block one, and the shadow ledger is what decides that. The provider veto is the
    enforced one, and it fails open.
    """
    evidence = build_evidence(candidate, engine_report, strategy_report)
    local: dict[str, Any] = {"verdict": "", "reason": "", "provider": LOCAL_PATH,
                             "status": "not_asked", "model": ""}
    if ask_local_model:
        try:
            local = asyncio.run(ask_local(evidence, timeout=max(timeout * 2, 20.0)))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            local = {"verdict": "", "reason": "", "provider": LOCAL_PATH, "model": "",
                     "status": "unavailable", "error_type": type(exc).__name__}
        if local.get("status") != "ok":
            local = {**local, "verdict": ""}
    provider = _run(ask_veto(evidence, providers=providers, timeout=timeout,
                             budget_seconds=budget_seconds))
    return {
        "verdict": provider.get("verdict", APPROVE),
        "reason": provider.get("reason", ""),
        "provider": provider.get("provider", ""),
        "status": provider.get("status", "veto_unavailable"),
        "attempts": provider.get("attempts", []),
        "local": {"verdict": local.get("verdict", ""), "reason": local.get("reason", ""),
                  "status": local.get("status", ""), "model": local.get("model", ""),
                  "view": local.get("view", "")},
    }
