"""Ask a provider for one opinion on a candidate, and let it only ever veto.

The veto runs after the eight engines, the six strategies and the size gate have all
agreed, and before the candidate reaches the approval queue. It can refuse a candidate.
It cannot create one, change its direction, change its size or change its levels: the
only thing it decides is whether the candidate goes on to be shown.

A provider that errors, times out or answers something unreadable used to fail open, on the
argument that a broken API must not look like a working veto that silently refuses everything.
The recorded candidates say the opposite: of the twelve resolved candidates whose veto was
unavailable, nine lost and three won, for -0.32% net against +0.09% of missed winners. A veto
layer that disappears exactly when the provider is having a bad day is not a veto, so it now
abstains, and the abstain is recorded on the candidate and in the status rather than hidden.
LIVE_AUTO_VETO_FAIL_CLOSED=false restores the old behaviour for a measured case.
"""
from __future__ import annotations

import asyncio
import re
import os
from typing import Any, Iterable

import ai_advisors

# Default on: an unavailable veto abstains. The switch exists so the old behaviour can be
# restored deliberately, not so it can drift back.
FAIL_CLOSED_ENV = "LIVE_AUTO_VETO_FAIL_CLOSED"


def fail_closed() -> bool:
    """Whether an unavailable veto abstains (True) or lets the candidate through (False)."""
    return os.getenv(FAIL_CLOSED_ENV, "true").strip().lower() != "false"


def unavailable(error_type: str = "", attempts: list | None = None) -> dict[str, Any]:
    """The answer when no provider could give one.

    An abstain, by default: the candidate is refused for this cycle and the record says why,
    so the refusal can be told apart from a provider that actually objected.
    """
    return {"verdict": VETO if fail_closed() else APPROVE, "reason": "veto_unavailable",
            "provider": "", "status": "veto_unavailable", "error_type": error_type,
            "attempts": attempts or []}

VETO = "veto"
APPROVE = "approve"

APPROVE_WORDS = {"approve", "approved", "allow", "allowed", "pass", "ok", "yes", "accept", "accepted"}
VETO_WORDS = {"veto", "vetoed", "block", "blocked", "reject", "rejected", "no", "decline", "declined"}

# The local model answers first: it has no quota, cannot run out and costs nothing, which
# is the whole reason it was downloaded. Providers are the fallback for when it is
# unavailable, busy or unreadable, fastest first.
# The preference order, not the list of providers that can actually serve. Which of these
# hold a credential is read at call time: cloudflare has no key in this deployment, and a
# provider with no key should not appear in the attempts list at all.
DEFAULT_PROVIDERS = ("groq", "gemini", "zai", "cloudflare")


def default_providers() -> tuple[str, ...]:
    """The providers that could serve a veto right now, in preference order.

    Read at call time from the same status the rest of the app uses, so a provider whose
    credential is absent drops out of the list instead of being attempted and failing.
    """
    try:
        import ai_advisors
        import ai_provider_router
        available = ai_provider_router.available_providers(ai_advisors.provider_status())
    except Exception:
        return DEFAULT_PROVIDERS
    ordered = tuple(name for name in DEFAULT_PROVIDERS if name in available)
    return ordered or tuple(available) or DEFAULT_PROVIDERS
LOCAL_PATH = "local"

# A provider's budget has to pay for its thinking before it writes a word: groq's
# gpt-oss-20b and zai's glm-4.7-flash both returned HTTP 200 with empty content at 200
# tokens, and answered the same question in under a second at 800.
VETO_MAX_TOKENS = 800
# The local model is asked for one short line, so a small budget is enough. It is
# generous with time because llama.cpp may be finishing another request when the
# candidate arrives.
LOCAL_MAX_TOKENS = 80
LOCAL_TIMEOUT_SECONDS = 25.0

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


def parse_local_answer(text: str) -> dict[str, Any] | None:
    """The verdict and the model's own line, or nothing.

    The model is asked for one line, `APPROVE | why` or `VETO | why`. An answer that
    argues both ways, repeats the instruction back, or says something else entirely is
    not a decision: it is unreadable, and unreadable is recorded as unavailable rather
    than parsed into a guess.
    """
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
    if not cleaned:
        return None
    words = set(re.findall(r"[a-z]+", cleaned.lower()))
    says_approve = bool(words & APPROVE_WORDS)
    says_veto = bool(words & VETO_WORDS)
    if says_approve == says_veto:      # both, or neither
        return None
    verdict = APPROVE if says_approve else VETO
    view = cleaned
    head, separator, tail = cleaned.partition("|")
    if separator and tail.strip():
        view = tail.strip()
    return {"verdict": verdict, "view": view[:200]}


def build_local_prompt(evidence: dict[str, Any]) -> str:
    """The trade in one line, and one line back.

    The full evidence JSON ran to about 2,500 prompt tokens, which this container's
    llama.cpp spent 23.5 s on against a 20 s timeout, and the model answered by echoing
    the JSON template back. What a 350M model needs is the trade, not the dossier.
    """
    votes = evidence.get("engine_votes") or {}
    line = (f"{evidence.get('symbol', '')} {evidence.get('timeframe', '')} "
            f"{evidence.get('direction', '')}: entry {evidence.get('entry')}, "
            f"stop {evidence.get('stop_loss')}, target {evidence.get('take_profit')}, "
            f"risk reward {evidence.get('risk_reward')}. "
            f"Regime {evidence.get('market_regime')}. "
            f"Strategy score {evidence.get('strategy_score')} at agreement "
            f"{evidence.get('strategy_agreement_ratio')}. "
            f"Engines {votes.get('up')} up, {votes.get('down')} down, {votes.get('flat')} flat.")
    return ("You are the risk veto on an automated trading system. You may not change the "
            "direction, the size, the stop or the target; you only say approve or veto. "
            "Answer in one line, exactly one of these two forms: APPROVE | why, or "
            "VETO | why.\n" + line)


async def ask_local(evidence: dict[str, Any],
                    timeout: float = LOCAL_TIMEOUT_SECONDS) -> dict[str, Any]:
    """The local model's verdict. It has no quota, so it is asked first."""
    import local_ai_runtime

    prompt = build_local_prompt(evidence)
    answer = await asyncio.wait_for(
        local_ai_runtime.chat([{"role": "user", "content": prompt}],
                              max_tokens=LOCAL_MAX_TOKENS),
        timeout=timeout)
    text = str((answer or {}).get("reply", ""))
    model = str((answer or {}).get("model", ""))
    parsed = parse_local_answer(text)
    if not parsed:
        return {"provider": LOCAL_PATH, "status": "unreadable_answer", "model": model,
                "reason": "", "view": re.sub(r"\s+", " ", text).strip()[:200]}
    return {"verdict": parsed["verdict"], "reason": parsed["view"], "provider": LOCAL_PATH,
            "status": "ok", "model": model, "view": parsed["view"]}


def local_failure_status(exc: BaseException) -> str:
    """Why the local model could not answer, in a word the ledger can group by."""
    message = str(exc)
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return "timeout"
    if "memory_guard" in message:
        return "blocked_memory"
    return "unavailable"


def local_absence_reason(exc: BaseException) -> str:
    """The reason the local opinion is absent, with the numbers behind it.

    A guard refusal is the expected state on this container, so the ledger records the
    opinion as absent with a reason instead of as an empty opinion or a fault. That keeps
    the sample honest: only real answers count, and the absences still say why.
    """
    import local_ai_runtime
    detail = local_ai_runtime.failure_detail(exc)
    status = local_failure_status(exc)
    if status == "blocked_memory":
        return ("local opinion absent: memory guard refused (available %sMB, required %sMB, "
                "footprint %sMB of %sMB)" % (detail.get("available_mb"), detail.get("minimum_headroom_mb"),
                                             detail.get("footprint_mb"), detail.get("ceiling_mb")))
    if status == "timeout":
        return "local opinion absent: no answer inside the timeout"
    return "local opinion absent: %s" % (detail.get("error_message") or "runtime unavailable")


async def ask_veto(evidence: dict[str, Any], providers: Iterable[str] | None = None,
                   timeout: float = 10.0, budget_seconds: float = 20.0) -> dict[str, Any]:
    """One provider's verdict, or a recorded failure that fails open.

    The budget bounds what a veto can cost a cycle: a provider that is slow or hanging
    cannot hold the scan for the sum of every timeout.
    """
    import json
    import time as _time

    import ai_provider_router

    prompt = ("Candidate for your veto decision:\n"
              + json.dumps(evidence, ensure_ascii=False, allow_nan=False, sort_keys=True))
    attempts: list[dict[str, Any]] = []
    started = _time.monotonic()
    for provider in (providers or default_providers()):
        if _time.monotonic() - started > budget_seconds:
            attempts.append({"provider": provider, "status": "skipped_budget_exhausted"})
            continue
        if _in_cooldown(provider, _time.time()):
            attempts.append({"provider": provider, "status": "skipped_cooldown"})
            continue
        # Reserve before asking, exactly as the supervisor review does. Without this the
        # veto only ever checked the cooldown, so the review spent the free tier down and
        # every candidate found four providers circuit_open and was refused without a
        # single request going out.
        estimated_tokens = 900
        if not ai_provider_router.reserve_request(provider, estimated_tokens, lane="veto"):
            attempts.append({"provider": provider, "status": "skipped_quota_or_cooldown"})
            continue
        started_ms = _time.monotonic()
        answer: dict[str, Any] = {}
        try:
            answer = await ai_advisors.ask_text(provider, SYSTEM, prompt, timeout=timeout,
                                                max_tokens=VETO_MAX_TOKENS,
                                                schema=ai_advisors.VERDICT_SCHEMA)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            attempts.append({"provider": provider, "status": "error", "error_type": type(exc).__name__})
            continue
        finally:
            # The reservation is released on every path, including the one that raised.
            # record_result is what decrements reserved_requests_today and clears
            # reserved_lane; without this a provider whose ask_text throws keeps its lane
            # stamped for the rest of the day and the other lane can never use it.
            ai_provider_router.record_result(
                provider, str(answer.get("status", "error") if answer else "provider_error"),
                http_status=answer.get("http_status"),
                latency_ms=int((_time.monotonic() - started_ms) * 1000),
                usage=answer.get("usage"), estimated_tokens=estimated_tokens, reserved=True,
                retry_after_seconds=answer.get("retry_after_seconds"))
        status = str(answer.get("status", "unknown"))
        if status != "ok":
            attempts.append({"provider": provider, "status": status,
                             "http_status": answer.get("http_status")})
            continue
        if not str(answer.get("text", "")).strip():
            # A 200 with no content is a starved budget, not an opinion. Say so rather
            # than filing it under an unreadable answer.
            attempts.append({"provider": provider, "status": "empty_text",
                             "model": answer.get("model", ""),
                             "max_tokens": answer.get("max_tokens")})
            continue
        parsed = parse_verdict(str(answer.get("text", "")))
        if not parsed:
            attempts.append({"provider": provider, "status": "unreadable_answer"})
            continue
        return {"verdict": parsed["verdict"], "reason": parsed["reason"],
                "provider": provider, "status": "ok", "model": answer.get("model", ""),
                "attempts": attempts}
    return unavailable(attempts=attempts)


def _run(coro) -> dict[str, Any]:
    try:
        return asyncio.run(coro)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        return unavailable(error_type=type(exc).__name__)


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
                             "status": "not_asked", "model": "", "view": ""}
    if ask_local_model:
        try:
            local = asyncio.run(ask_local(evidence, timeout=LOCAL_TIMEOUT_SECONDS))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            local = {"verdict": "", "reason": local_absence_reason(exc), "provider": LOCAL_PATH,
                     "model": "", "view": "", "status": local_failure_status(exc),
                     "absent": True, "error_type": type(exc).__name__}
        if local.get("status") != "ok":
            local = {**local, "verdict": "", "absent": True}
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
                  "view": local.get("view", ""), "absent": bool(local.get("absent", False))},
    }
