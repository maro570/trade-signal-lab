"""Optional AI review adapters. LLM output is advisory only and never changes a signal.
No credentials or candle history are logged or returned.
"""
from __future__ import annotations
import asyncio, ipaddress, json, os, re, time
from typing import Any
from urllib.parse import urlsplit, urlunsplit
import httpx

PROVIDERS = {
    "gemini": {"env": "GEMINI_API_KEY", "default_model": "gemini-3.8-flash", "endpoint": "https://generativelanguage.googleapis.com/v1beta/models"},
    "groq": {"env": "GROQ_API_KEY", "default_model": "openai/gpt-oss-20b", "endpoint": "https://api.groq.com/openai/v1/chat/completions"},
    "cloudflare": {"env": "CLOUDFLARE_API_TOKEN", "default_model": "@cf/zai-org/glm-4.7-flash", "endpoint": ""},
    "zai": {"env": "ZAI_API_KEY", "default_model": "glm-4.7-flash", "endpoint": "https://api.z.ai/api/paas/v4/chat/completions"},
    "freellmapi": {"env": "FREELLMAPI_API_KEY", "default_model": "auto", "endpoint": ""},
}


def _freellmapi_base_url() -> str:
    """Validate the server-side FreeLLMAPI OpenAI-compatible base URL."""
    raw = os.getenv("FREELLMAPI_BASE_URL", "").strip()
    if not raw or len(raw) > 500:
        raise ValueError("invalid_freellmapi_base_url")
    parsed = urlsplit(raw)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("invalid_freellmapi_base_url")
    try:
        parsed.port  # Force validation of malformed/out-of-range ports.
    except ValueError as exc:
        raise ValueError("invalid_freellmapi_base_url") from exc
    try:
        loopback = parsed.hostname.lower() == "localhost" or ipaddress.ip_address(parsed.hostname).is_loopback
    except ValueError:
        loopback = parsed.hostname.lower() == "localhost"
    if parsed.scheme != "https" and not loopback:
        raise ValueError("freellmapi_https_required_for_remote_gateway")
    path = parsed.path.rstrip("/")
    if not path.endswith("/v1"):
        path += "/v1"
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def _apply_cloudflare_gateway(headers: dict[str, str]) -> bool:
    """Return True when the configured AI Gateway should be used."""
    gateway_id = os.getenv("CLOUDFLARE_AI_GATEWAY_ID", "").strip()
    if not gateway_id:
        return False
    if len(gateway_id) > 64 or not re.fullmatch(r"[a-z0-9_]+(?:-[a-z0-9_]+)*", gateway_id):
        raise ValueError("invalid_cloudflare_ai_gateway_id")
    headers["cf-aig-gateway-id"] = gateway_id
    return True


def _cloudflare_result(payload: dict[str, Any]) -> dict[str, Any]:
    """Unwrap Cloudflare's standard API envelope for direct Workers AI calls."""
    result = payload.get("result")
    return result if isinstance(result, dict) else payload


def _extract_cloudflare_text(payload: dict[str, Any]) -> str:
    """Accept both OpenAI-compatible AI Gateway and direct Workers AI responses."""
    result = _cloudflare_result(payload)
    choices = result.get("choices")
    if isinstance(choices, list) and choices:
        message = choices[0].get("message", {}) if isinstance(choices[0], dict) else {}
        if isinstance(message, dict) and isinstance(message.get("content"), str):
            return message["content"]
    for key in ("response", "output_text", "generated_text"):
        value = result.get(key)
        if isinstance(value, str):
            return value
    return ""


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
    "A Real profile is optional for Demo readiness while Real execution is not explicitly enabled; "
    "its absence is informational, not a Demo blocker. Distinguish configured strategy/engine definitions "
    "from missing closed-trade performance evidence. A broker HTTP 5xx indicates a failed upstream request, "
    "not proof that every broker service is globally unavailable. "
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
    "freellmapi": "بوابة نماذج احتياطية متوافقة مع OpenAI؛ تستخدم فقط بعد تفعيلها صراحةً وبمفتاح الخادم.",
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
            "freellmapi": "You are a pooled-model gateway fallback. Audit only the supplied operational snapshot and report uncertainty; do not discuss market direction.",
        }[name]
        return SUPERVISOR_SYSTEM + " Assigned role: " + role
    role = {
        "gemini": "You are the lead technical market analyst. Assess the supplied indicators, regime, direction, and timeframe context. State what supports or weakens the engine view.",
        "groq": "You are the rapid independent signal checker. Check internal consistency, obvious contradictions, stale or missing inputs, and immediate risk flags.",
        "cloudflare": "You are the second independent market reviewer. Challenge the initial interpretation, consider a plausible alternative reading, and identify evidence that would invalidate the bias.",
        "zai": "You are the senior critical reviewer. Audit the prior technical conclusion for hidden assumptions, conflicting evidence, and reasons to abstain; be conservative and favor neutral when evidence is incomplete.",
        "freellmapi": "You are a pooled-model backup reviewer. Independently check the supplied technical snapshot for missing evidence, contradictions, and reasons to abstain.",
    }[name]
    return SYSTEM + " Assigned role: " + role


def provider_status() -> dict[str, Any]:
    result={}
    for name,cfg in PROVIDERS.items():
        configured = bool(os.getenv(cfg["env"], "").strip())
        model_env = "CLOUDFLARE_AI_MODEL" if name == "cloudflare" else name.upper()+"_MODEL"
        result[name]={"configured": configured,
                      "model": os.getenv(model_env, cfg["default_model"]),
                      "execution":"advisory_only",
                      "metrics": provider_metrics().get(name, {"requests": 0, "successes": 0, "failures": 0,
                          "input_tokens": 0, "output_tokens": 0, "total_tokens": 0,
                          "last_latency_ms": None, "last_status": "not_called"}),
                      "metrics_scope": "process_since_restart"}
        if name == "freellmapi":
            try:
                result[name]["base_url"] = _freellmapi_base_url()
                result[name]["endpoint_configured"] = True
            except ValueError:
                result[name]["base_url"] = None
                result[name]["endpoint_configured"] = False
            result[name]["configured"] = configured and result[name]["endpoint_configured"]
        if name=="cloudflare":
            result[name]["account_id_configured"]=bool(os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip())
            result[name]["gateway_id"] = os.getenv("CLOUDFLARE_AI_GATEWAY_ID", "").strip() or None
            result[name]["configured"] = configured and result[name]["account_id_configured"]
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


def extract_json_object(text: str) -> dict[str, Any]:
    """The first JSON object in a provider's answer, fences and prose included.

    Free-tier models routinely wrap their answer in a sentence or a fenced block, and
    demanding that the whole reply be JSON turned every one of those into a failure:
    groq and zai were both failing on this while answering fine.
    """
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("AI provider returned an empty answer")
    for candidate in (raw, raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()):
        try:
            data = json.loads(candidate)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    start = raw.find("{")
    while start != -1:
        depth = 0
        for index in range(start, len(raw)):
            char = raw[index]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    try:
                        data = json.loads(raw[start:index + 1])
                    except Exception:
                        break
                    if isinstance(data, dict):
                        return data
                    break
        start = raw.find("{", start + 1)
    raise ValueError("AI provider did not return valid JSON")


def _validate_review(text: str) -> dict[str, Any]:
    data = extract_json_object(text)
    bias = str(data.get("bias", "")).strip().lower()
    if bias not in {"bullish", "bearish", "neutral"}:
        raise ValueError("invalid AI bias")
    data["bias"] = bias
    risk = str(data.get("risk_level", data.get("severity", ""))).strip().lower()
    if risk not in {"low", "medium", "high"}:
        raise ValueError("invalid AI risk level")
    data["risk_level"] = risk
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
    review_snapshot = snapshot
    user="Review this sanitized technical snapshot. It is not a request to execute or place a trade:\n"+json.dumps(review_snapshot, ensure_ascii=False, allow_nan=False)
# The answer shape belongs to the question, not to the provider. A caller that asks a
# different question passes its own schema; anything else would force gemini to answer
# the supervisor review's bias/risk fields to a yes-or-no veto question.
REVIEW_SCHEMA = {"type": "object", "properties": {
    "bias": {"type": "string", "enum": ["bullish", "bearish", "neutral"]},
    "risk_level": {"type": "string", "enum": ["low", "medium", "high"]},
    "red_flags": {"type": "array", "items": {"type": "string"}},
    "missing_data": {"type": "array", "items": {"type": "string"}},
    "summary": {"type": "string"}},
    "required": ["bias", "risk_level", "red_flags", "missing_data", "summary"]}

VERDICT_SCHEMA = {"type": "object", "properties": {
    "verdict": {"type": "string", "enum": ["approve", "veto"]},
    "reason": {"type": "string"}},
    "required": ["verdict", "reason"]}


def request_spec(name: str, instructions: str, user: str,
                 schema: dict[str, Any] | None = None) -> dict[str, Any]:
    """Endpoint, headers and body for one provider, or a reason it cannot be called.

    Shared by the supervisor review and the trade veto so both speak to a provider the
    same way and a fix to one reaches the other. The JSON shape is the caller's: the
    review asks for its bias fields, the veto asks for a verdict.
    """
    if name not in PROVIDERS:
        return {"status": "unsupported_provider"}
    cfg = PROVIDERS[name]
    key = os.getenv(cfg["env"], "").strip()
    if not key:
        return {"status": "skipped_no_api_key"}
    model = os.getenv("CLOUDFLARE_AI_MODEL" if name == "cloudflare" else name.upper() + "_MODEL", cfg["default_model"])
    headers = {"Content-Type": "application/json"}
    if name == "cloudflare":
        account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
        if not account_id:
            return {"status": "skipped_missing_account_id"}
        headers["Authorization"] = "Bearer " + key
        messages = [{"role": "system", "content": instructions}, {"role": "user", "content": user}]
        if _apply_cloudflare_gateway(headers):
            endpoint = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/chat/completions"
            body = {"model": model, "temperature": 0, "messages": messages}
        else:
            endpoint = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}"
            body = {"messages": messages, "temperature": 0}
    elif name == "gemini":
        endpoint = "https://generativelanguage.googleapis.com/v1beta/interactions"
        headers["x-goog-api-key"] = key
        body = {"model": model, "system_instruction": instructions, "input": user,
                "response_format": {"type": "text", "mime_type": "application/json",
                                    "schema": schema or REVIEW_SCHEMA}}
    elif name == "freellmapi":
        endpoint = _freellmapi_base_url() + "/chat/completions"
        headers["Authorization"] = "Bearer " + key
        body = {"model": model, "temperature": 0,
                "messages": [{"role": "system", "content": instructions},
                             {"role": "user", "content": user}],
                "max_tokens": 500}
    else:
        endpoint = cfg["endpoint"]
        headers["Authorization"] = "Bearer " + key
        body = {"model": model, "temperature": 0,
                "messages": [{"role": "system", "content": instructions},
                             {"role": "user", "content": user}],
                "max_tokens": 500}
    return {"endpoint": endpoint, "headers": headers, "body": body, "model": model}


def extract_text(name: str, payload: dict[str, Any]) -> str:
    response_payload = _cloudflare_result(payload) if name == "cloudflare" else payload
    return (_extract_gemini(payload) if name == "gemini" else
            _extract_cloudflare_text(payload) if name == "cloudflare" else
            str((response_payload.get("choices") or [{}])[0].get("message", {}).get("content", "")))


async def ask_text(name: str, instructions: str, user: str, *, timeout: float = 20.0,
                   max_tokens: int = 300, schema: dict[str, Any] | None = None) -> dict[str, Any]:
    """One short answer from one provider, returned as text and never interpreted here."""
    spec = request_spec(name, instructions, user, schema=schema)
    if "status" in spec:
        return spec
    body = dict(spec["body"])
    if "max_tokens" in body:
        body["max_tokens"] = max_tokens
    started = time.monotonic()
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=8.0)) as client:
        response = await client.post(spec["endpoint"], headers=spec["headers"], json=body)
    elapsed_ms = int((time.monotonic() - started) * 1000)
    if response.status_code >= 400:
        _record_provider_metric(name, "provider_error", elapsed_ms)
        return {"provider": name, "status": "provider_error", "http_status": response.status_code,
                "retry_after_seconds": _retry_after_seconds(response)}
    payload = response.json()
    text = extract_text(name, payload)
    _record_provider_metric(name, "ok", elapsed_ms, _normalized_usage(
        _cloudflare_result(payload) if name == "cloudflare" else payload))
    return {"provider": name, "status": "ok", "text": text, "model": spec["model"],
            "max_tokens": max_tokens}


async def review_with_provider(name: str, snapshot: dict[str, Any],
                               system_prompt: str | None = None) -> dict[str, Any]:
    if name not in PROVIDERS: raise ValueError("unsupported AI provider")
    cfg=PROVIDERS[name]
    instructions = system_prompt or SYSTEM
    review_snapshot = snapshot
    user="Review this sanitized technical snapshot. It is not a request to execute or place a trade:\n"+json.dumps(review_snapshot, ensure_ascii=False, allow_nan=False)
    spec = request_spec(name, instructions, user)
    if "status" in spec:
        return {"provider": name, "configured": False, "status": spec["status"]}
    endpoint, headers, body, model = spec["endpoint"], spec["headers"], spec["body"], spec["model"]
    started = time.monotonic()
    # Cloudflare Workers AI answered at 45.1 s on this container and was cut off by a
    # 45 s read timeout every time, so its timeouts were ours rather than theirs.
    read_timeout = 90.0 if name == "cloudflare" else 45.0
    async with httpx.AsyncClient(timeout=httpx.Timeout(read_timeout, connect=8.0)) as client:
        response = await client.post(endpoint, headers=headers, json=body)
    elapsed_ms = int((time.monotonic() - started) * 1000)
    if response.status_code >= 400:
        _record_provider_metric(name, "provider_error", elapsed_ms)
        return {"provider": name, "configured": True, "status": "provider_error",
                "http_status": response.status_code,
                "retry_after_seconds": _retry_after_seconds(response),
                "message": "Check provider model, API key, billing and quota. Response body is intentionally not exposed."}
    payload = response.json()
    response_payload = _cloudflare_result(payload) if name == "cloudflare" else payload
    usage = _normalized_usage(response_payload)
    output = (_extract_gemini(payload) if name == "gemini" else
              _extract_cloudflare_text(payload) if name == "cloudflare" else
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
    if name not in PROVIDERS:
        raise ValueError("unsupported AI chat provider")
    cfg = PROVIDERS[name]
    key = os.getenv(cfg["env"], "").strip()
    if not key:
        return {"provider": name, "status": "skipped_no_api_key"}
    model = os.getenv("CLOUDFLARE_AI_MODEL" if name == "cloudflare" else name.upper() + "_MODEL", cfg["default_model"])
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
    elif name == "cloudflare":
        account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
        if not account_id:
            return {"provider": name, "status": "skipped_missing_account_id"}
        headers["Authorization"] = "Bearer " + key
        chat_messages = [{"role": "system", "content": CHAT_SYSTEM}] + safe_messages
        if _apply_cloudflare_gateway(headers):
            endpoint = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/chat/completions"
            body = {"model": model, "messages": chat_messages, "temperature": 0.4}
        else:
            # Use direct Workers AI when no gateway is configured; this stays within
            # the Workers AI daily free allocation and avoids Unified Billing credits.
            endpoint = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}"
            body = {"messages": chat_messages, "temperature": 0.4}
    elif name == "freellmapi":
        headers["Authorization"] = "Bearer " + key
        chat_messages = [{"role": "system", "content": CHAT_SYSTEM}] + safe_messages
        body = {"model": model, "messages": chat_messages, "temperature": 0.4, "max_tokens": 900}
        endpoint = _freellmapi_base_url() + "/chat/completions"
    else:
        headers["Authorization"] = "Bearer " + key
        chat_messages = [{"role": "system", "content": CHAT_SYSTEM}] + safe_messages
        body = {"model": model, "messages": chat_messages, "temperature": 0.4, "max_tokens": 900}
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
    response_payload = _cloudflare_result(payload) if name == "cloudflare" else payload
    usage = _normalized_usage(response_payload)
    if name == "gemini":
        answer = "\n".join(
            part.get("text", "")
            for candidate in payload.get("candidates", [])
            for part in candidate.get("content", {}).get("parts", [])
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    elif name == "cloudflare":
        answer = _extract_cloudflare_text(payload)
    else:
        answer = str((payload.get("choices") or [{}])[0].get("message", {}).get("content", ""))
    answer = answer.strip()
    if not answer:
        _record_provider_metric(name, "empty_response", elapsed_ms, usage)
        return {"provider": name, "status": "empty_response"}
    _record_provider_metric(name, "ok", elapsed_ms, usage)
    return {"provider": name, "status": "ok", "model": model, "reply": answer[:7000], "usage": usage}
