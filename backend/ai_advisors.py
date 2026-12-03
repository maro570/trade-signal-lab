"""Optional AI review adapters. LLM output is advisory only and never changes a signal.
No credentials or candle history are logged or returned.
"""
from __future__ import annotations
import asyncio, json, os, time
from typing import Any
import httpx

PROVIDERS = {
    "gemini": {"env": "GEMINI_API_KEY", "default_model": "gemini-3.8-flash", "endpoint": "https://generativelanguage.googleapis.com/v1beta/models"},
    "groq": {"env": "GROQ_API_KEY", "default_model": "openai/gpt-oss-20b", "endpoint": "https://api.groq.com/openai/v1/chat/completions"},
    "cloudflare": {"env": "CLOUDFLARE_API_TOKEN", "default_model": "@cf/qwen/qwen3.8-27b", "endpoint": ""},
    "zai": {"env": "ZAI_API_KEY", "default_model": "glm-4.7-flash", "endpoint": "https://api.z.ai/api/paas/v4/chat/completions"},
    "deepseek": {"env": "DEEPSEEK_API_KEY", "default_model": "deepseek-flash", "endpoint": "https://api.deepseek.com/chat/completions"},
    "fortytwo": {"env": "FORTYTWO_API_KEY", "default_model": "deepseek/deepseek-v4.1-flash-1017:free", "endpoint": "https://api.fortytwo.network/v1/chat/completions"},
}

# In-process telemetry is deliberately non-persistent and resets on backend restart.
# It never stores prompts, credentials, or provider response bodies.
_PROVIDER_METRICS: dict[str, dict[str, Any]] = {}
_PROVIDER_METRICS_LOCK = __import__("threading").Lock()


def _record_provider_metric(name: str, status: str, elapsed_ms: int,
                            usage: dict[str, Any] | None = None) -> None:
    usage = usage if isinstance(usage, dict) else {}
    prompt_tokens = usage.get("prompt_tokens", usage.get("input_tokens", usage.get("input_tokens_details", {}).get("total", 0) if isinstance(usage.get("input_tokens_details"), dict) else 0))
    completion_tokens = usage.get("completion_tokens", usage.get("output_tokens", usage.get("output_tokens_details", {}).get("total", 0) if isinstance(usage.get("output_tokens_details"), dict) else 0))
    total_tokens = usage.get("total_tokens", prompt_tokens + completion_tokens)
    with _PROVIDER_METRICS_LOCK:
        item = _PROVIDER_METRICS.setdefault(name, {"requests": 0, "successes": 0, "failures": 0,
                                                     "input_tokens": 0, "output_tokens": 0,
                                                     "total_tokens": 0, "last_latency_ms": None,
                                                     "last_status": "not_called"})
        item["requests"] += 1
        item["successes" if status == "ok" else "failures"] += 1
        item["input_tokens"] += int(prompt_tokens or 0)
        item["output_tokens"] += int(completion_tokens or 0)
        item["total_tokens"] += int(total_tokens or 0)
        item["last_latency_ms"] = max(0, int(elapsed_ms))
        item["last_status"] = status


def provider_metrics() -> dict[str, dict[str, Any]]:
    with _PROVIDER_METRICS_LOCK:
        return {name: dict(values) for name, values in _PROVIDER_METRICS.items()}


SYSTEM = (
    "You are a cautious market-risk reviewer, not a trading executor. Analyze only the supplied "
    "technical snapshot. Do not claim certainty, do not invent news or prices, and do not promise profit. "
    "Return ONLY JSON with keys bias (bullish|bearish|neutral), risk_level (low|medium|high), "
    "red_flags (array of strings), missing_data (array of strings), summary (short string). "
    "Never recommend increasing stake, martingale, or bypassing platform rules. Your opinion cannot "
    "override the deterministic engine; if uncertain use neutral/high."
)

SUPERVISOR_SYSTEM = (
    "You are a read-only production reliability supervisor for Trade Signal Lab, not a trader. "
    "Analyze only the sanitized operational snapshot. Assess API readiness, provider configuration, "
    "quota/cooldown state, Exness profile readiness, unresolved execution requests, engine catalog, "
    "Demo-only learning evidence and storage durability. Do not infer market direction or profitability. "
    "Do not invent facts, change settings, approve strategies, place or modify orders, enable Real trading, "
    "or recommend bypassing risk controls. Return ONLY JSON using the same strict review schema: "
    "bias must always be neutral; risk_level is low, medium, or high; red_flags and missing_data are "
    "arrays of short strings; summary is a concise operational assessment."
)

PROVIDER_ROLES = {
    "gemini": "المحلل الأساسي للسوق: يقرأ اتجاه الإشارة والسياق الفني والمؤشرات ويحدد ما ينقص قبل الاستنتاج.",
    "groq": "المراجع السريع: يفحص اتساق الإشارة بسرعة، ويلتقط التناقضات والمخاطر الواضحة عند الحاجة للاحتياط.",
    "cloudflare": "المراجع المستقل الثاني: يتحدى الافتراضات، ويبحث عن تفسير بديل أو بيانات ناقصة قبل قبول النتيجة.",
    "zai": "المراجع النقدي والمشرف: يراجع الاستنتاج النهائي ويكشف التعارضات؛ وهو المشرف التشغيلي الأساسي للنظام.",
    "deepseek": "مراجع إضافي مستقل: يعيد فحص الاستنتاج الفني ويختبر التفسيرات البديلة؛ API مباشر مدفوع ولا يملك صلاحيات تنفيذ.",
    "fortytwo": "مراجع تجريبي إضافي: يفحص ملخصًا فنيًا منزوع الهوية فقط؛ لا يستقبل بيانات حساب أو معلومات شخصية أو سرية ولا يملك صلاحيات تنفيذ."
}


def provider_system_prompt(name: str, operational: bool = False) -> str:
    """Return a distinct, least-privilege instruction set for each provider role."""
    if name not in PROVIDER_ROLES:
        raise ValueError("unsupported AI provider role")
    if operational:
        role = {
            "zai": "You are the lead read-only production supervisor. Audit the whole sanitized system snapshot, identify the most important operational blockers, and prioritize concrete verification steps.",
            "gemini": "You are the first backup operations auditor. Independently verify readiness evidence and identify missing proof; do not discuss market direction.",
            "groq": "You are the rapid backup operations checker. Focus on urgent service, quota, and reconciliation failures; do not discuss market direction.",
            "cloudflare": "You are the second independent backup operations auditor. Challenge optimistic assumptions and identify durability, monitoring, or evidence gaps; do not discuss market direction.",
            "deepseek": "You are an additional read-only backup operations auditor. Do not receive or request account credentials, personal data, or confidential account history.",
            "fortytwo": "You are not authorized for operational supervision. If invoked, review only a non-confidential technical snapshot and state missing evidence; never request account or personal data."
        }[name]
        return SUPERVISOR_SYSTEM + " Assigned role: " + role
    role = {
        "gemini": "You are the lead technical market analyst. Assess the supplied indicators, regime, direction, and timeframe context. State what supports or weakens the engine view.",
        "groq": "You are the rapid independent signal checker. Check internal consistency, obvious contradictions, stale or missing inputs, and immediate risk flags.",
        "cloudflare": "You are the second independent market reviewer. Challenge the initial interpretation, consider a plausible alternative reading, and identify evidence that would invalidate the bias.",
        "zai": "You are the senior critical reviewer. Audit the prior technical conclusion for hidden assumptions, conflicting evidence, and reasons to abstain; be conservative and favor neutral when evidence is incomplete.",
        "deepseek": "You are an additional independent technical reviewer. Challenge the engine interpretation, identify alternative explanations and data-quality risks; abstain when evidence is incomplete.",
        "fortytwo": "You are an experimental independent technical reviewer. Analyze only the supplied non-confidential, de-identified indicators and timeframe; do not infer account identity, holdings, balance, or private strategy information."
    }[name]
    return SYSTEM + " Assigned role: " + role


def provider_status() -> dict[str, Any]:
    result={}
    for name,cfg in PROVIDERS.items():
        configured = bool(os.getenv(cfg["env"], "").strip())
        result[name]={"configured": configured,
                      "model": os.getenv("CLOUDFLARE_AI_MODEL" if name == "cloudflare" else name.upper()+"_MODEL", cfg["default_model"]),
                      "execution":"advisory_only",
                      "metrics": provider_metrics().get(name, {"requests": 0, "successes": 0, "failures": 0,
                          "input_tokens": 0, "output_tokens": 0, "total_tokens": 0,
                          "last_latency_ms": None, "last_status": "not_called"}),
                      "metrics_scope": "process_since_restart"}
        if name=="cloudflare":
            result[name]["account_id_configured"]=bool(os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip())
            result[name]["configured"] = configured and result[name]["account_id_configured"]
        if name == "fortytwo":
            result[name]["free_model_data_policy"] = "requests_are_collected_and_used_to_improve_services; do_not_send_personal_or_confidential_data"
            result[name]["configured"] = configured and result[name]["model"].endswith(":free")
            result[name]["model_policy"] = "free_model_id_required"
        if name == "deepseek":
            result[name]["billing"] = "paid_api; explicit_paid_usage_opt_in_required"
            result[name]["configured"] = configured and result[name]["model"] == "deepseek-flash"
            result[name]["model_policy"] = "deepseek_flash_only_initial_rollout"
    return result


def _extract_gemini(payload: dict) -> str:
    """Extract text from Gemini Interactions responses, with legacy generateContent fallback."""
    if isinstance(payload.get("output_text"), str):
        return payload["output_text"]
    chunks = []
    for step in payload.get("steps", []):
        if not isinstance(step, dict) or step.get("type") != "model_output":
            continue
        for part in step.get("content", []):
            if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
                chunks.append(part["text"])
        if chunks:
            break
    if chunks:
        return "\n".join(chunks)
    # Backward-compatible parser for legacy generateContent responses.
    for candidate in payload.get("candidates", []):
        content = candidate.get("content", {}) if isinstance(candidate, dict) else {}
        for part in content.get("parts", []):
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                chunks.append(part["text"])
        if chunks:
            break
    return "\n".join(chunks)


def _normalized_usage(payload: dict[str, Any]) -> dict[str, int]:
    usage = payload.get("usage") or payload.get("usageMetadata") or {}
    if not isinstance(usage, dict):
        return {"input_tokens": 0, "output_tokens": 0}
    def _number(*keys):
        for key in keys:
            value = usage.get(key)
            if value is not None:
                try:
                    return max(0, int(value))
                except (TypeError, ValueError):
                    pass
        return 0
    return {
        "input_tokens": _number("input_tokens", "prompt_tokens", "promptTokenCount"),
        "output_tokens": _number("output_tokens", "completion_tokens", "candidatesTokenCount"),
    }


def _retry_after_seconds(response: httpx.Response) -> int | None:
    value = getattr(response, "headers", {}).get("Retry-After", "").strip()
    if not value:
        return None
    try:
        return max(0, min(3600, int(float(value))))
    except (TypeError, ValueError):
        try:
            from email.utils import parsedate_to_datetime
            from datetime import datetime, timezone
            target = parsedate_to_datetime(value)
            return max(0, min(3600, int((target - datetime.now(timezone.utc)).total_seconds())))
        except Exception:
            return None


def _validate_review(text: str) -> dict[str, Any]:
    try:
        data=json.loads(text.strip().removeprefix("```json").removesuffix("```").strip())
    except Exception as exc:
        raise ValueError("AI provider did not return valid JSON") from exc
    if not isinstance(data, dict): raise ValueError("AI review must be a JSON object")
    if data.get("bias") not in {"bullish", "bearish", "neutral"}: raise ValueError("invalid AI bias")
    if data.get("risk_level") not in {"low", "medium", "high"}: raise ValueError("invalid AI risk level")
    for key in ("red_flags", "missing_data"):
        if not isinstance(data.get(key), list) or any(not isinstance(x, str) for x in data[key]):
            raise ValueError(f"invalid {key}")
        data[key]=[x[:240] for x in data[key][:10]]
    data["summary"] = str(data.get("summary", ""))[:600]
    return data


async def review_with_provider(name: str, snapshot: dict[str, Any],
                               system_prompt: str | None = None) -> dict[str, Any]:
    if name not in PROVIDERS: raise ValueError("unsupported AI provider")
    cfg=PROVIDERS[name]; key=os.getenv(cfg["env"], "").strip()
    instructions = system_prompt or SYSTEM
    if not key: return {"provider":name,"configured":False,"status":"skipped_no_api_key"}
    model=os.getenv("CLOUDFLARE_AI_MODEL" if name == "cloudflare" else name.upper()+"_MODEL", cfg["default_model"])
    if name == "fortytwo" and not model.endswith(":free"):
        return {"provider": name, "configured": False, "status": "blocked_non_free_model",
                "message": "Fortytwo integration is restricted to the explicitly approved :free model."}
    if name == "deepseek" and model != "deepseek-flash":
        return {"provider": name, "configured": False, "status": "blocked_unapproved_model",
                "message": "Initial DeepSeek integration is restricted to the lower-cost deepseek-flash model."}
    if name=="cloudflare":
        account_id=os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
        if not account_id:
            return {"provider":name,"configured":False,"status":"skipped_missing_account_id"}
        endpoint=f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/chat/completions"
    elif name=="gemini":
        endpoint="https://generativelanguage.googleapis.com/v1beta/interactions"
    else:
        endpoint=cfg["endpoint"]
    review_snapshot = snapshot
    if name == "fortytwo":
        # Free-model requests are collected for product/model improvement. Remove symbol,
        # account mode, account data, IDs and all fields outside this strict technical allowlist.
        allowed = {"timeframe", "engine_direction", "engine_score", "quality", "regime",
                   "indicators", "risk_notes", "data_source", "is_live_data"}
        review_snapshot = {key: snapshot[key] for key in allowed if key in snapshot}
    user="Review this sanitized technical snapshot. It is not a request to execute or place a trade:\n"+json.dumps(review_snapshot, ensure_ascii=False, allow_nan=False)
    headers={"Content-Type":"application/json"}
    if name=="gemini":
        headers["x-goog-api-key"]=key
        schema={"type":"object","properties":{
            "bias":{"type":"string","enum":["bullish","bearish","neutral"]},
            "risk_level":{"type":"string","enum":["low","medium","high"]},
            "red_flags":{"type":"array","items":{"type":"string"}},
            "missing_data":{"type":"array","items":{"type":"string"}},
            "summary":{"type":"string"}},
            "required":["bias","risk_level","red_flags","missing_data","summary"]}
        body={"model":model,"system_instruction":instructions,"input":user,
              "response_format":{"type":"text","mime_type":"application/json","schema":schema}}
    else:
        headers["Authorization"]="Bearer "+key
        body={"model":model,"temperature":0,"max_tokens":500,"messages":[{"role":"system","content":instructions},{"role":"user","content":user}]}
    started = time.monotonic()
    async with httpx.AsyncClient(timeout=httpx.Timeout(25.0, connect=8.0)) as client:
        response = await client.post(endpoint, headers=headers, json=body)
    elapsed_ms = int((time.monotonic() - started) * 1000)
    if response.status_code >= 400:
        _record_provider_metric(name, "provider_error", elapsed_ms)
        return {"provider": name, "configured": True, "status": "provider_error",
                "http_status": response.status_code,
                "retry_after_seconds": _retry_after_seconds(response),
                "message": "Check provider model, API key, billing and quota. Response body is intentionally not exposed."}
    payload = response.json()
    usage = _normalized_usage(payload)
    output = (_extract_gemini(payload) if name == "gemini" else
              str((payload.get("choices") or [{}])[0].get("message", {}).get("content", "")))
    review = _validate_review(output)
    _record_provider_metric(name, "ok", elapsed_ms, usage)
    return {"provider": name, "configured": True, "status": "ok", "model": model,
            "review": review, "usage": usage}


CHAT_SYSTEM = (
    "You are Trade Signal Lab's cautious, Arabic-friendly market assistant. Answer the user's "
    "question clearly and honestly. You may explain markets, indicators, risk controls, app status "
    "and trading concepts, but you cannot place, close or modify trades, access broker credentials, "
    "change settings, or enable live trading. Never claim to have live prices or account data unless "
    "the user supplied it in this conversation. Do not promise profit or recommend martingale, "
    "increasing stakes to recover losses, or bypassing risk controls. State uncertainty plainly."
)


def compact_chat_messages(messages: list[dict[str, str]]) -> list[dict[str, str]]:
    """Keep the newest conversational context within a bounded character budget."""
    try:
        budget = int(os.getenv("TSL_AI_CHAT_CONTEXT_CHAR_BUDGET", "12000"))
    except (TypeError, ValueError):
        budget = 12000
    budget = min(24000, max(2000, budget))
    safe = []
    for item in messages[-16:]:
        role, content = item.get("role"), item.get("content")
        if role not in {"user", "assistant"} or not isinstance(content, str):
            continue
        content = content.strip()
        if content:
            safe.append({"role": role, "content": content[:4000]})
    if not safe:
        return []
    kept = []
    remaining = budget
    for item in reversed(safe):
        if remaining <= 0:
            break
        content = item["content"]
        if len(content) > remaining:
            content = content[-remaining:]
        if content:
            kept.append({"role": item["role"], "content": content})
            remaining -= len(content)
    kept.reverse()
    return kept


async def chat_with_provider(name: str, messages: list[dict[str, str]]) -> dict[str, Any]:
    """Bounded conversational adapter. The model has no tools and cannot execute actions."""
    if name not in {"gemini", "groq", "cloudflare", "zai", "deepseek"}:
        raise ValueError("chat supports Gemini, GroqCloud, Cloudflare Workers AI, Z.AI and DeepSeek; Fortytwo free-model chat is disabled to prevent personal or confidential data sharing")
    cfg = PROVIDERS[name]
    key = os.getenv(cfg["env"], "").strip()
    if not key:
        return {"provider": name, "status": "skipped_no_api_key"}
    model = os.getenv("CLOUDFLARE_AI_MODEL" if name == "cloudflare" else name.upper() + "_MODEL", cfg["default_model"])
    if name == "deepseek" and model != "deepseek-flash":
        return {"provider": name, "status": "blocked_unapproved_model",
                "message": "Initial DeepSeek integration is restricted to the lower-cost deepseek-flash model."}
    safe_messages = compact_chat_messages(messages)
    if not safe_messages or safe_messages[-1]["role"] != "user":
        raise ValueError("last chat message must be a user message")
    headers = {"Content-Type": "application/json"}
    if name == "gemini":
        headers["x-goog-api-key"] = key
        body = {"system_instruction": {"parts": [{"text": CHAT_SYSTEM}]},
                "contents": [{"role": "user" if m["role"] == "user" else "model",
                              "parts": [{"text": m["content"]}]} for m in safe_messages],
                "generationConfig": {"maxOutputTokens": 900, "temperature": 0.4}}
        endpoint = "https://generativelanguage.googleapis.com/v1beta/models/" + model + ":generateContent"
    else:
        headers["Authorization"] = "Bearer " + key
        chat_messages = [{"role": "system", "content": CHAT_SYSTEM}] + safe_messages
        body = {"model": model, "messages": chat_messages, "max_tokens": 900, "temperature": 0.4}
        if name == "cloudflare":
            account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
            if not account_id:
                return {"provider": name, "status": "skipped_missing_account_id"}
            endpoint = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/chat/completions"
        else:
            endpoint = cfg["endpoint"]
    started = time.monotonic()
    async with httpx.AsyncClient(timeout=httpx.Timeout(35.0, connect=8.0)) as client:
        response = await client.post(endpoint, headers=headers, json=body)
    elapsed_ms = int((time.monotonic() - started) * 1000)
    if response.status_code >= 400:
        _record_provider_metric(name, "provider_error", elapsed_ms)
        return {"provider": name, "status": "provider_error",
                "http_status": response.status_code,
                "retry_after_seconds": _retry_after_seconds(response),
                "message": "تعذر على مزود AI الرد. تحقق من المفتاح والنموذج والرصيد والحصة."}
    payload = response.json()
    usage = _normalized_usage(payload)
    if name == "gemini":
        answer = "\\n".join(
            part.get("text", "")
            for candidate in payload.get("candidates", [])
            for part in candidate.get("content", {}).get("parts", [])
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    else:
        answer = str((payload.get("choices") or [{}])[0].get("message", {}).get("content", ""))
    answer = answer.strip()
    if not answer:
        _record_provider_metric(name, "empty_response", elapsed_ms, usage)
        return {"provider": name, "status": "empty_response"}
    _record_provider_metric(name, "ok", elapsed_ms, usage)
    return {"provider": name, "status": "ok", "model": model, "reply": answer[:7000], "usage": usage}
