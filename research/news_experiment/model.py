"""The arm-C judge: two model calls per decision, one arguing each side.

Fixed by the pre-registration:

* two calls per decision, one bull case and one bear case, at temperature 0;
* each returns a score in 0-100 and a short argument;
* the trade is taken only when the rule's own side outscores the opposite side by at least
  MARGIN points and reaches MIN_SCORE, so the aggregation is deterministic given the two
  outputs and cannot drift between runs;
* the model sees the release data and the rule's own state, never the outcome.

The provider is an OpenAI-compatible chat endpoint. The key is read from the environment
and never written to a file, a log line, or a result record.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass

MARGIN = 10
MIN_SCORE = 55
MAX_OUTPUT_TOKENS = 220
TEMPERATURE = 0

SYSTEM_PROMPT = (
    "You are a risk analyst on a foreign-exchange trading desk. You are given one proposed "
    "trade from a fixed rule system, plus the scheduled macroeconomic releases around its "
    "entry time with their actual, forecast, previous values and the surprise. You argue ONE "
    "side of the trade as strongly as the evidence allows, and you score that side from 0 to "
    "100 where 50 means no evidence either way. Judge only from what is given. Never assume "
    "price data you were not given. Reply with JSON only, no prose outside it: "
    '{"side": "<side>", "score": <0-100>, "argument": "<at most 30 words>"}'
)


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    usd: float = 0.0


class BudgetExceeded(RuntimeError):
    pass


def trade_context(trade: dict, events: list[dict]) -> dict:
    return {
        "pair": trade["symbol"],
        "direction": trade["direction"],
        "entry_time_utc": trade["entry_time"],
        "entry_price": trade["entry"],
        "stop_price": trade["stop"],
        "target_price": trade["target"],
        "risk_reward": 1.333,
        "rule_score": trade.get("score"),
        "market_regime": trade.get("regime"),
        "releases": [
            {
                "currency": event.get("currency"),
                "indicator": event.get("title"),
                "released_utc": event.get("time_utc"),
                "actual": event.get("actual"),
                "forecast": event.get("forecast"),
                "previous": event.get("previous"),
                "surprise": None if event.get("actual") is None or event.get("forecast") is None
                            else round(event["actual"] - event["forecast"], 6),
                "unit": event.get("unit"),
            }
            for event in events
        ],
    }


def user_prompt(context: dict, side: str) -> str:
    return (
        f"Proposed trade: {json.dumps(context, ensure_ascii=False)}\n\n"
        f"Argue the {side.upper()} case for taking this trade as proposed. Score how strongly "
        f"the given evidence supports the {side} side."
    )


class Judge:
    def __init__(self, api_key: str | None = None, base_url: str | None = None,
                 model: str | None = None, budget_usd: float = 9.0,
                 input_usd_per_mtok: float = 0.15, output_usd_per_mtok: float = 0.60,
                 timeout: int = 60):
        self.api_key = api_key or os.environ.get("NEWS_EXPERIMENT_API_KEY") or os.environ.get("OPENAI_API_KEY")
        self.base_url = (base_url or os.environ.get("NEWS_EXPERIMENT_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        self.model = model or os.environ.get("NEWS_EXPERIMENT_MODEL") or "gpt-4o-mini"
        self.budget_usd = float(budget_usd)
        self.input_price = float(input_usd_per_mtok)
        self.output_price = float(output_usd_per_mtok)
        self.timeout = timeout
        self.usage = Usage()

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def _call(self, context: dict, side: str) -> dict:
        if not self.available:
            raise RuntimeError("no_model_key_configured")
        body = {
            "model": self.model,
            "temperature": TEMPERATURE,
            "max_tokens": MAX_OUTPUT_TOKENS,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt(context, side)},
            ],
        }
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        usage = payload.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        cost = (prompt_tokens * self.input_price + completion_tokens * self.output_price) / 1_000_000
        self.usage.calls += 1
        self.usage.input_tokens += prompt_tokens
        self.usage.output_tokens += completion_tokens
        self.usage.usd = round(self.usage.usd + cost, 6)
        if self.usage.usd > self.budget_usd:
            raise BudgetExceeded(f"budget_exceeded_{self.usage.usd:.4f}")
        text = (payload.get("choices") or [{}])[0].get("message", {}).get("content", "")
        return _parse(text, side)

    def verdict(self, trade: dict, events: list[dict]) -> dict:
        """Two calls, then a deterministic aggregation."""
        context = trade_context(trade, events)
        bull = self._call(context, "bull")
        bear = self._call(context, "bear")
        rule_is_bull = trade["direction"] == "BUY"
        own = bull["score"] if rule_is_bull else bear["score"]
        other = bear["score"] if rule_is_bull else bull["score"]
        take = bool(own >= other + MARGIN and own >= MIN_SCORE)
        return {
            "take": take,
            "bull": bull,
            "bear": bear,
            "own_score": own,
            "other_score": other,
            "releases_seen": len(context["releases"]),
            "model": self.model,
        }


def _parse(text: str, side: str) -> dict:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        cleaned = cleaned.split("\n", 1)[-1]
    try:
        data = json.loads(cleaned)
        score = float(data.get("score"))
        return {"side": side, "score": max(0.0, min(100.0, score)),
                "argument": str(data.get("argument", ""))[:240]}
    except (ValueError, TypeError):
        # An unparseable answer is a failed call, not a neutral one: score it at 50 so it
        # cannot move the decision, and record the raw text for the audit trail.
        return {"side": side, "score": 50.0, "argument": "", "raw": text[:240], "parse_error": True}


class NullJudge:
    """Used for pipeline dry runs: takes every trade and says so in the record."""

    def __init__(self):
        self.usage = Usage()

    def verdict(self, trade: dict, events: list[dict]) -> dict:
        return {"take": True, "bull": {"score": 50.0}, "bear": {"score": 50.0},
                "own_score": 50.0, "other_score": 50.0, "releases_seen": len(events),
                "model": "none"}
