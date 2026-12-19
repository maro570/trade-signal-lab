import os
import logging
import asyncio
import time
import json
import hmac
import hashlib
import base64
import tempfile
from pathlib import Path
from typing import List, Optional, Dict, Any
import httpx
from dotenv import load_dotenv
load_dotenv()  # Load backend/.env before modules that read environment at import time.
from fastapi import FastAPI, HTTPException, Response, Header, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, model_validator
from cryptography.fernet import Fernet
import math
import re
import traceback
from datetime import datetime, timezone, timedelta
from urllib.parse import urlsplit
from indicators import calculate_indicators, calculate_indicator_series, detect_divergences
from advanced import (classify_regime, risk_decision, monte_carlo_risk)
from ai_advisors import (provider_status as ai_provider_status, review_with_provider,
    chat_with_provider, compact_chat_messages, provider_system_prompt, PROVIDER_ROLES)
import ai_provider_router
import strategy_config_store
import engine_config_store
import ai_supervisor
import agent_orchestrator
import learning_approval_store
import local_ai_runtime
import demo_history_sync
import demo_order_history_sync
import real_history_sync
import real_order_history_sync
import research_evidence_store
from model_registry import model_registry
from app_version import API_VERSION
from health_routes import router as health_router
from model_routes import router as model_router
from security import install_security
from auth_tokens import live_arming_authorized as _live_arming_authorized, admin_authorized as _admin_authorized, admin_token_matches as _admin_token_matches, live_confirmation_matches as _live_confirmation_matches, admin_token_configured as _admin_token_configured, live_confirmation_configured as _live_confirmation_configured, admin_token_value as _admin_token_value, live_confirmation_value as _live_confirmation_value
from exness_api import ExnessReadOnlyClient, ExnessConfigError, ExnessAPIError, configuration_status
from exness_universe import classify_instrument
import candle_cache
from timeframe_catalog import (TIMEFRAMES, TIMEFRAME_SECONDS, EXNESS_CANDLE_TIMEFRAMES,
                               scan_timeframes)
from exness_live import ExnessLiveClient
from live_execution_store import (reserve_request, update_request, recent_requests, unresolved_requests,
    record_execution_quote, record_execution_fill, execution_cost_observations,
    execution_fill_for_position)
from exness_profiles import save_profile as save_exness_profile, get_profile as get_exness_profile, profile_status as exness_profile_status
import auto_live
import daily_loss_guard
import control_bridge
import instance_guard

app = FastAPI(title="Trade Signal Lab API", version=API_VERSION)

@app.on_event("startup")
async def _acquire_backend_instance_lock():
    """Prevent duplicate backend processes from racing on shared journals and workers."""
    instance_guard.acquire_instance_lock()


@app.on_event("shutdown")
async def _release_backend_instance_lock():
    instance_guard.release_instance_lock()

# Compress larger JSON responses (candles, research reports) to cut mobile data use and latency.
from starlette.middleware.gzip import GZipMiddleware
app.add_middleware(GZipMiddleware, minimum_size=1024)
install_security(app)
app.include_router(control_bridge.router)
app.include_router(health_router)
app.include_router(model_router)


def _exception_stack_signature(exc: BaseException | None) -> str:
    """Return a short source-only traceback fingerprint; never persist exception text."""
    if exc is None or exc.__traceback__ is None:
        return ""
    frames = traceback.extract_tb(exc.__traceback__)
    return "|".join(
        f"{Path(frame.filename).name}:{frame.name}:{frame.lineno}"
        for frame in frames[-4:]
    )[:500]


def _record_server_error_event(request: Request, error_type: str, http_status: int,
                              exc: Exception | None = None,
                              diagnostic_summary: str | None = None) -> None:
    """Persist sanitized, actionable server failure metadata without secrets or query strings."""
    try:
        route = request.scope.get("route")
        component = getattr(route, "path", None) or "unmatched_route"
        mode = request.path_params.get("account_mode") if isinstance(request.path_params, dict) else None
        account_mode = mode if mode in {"demo", "real"} else "system"
        stack_signature = _exception_stack_signature(exc)
        ai_supervisor.record_event(
            event_id=f"http-error:{time.time_ns()}",
            account_mode=account_mode,
            event_type="exception",
            payload={"component": str(component)[:120],
                     "request_method": str(request.method)[:12],
                     "request_path": str(request.url.path)[:180],
                     "error_type": str(error_type)[:80],
                     "http_status": int(http_status),
                     "stack_signature": stack_signature,
                     **({"edge_request_id": str(request.headers.get("x-tsl-request-id", ""))[:100]}
                        if request.headers.get("x-tsl-request-id") else {}),
                     **({"diagnostic_summary": str(diagnostic_summary)[:360]}
                        if diagnostic_summary else {}),
                     "status": "server_error",
                     "reason": "server_returned_http_5xx"},
        )
        # Mark the request only after the detailed event was persisted. The
        # middleware must not append a second, context-free 5xx event.
        request.state.server_error_event_recorded = True
    except Exception:
        # Diagnostics must never replace or mask the original API response.
        logging.exception("Could not persist sanitized server error event")


@app.middleware("http")
async def capture_server_errors(request: Request, call_next):
    try:
        response = await call_next(request)
    except Exception as exc:
        _record_server_error_event(request, type(exc).__name__, 500, exc)
        raise
    if response.status_code >= 500 and not getattr(request.state, "server_error_event_recorded", False):
        _record_server_error_event(request, "http_5xx_response", response.status_code)
    return response


def _request_uses_https(request: Request) -> bool:
    """Trust forwarded HTTPS only when the request carries the shared edge secret."""
    if request.url.scheme.lower() == "https":
        return True
    trusted = os.getenv("TSL_TRUST_PROXY_HEADERS", "false").strip().lower() in {"1", "true", "yes", "on"}
    expected = os.getenv("TSL_EDGE_ORIGIN_SECRET", "").strip()
    supplied = request.headers.get("x-tsl-edge-secret", "").strip()
    if not trusted or len(expected) < 32 or not supplied or not hmac.compare_digest(supplied, expected):
        return False
    forwarded = request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower()
    return forwarded == "https"


INTERVALS = TIMEFRAME_SECONDS
MONITOR_AI_CACHE: Dict[str, tuple[float, dict]] = {}
_AUTO_SCAN_UNIVERSE_CACHE: Dict[str, tuple[float, list[str]]] = {}
_EXNESS_UNIVERSE_AUDIT_CACHE: Dict[str, tuple[float, dict]] = {}

def _raise_exness_api_http_error(exc: Exception, detail_prefix: str = "") -> None:
    """Map Exness throttling to HTTP 429 consistently across every account and route."""
    message = str(exc)
    if isinstance(exc, ExnessAPIError) and (
        "HTTP 429" in message or "cooldown active" in message.lower()
    ):
        match = re.search(r"retry_after_seconds=(\d+)", message)
        retry_after = max(1, min(3600, int(match.group(1)))) if match else 30
        raise HTTPException(
            status_code=429,
            detail="Exness rate limit active; retry after the indicated delay.",
            headers={"Retry-After": str(retry_after)},
        ) from None
    raise HTTPException(
        status_code=502,
        detail=f"{detail_prefix}{message}",
    ) from None

_ai_supervisor_task: Optional[asyncio.Task] = None


ENGINE_INDICATOR_SUPPORT = {
    "SMA": "implemented", "EMA": "implemented", "Parabolic": "implemented",
    "MACD": "implemented", "RSI": "implemented", "Bollinger Bands": "implemented",
    "Ichimoku Cloud": "implemented", "Stochastic Oscillator": "implemented",
    "DeMarker": "implemented", "Alligator": "implemented", "Aroon": "implemented",
    "BearsPower": "implemented", "BullsPower": "implemented", "CCI": "implemented",
    "Rate of change": "implemented", "Detrended Price Oscillator": "implemented",
    "Williams %R": "implemented", "Gator": "implemented",
    "Average Directional Index": "implemented", "Awesome Oscillator": "implemented",
    "Momentum": "implemented", "ZigZag": "partial_research_only",
    "WMA": "implemented", "Bill Williams' fractals": "implemented",
    "Stochastic RSI": "implemented", "Pivot Points": "implemented_rolling_20_candles",
    "Inverse Bollinger": "implemented", "Donchian Channel": "implemented",
    "Moon Phases Indicator": "visual_only_not_used_for_signals",
    "Volumes": "conditional_requires_volume_data", "Supertrend": "implemented_approximation",
    "Average True Range": "implemented", "Keltner Channel": "implemented"
}

class Candle(BaseModel):
    datetime: Optional[str] = None
    timestamp: Optional[int] = None
    open: float
    high: float
    low: float
    close: float
    volume: Optional[float] = None

    @model_validator(mode="after")
    def validate_market_values(self):
        values = [self.open, self.high, self.low, self.close]
        if self.volume is not None:
            values.append(self.volume)
        if not all(math.isfinite(value) for value in values):
            raise ValueError("Candle prices and volume must be finite numbers")
        if self.high < max(self.open, self.close, self.low) or self.low > min(self.open, self.close, self.high):
            raise ValueError("Invalid OHLC candle geometry")
        if self.volume is not None and self.volume < 0:
            raise ValueError("Candle volume cannot be negative")
        if self.timestamp is not None and self.timestamp <= 0:
            raise ValueError("Candle timestamp must be a positive Unix timestamp")
        return self


def _validate_request_candles(candles):
    timestamps = [c.timestamp for c in candles]
    if any(ts is not None for ts in timestamps):
        if any(ts is None for ts in timestamps):
            raise ValueError("Provide timestamps for every candle or omit them for every candle")
        if any(b <= a for a, b in zip(timestamps, timestamps[1:])):
            raise ValueError("Candle timestamps must be strictly increasing")
    return candles

class AnalyzeRequest(BaseModel):
    symbol: str
    timeframe: str
    mode: str = "forex"  # forex | fixed_time
    account_mode: str = "demo"
    candles: List[Candle] = Field(min_length=50)

    @model_validator(mode="after")
    def validate_request(self):
        if self.timeframe not in INTERVALS:
            raise ValueError(f"Supported timeframes: {', '.join(TIMEFRAMES)}")
        if self.mode not in {"forex", "fixed_time"}:
            raise ValueError("mode must be forex or fixed_time")
        if self.account_mode not in {"demo", "real"}:
            raise ValueError("account_mode must be demo or real")
        if not self.symbol.strip():
            raise ValueError("symbol cannot be blank")
        _validate_request_candles(self.candles)
        return self




class HistoricalValidationRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    timeframe: str
    market: str = "forex"
    account_mode: str = "demo"
    candles: List[Candle] = Field(min_length=120, max_length=2000)
    split_ratio: float = Field(default=0.6, ge=0.5, le=0.85)
    round_trip_cost_bps: Optional[float] = Field(default=None, ge=0.0, le=500.0)

    @model_validator(mode="after")
    def validate_historical_request(self):
        if self.timeframe not in INTERVALS:
            raise ValueError("Unsupported timeframe")
        if self.market not in {"forex", "metals", "energies", "indices", "crypto"}:
            raise ValueError("Unsupported historical market")
        if self.account_mode not in {"demo", "real"}:
            raise ValueError("account_mode must be demo or real")
        if not self.symbol.strip():
            raise ValueError("symbol cannot be blank")
        _validate_request_candles(self.candles)
        if any(c.timestamp is None for c in self.candles):
            raise ValueError("historical candles require timestamps")
        if self.round_trip_cost_bps is None:
            raise ValueError("historical round-trip cost must be supplied explicitly; estimates are not inferred")
        return self


class MultiTimeframeRequest(BaseModel):
    symbol: str
    mode: str = "forex"
    primary_timeframe: str = "1m"
    candles_by_timeframe: Dict[str, List[Candle]]

    @model_validator(mode="after")
    def validate_multi(self):
        if self.mode not in {"forex", "fixed_time"}: raise ValueError("mode must be forex or fixed_time")
        if self.primary_timeframe not in INTERVALS: raise ValueError("unsupported primary timeframe")
        if self.primary_timeframe not in self.candles_by_timeframe: raise ValueError("primary timeframe candles are required")
        for tf, candles in self.candles_by_timeframe.items():
            if tf not in INTERVALS: raise ValueError(f"unsupported timeframe: {tf}")
            if len(candles) < 60: raise ValueError(f"{tf} requires at least 60 candles")
            _validate_request_candles(candles)
        return self


class RiskCheckRequest(BaseModel):
    day_pnl: float = 0.0
    loss_streak: int = 0
    trades_today: int = 0
    daily_loss_limit: float = 10.0
    max_loss_streak: int = 3
    max_trades: int = 20


class MonteCarloRiskRequest(BaseModel):
    account_mode: str = "demo"
    trade_returns: List[float] = Field(min_length=1, max_length=10000)
    starting_balance: float = Field(default=1000.0, gt=0)
    simulations: int = Field(default=1000, ge=100, le=5000)
    trades_per_path: Optional[int] = Field(default=None, ge=1, le=10000)
    seed: int = Field(default=42, ge=42, le=42)

    @model_validator(mode="after")
    def validate_monte_carlo_request(self):
        if self.account_mode != "demo":
            raise ValueError("monte_carlo_accepts_demo_returns_only")
        if any(not math.isfinite(value) for value in self.trade_returns):
            raise ValueError("monte_carlo_returns_must_be_finite")
        return self


class VisionReconstructionRequest(BaseModel):
    capture_confirmed: bool
    image_base64: str = Field(min_length=100, max_length=12000000)
    roi: Dict[str, float]
    price_at_top: float
    price_at_bottom: float
    timeframe: str
    rightmost_timestamp: int
    bullish_color: str
    bearish_color: str
    max_candles: int = Field(default=120, ge=60, le=300)
    color_tolerance: float = Field(default=65.0, ge=20.0, le=130.0)

    @model_validator(mode="after")
    def validate_vision_request(self):
        if not self.capture_confirmed:
            raise ValueError("User screen-capture consent is required")
        if self.timeframe not in INTERVALS:
            raise ValueError(f"Supported timeframes: {', '.join(TIMEFRAMES)}")
        return self


class ResearchEvidenceRequest(BaseModel):
    bundle: Dict[str, Any] = Field(default_factory=dict)


class AIReviewRequest(BaseModel):
    analysis: AnalyzeRequest
    providers: List[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_providers(self):
        allowed = set(ai_provider_router.PROVIDER_ORDER)
        if len(set(self.providers)) != len(self.providers) or any(p not in allowed for p in self.providers):
            raise ValueError("providers must be a unique list of supported AI providers; an empty list uses the quota-aware router")
        return self


class AIChatMessage(BaseModel):
    role: str
    content: str = Field(min_length=1, max_length=4000)


class AIChatRequest(BaseModel):
    provider: str = "auto"
    messages: List[AIChatMessage] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def validate_chat(self):
        if self.provider not in {"auto", "local", *ai_provider_router.PROVIDER_ORDER}:
            raise ValueError("unsupported AI chat provider")
        if any(item.role not in {"user", "assistant"} for item in self.messages):
            raise ValueError("chat roles must be user or assistant")
        if self.messages[-1].role != "user":
            raise ValueError("last chat message must be from user")
        return self


class AIProviderConfigRequest(BaseModel):
    provider: str
    api_key: str = Field(min_length=20, max_length=512)

    @model_validator(mode="after")
    def validate_config(self):
        if self.provider not in {"gemini", "zai"}:
            raise ValueError("In-app configuration supports Gemini and Z.AI only")
        if self.api_key != self.api_key.strip() or any(ch.isspace() for ch in self.api_key):
            raise ValueError("API key must not contain whitespace")
        return self


class AIProviderTestRequest(BaseModel):
    provider: str

    @model_validator(mode="after")
    def validate_provider(self):
        if self.provider not in ai_provider_router.PROVIDER_ORDER:
            raise ValueError("unsupported AI provider")
        return self


class SupervisorEventRequest(BaseModel):
    event_id: str = Field(min_length=1, max_length=180)
    account_mode: str = "system"
    event_type: str
    occurred_at: Optional[str] = None
    payload: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_event(self):
        if self.account_mode not in {"system", "demo", "real"}:
            raise ValueError("account_mode must be system, demo or real")
        if self.event_type not in {"analysis", "ai_review", "server_health", "engine_health",
                                  "execution_status", "risk_gate", "reconciliation", "exception"}:
            raise ValueError("unsupported supervisor event_type")
        return self



class AnalysisResponse(BaseModel):
    symbol: str
    timeframe: str
    mode: str
    direction: str
    score: int
    reasons: List[str]
    data_source: str
    is_live_data: bool
    disclaimer: str
    regime: str = "unknown"
    quality: str = "accepted"
    strategies: List[str] = []
    risk_notes: List[str] = []
    indicator_values: Dict[str, Any] = Field(default_factory=dict)

def ema(values, period):
    alpha = 2.0 / (period + 1)
    out = []
    for x in values:
        out.append(x if not out else alpha*x + (1-alpha)*out[-1])
    return out

def rsi(values, period=14):
    diffs = [values[i]-values[i-1] for i in range(1, len(values))]
    if len(diffs) < period:
        return None
    gains = [max(x, 0.0) for x in diffs]
    losses = [max(-x, 0.0) for x in diffs]
    ag = sum(gains[:period])/period
    al = sum(losses[:period])/period
    for i in range(period, len(diffs)):
        ag = (ag*(period-1)+gains[i])/period
        al = (al*(period-1)+losses[i])/period
    return 100.0 if al == 0 else 100 - 100/(1+ag/al)

def macd(values):
    fast, slow = ema(values, 12), ema(values, 26)
    line = [a-b for a,b in zip(fast, slow)]
    signal = ema(line, 9)
    return line[-1], signal[-1]

def bollinger(values, period=20, mult=2):
    window = values[-period:]
    mean = sum(window)/period
    variance = sum((x-mean)**2 for x in window)/period
    sd = variance**0.5
    return mean-mult*sd, mean, mean+mult*sd

def atr(candles, period=14):
    trs = []
    for i, c in enumerate(candles):
        prev = candles[i-1].close if i else c.close
        trs.append(max(c.high-c.low, abs(c.high-prev), abs(c.low-prev)))
    return sum(trs[-period:])/min(period, len(trs))

def stochastic(candles, period=14):
    w = candles[-period:]
    lo, hi = min(x.low for x in w), max(x.high for x in w)
    return 50.0 if hi == lo else 100*(candles[-1].close-lo)/(hi-lo)

def adx(candles, period=14):
    if len(candles) < period + 2: return 0.0
    trs, plus, minus = [], [], []
    for i in range(1, len(candles)):
        cur, prev = candles[i], candles[i-1]
        up, down = cur.high-prev.high, prev.low-cur.low
        plus.append(max(up, 0.0) if up > down else 0.0)
        minus.append(max(down, 0.0) if down > up else 0.0)
        trs.append(max(cur.high-cur.low, abs(cur.high-prev.close), abs(cur.low-prev.close)))
    tr=sum(trs[-period:]) or 1e-12
    pdi=100*sum(plus[-period:])/tr; mdi=100*sum(minus[-period:])/tr
    return 100*abs(pdi-mdi)/max(pdi+mdi,1e-12)

def candle_patterns(cs):
    c=cs[-1]; body=abs(c.close-c.open); span=max(c.high-c.low,1e-12)
    upper=c.high-max(c.open,c.close); lower=min(c.open,c.close)-c.low
    out=[]
    if lower > body*2 and upper < body and c.close > c.open: out.append("bullish_pin_bar")
    if upper > body*2 and lower < body and c.close < c.open: out.append("bearish_pin_bar")
    if len(cs)>1:
        prev=cs[-2]
        if c.close>c.open and prev.close<prev.open and c.close>=prev.open and c.open<=prev.close: out.append("bullish_engulfing")
        if c.close<c.open and prev.close>prev.open and c.close<=prev.open and c.open>=prev.close: out.append("bearish_engulfing")
    if body/span < .1: out.append("doji")
    return out

def analyze(req: AnalyzeRequest, source="user_supplied", live=False):
    cs=req.candles; closes=[c.close for c in cs]
    # Reject malformed/implausible candles rather than manufacturing a signal.
    if any(c.high < max(c.open,c.close,c.low) or c.low > min(c.open,c.close,c.high) for c in cs):
        raise HTTPException(422, "Invalid OHLC candle geometry")
    gaps=[i for i in range(1,len(cs)) if cs[i].timestamp and cs[i-1].timestamp and cs[i].timestamp <= cs[i-1].timestamp]
    if gaps: raise HTTPException(422, "Candle timestamps must be strictly increasing")
    if len(cs)<60: raise HTTPException(422, "At least 60 candles are required for the low-risk strategy engine")
    e9,e21,e50=ema(closes,9)[-1],ema(closes,21)[-1],ema(closes,50)[-1]
    rv=rsi(closes); ml,ms=macd(closes); bb_lo,bb_mid,bb_hi=bollinger(closes)
    stoch=stochastic(cs); av=atr(cs); dx=adx(cs); pats=candle_patterns(cs)
    up=down=0; ur=[]; dr=[]; used=[]
    if e9>e21>e50: up+=18; ur.append("ترتيب EMA 9/21/50 صاعد"); used.append("EMA trend")
    elif e9<e21<e50: down+=18; dr.append("ترتيب EMA 9/21/50 هابط"); used.append("EMA trend")
    if ml>ms: up+=10; ur.append("MACD أعلى من خط الإشارة"); used.append("MACD momentum")
    elif ml<ms: down+=10; dr.append("MACD أسفل خط الإشارة"); used.append("MACD momentum")
    if rv is not None and 52<rv<68: up+=8; ur.append("RSI يؤكد الزخم الصاعد")
    elif rv is not None and 32<rv<48: down+=8; dr.append("RSI يؤكد الزخم الهابط")
    if stoch>60: up+=5; ur.append("Stochastic يؤيد الصعود")
    elif stoch<40: down+=5; dr.append("Stochastic يؤيد الهبوط")
    if closes[-1]>bb_mid: up+=4; ur.append("السعر فوق منتصف Bollinger")
    elif closes[-1]<bb_mid: down+=4; dr.append("السعر أسفل منتصف Bollinger")
    if "bullish_pin_bar" in pats or "bullish_engulfing" in pats: up+=8; ur.append("نموذج شموع صاعد")
    if "bearish_pin_bar" in pats or "bearish_engulfing" in pats: down+=8; dr.append("نموذج شموع هابط")
    prior=cs[-21:-1]; last=cs[-1]
    ph=max(c.high for c in prior); pl=min(c.low for c in prior)
    if last.high>ph and last.close<ph: down+=8; dr.append("سحب سيولة أعلى قمة ثم إغلاق لأسفل")
    if last.low<pl and last.close>pl: up+=8; ur.append("سحب سيولة أسفل قاع ثم إغلاق لأعلى")
    if last.close>ph: up+=10; ur.append("اختراق قمة آخر 20 شمعة")
    elif last.close<pl: down+=10; dr.append("كسر قاع آخر 20 شمعة")
    regime="trending" if dx>=25 else ("ranging" if dx<18 else "transition")
    risk=[]
    if dx>=25: used.append("ADX trend filter")
    else: risk.append("الاتجاه غير قوي؛ تجنب مطاردة الحركة")
    if rv is not None and (rv>=75 or rv<=25): risk.append("RSI في منطقة تشبع؛ يلزم تأكيد إضافي")
    if av<=0 or av/ max(closes[-1],1e-12) > .03: risk.append("تقلب مرتفع أو بيانات ATR غير طبيعية")
    if pats and "doji" in pats: risk.append("شمعة تردد؛ انتظر الإغلاق التالي")
    indicator_values = calculate_indicators(cs)
    advanced_regime = classify_regime(cs)
    indicator_values["Market_Regime_v1_3"] = advanced_regime["regime"]
    indicator_values["EMA_20_50_200_available"] = indicator_values.get("EMA_200") is not None
    if indicator_values.get("EMA_200") is not None:
        indicator_values["EMA_20_50_200_alignment"] = ("bullish" if indicator_values["EMA_20"] > indicator_values["EMA_50"] > indicator_values["EMA_200"] else "bearish" if indicator_values["EMA_20"] < indicator_values["EMA_50"] < indicator_values["EMA_200"] else "mixed")
    else:
        indicator_values["EMA_20_50_200_alignment"] = "insufficient_history"
    trend_alignment = indicator_values["EMA_20_50_200_alignment"]
    historical_series = calculate_indicator_series(cs)
    divergence = detect_divergences(cs, historical_series["rsi_14"])
    indicator_values["RSI_divergence"] = divergence["type"]
    if divergence["bullish"]:
        up += 5
        ur.append("انحراف إيجابي مؤكد بين قاع السعر وRSI")
        used.append("RSI regular bullish divergence")
    if divergence["bearish"]:
        down += 5
        dr.append("انحراف سلبي مؤكد بين قمة السعر وRSI")
        used.append("RSI regular bearish divergence")
    # Additional APK-catalogue strategies contribute modest confluence points.
    # Correlated indicators are deliberately weighted lightly; scores are not probabilities.
    iv = indicator_values
    # SMC/ICT and Wyckoff confluence: low-weight confirmations only; never
    # treat heuristic OHLC zones as actual order-book liquidity.
    if iv.get("CHoCH") == "bullish":
        up += 6; ur.append("CHoCH صاعد بعد كسر هيكل هابط"); used.append("SMC change of character")
    elif iv.get("CHoCH") == "bearish":
        down += 6; dr.append("CHoCH هابط بعد كسر هيكل صاعد"); used.append("SMC change of character")
    elif iv.get("BOS") == "bullish":
        up += 4; ur.append("BOS صاعد بإغلاق مؤكد"); used.append("SMC break of structure")
    elif iv.get("BOS") == "bearish":
        down += 4; dr.append("BOS هابط بإغلاق مؤكد"); used.append("SMC break of structure")
    if iv.get("Liquidity_Sweep") == "sell_side":
        up += 5; ur.append("سحب سيولة أسفل قاع مؤكد ثم استعادة المستوى"); used.append("ICT liquidity sweep")
    elif iv.get("Liquidity_Sweep") == "buy_side":
        down += 5; dr.append("سحب سيولة أعلى قمة مؤكدة ثم فقد المستوى"); used.append("ICT liquidity sweep")
    if iv.get("FVG") == "bullish":
        up += 2; ur.append("فجوة قيمة عادلة صاعدة مرصودة (FVG)")
    elif iv.get("FVG") == "bearish":
        down += 2; dr.append("فجوة قيمة عادلة هابطة مرصودة (FVG)")
    if iv.get("Order_Block") == "bullish":
        up += 2; ur.append("منطقة شمعة طلب سابقة لكسر صاعد (Order Block)")
    elif iv.get("Order_Block") == "bearish":
        down += 2; dr.append("منطقة شمعة عرض سابقة لكسر هابط (Order Block)")
    if iv.get("Wyckoff_Event") == "spring":
        up += 4; ur.append("Wyckoff spring: كسر قاع النطاق ثم إغلاق داخله"); used.append("Wyckoff range event")
    elif iv.get("Wyckoff_Event") == "upthrust":
        down += 4; dr.append("Wyckoff upthrust: تجاوز قمة النطاق ثم إغلاق دونه"); used.append("Wyckoff range event")
    if iv.get("Supertrend_direction") == "up":
        up += 5; ur.append("Supertrend يدعم الاتجاه الصاعد"); used.append("Supertrend")
    elif iv.get("Supertrend_direction") == "down":
        down += 5; dr.append("Supertrend يدعم الاتجاه الهابط"); used.append("Supertrend")
    ten, kij = iv.get("Ichimoku_Tenkan"), iv.get("Ichimoku_Kijun")
    sa, sb = iv.get("Ichimoku_SenkouA"), iv.get("Ichimoku_SenkouB")
    if all(x is not None for x in (ten,kij,sa,sb)):
        cloud=max(sa,sb) if sa is not None and sb is not None else None
        floor=min(sa,sb) if sa is not None and sb is not None else None
        if ten>kij and closes[-1]>cloud: up+=5; ur.append("Ichimoku: السعر فوق السحابة وخط التحويل أعلى الأساسي"); used.append("Ichimoku")
        elif ten<kij and closes[-1]<floor: down+=5; dr.append("Ichimoku: السعر أسفل السحابة وخط التحويل أدنى الأساسي"); used.append("Ichimoku")
    cci=iv.get("CCI_20")
    if cci is not None and cci>100: up+=4; ur.append("CCI يؤكد زخمًا إيجابيًا"); used.append("CCI momentum")
    elif cci is not None and cci<-100: down+=4; dr.append("CCI يؤكد زخمًا سلبيًا"); used.append("CCI momentum")
    wr=iv.get("Williams_R")
    if wr is not None and wr>-20: risk.append("Williams %R في تشبع شرائي؛ لا تطارد الصعود")
    elif wr is not None and wr<-80: risk.append("Williams %R في تشبع بيعي؛ لا تطارد الهبوط")
    au, ad = iv.get("Aroon_Up"), iv.get("Aroon_Down")
    if au is not None and ad is not None and au>=70 and ad<=30: up+=4; ur.append("Aroon يدعم سيطرة الاتجاه الصاعد"); used.append("Aroon trend")
    elif au is not None and ad is not None and ad>=70 and au<=30: down+=4; dr.append("Aroon يدعم سيطرة الاتجاه الهابط"); used.append("Aroon trend")
    ao=iv.get("Awesome_Oscillator")
    if ao is not None and ao>0: up+=3; ur.append("Awesome Oscillator فوق الصفر"); used.append("Awesome Oscillator")
    elif ao is not None and ao<0: down+=3; dr.append("Awesome Oscillator تحت الصفر"); used.append("Awesome Oscillator")
    mom=iv.get("Momentum_14")
    if mom is not None and mom>0: up+=2; ur.append("Momentum إيجابي")
    elif mom is not None and mom<0: down+=2; dr.append("Momentum سلبي")
    roc=iv.get("ROC_14")
    if roc is not None and roc>0.1: up+=2; ur.append("Rate of Change إيجابي")
    elif roc is not None and roc<-0.1: down+=2; dr.append("Rate of Change سلبي")
    dem=iv.get("DeMarker")
    if dem is not None and dem>0.6: up+=2; ur.append("DeMarker يدعم ضغط الشراء")
    elif dem is not None and dem<0.4: down+=2; dr.append("DeMarker يدعم ضغط البيع")
    bp,br=iv.get("BullsPower"),iv.get("BearsPower")
    if bp is not None and br is not None and bp>0 and br>0: up+=2; ur.append("Bulls/Bears Power يميلان للصعود")
    elif bp is not None and br is not None and bp<0 and br<0: down+=2; dr.append("Bulls/Bears Power يميلان للهبوط")
    sk=iv.get("Stochastic_RSI_K")
    if sk is not None and sk>=85: risk.append("Stochastic RSI في تشبع شرائي")
    elif sk is not None and sk<=15: risk.append("Stochastic RSI في تشبع بيعي")
    ku,kl=iv.get("Keltner_upper"),iv.get("Keltner_lower")
    if ku is not None and closes[-1]>ku: up+=3; ur.append("اختراق الحد العلوي لقناة Keltner"); used.append("Keltner breakout")
    elif kl is not None and closes[-1]<kl: down+=3; dr.append("كسر الحد السفلي لقناة Keltner"); used.append("Keltner breakdown")
    vol, volavg=iv.get("Volume_latest"),iv.get("Volume_SMA_20")
    if vol is not None and volavg is not None and vol>volavg*1.2:
        if closes[-1]>cs[-1].open: up+=3; ur.append("حجم أعلى من متوسطه مع شمعة صاعدة")
        elif closes[-1]<cs[-1].open: down+=3; dr.append("حجم أعلى من متوسطه مع شمعة هابطة")
        used.append("Volume confirmation")
    else:
        risk.append("تأكيد الحجم غير متاح أو غير كافٍ في بيانات الشموع")
    quality="accepted"
    trend_conflict = (trend_alignment == "bearish" and up > down) or (trend_alignment == "bullish" and down > up)
    hard_no_trade = advanced_regime["regime"] in {"high_volatility", "unstable"} or trend_conflict
    if advanced_regime["regime"] in {"high_volatility", "unstable"}:
        risk.append("NO TRADE: حالة السوق غير مستقرة أو شديدة التقلب حسب مرشح v1.3")
    if trend_conflict:
        risk.append("NO TRADE: الإشارة تعاكس توافق EMA 20/50/200")
    if len(cs)<60 or av<=0: quality="rejected"
    elif hard_no_trade or (risk and (av/max(closes[-1],1e-12)>.03 or "doji" in pats)): quality="caution"
    direction="WAIT"; score=max(up,down); reasons=["لا يوجد توافق كافٍ أو جودة البيانات لا تسمح بإشارة"]
    # Low-risk threshold and directional separation; caution blocks entries.
    if quality=="accepted" and not hard_no_trade and up>=45 and up>=down+15:
        direction="CALL" if req.mode=="fixed_time" else "BUY"; reasons=ur
    elif quality=="accepted" and not hard_no_trade and down>=45 and down>=up+15:
        direction="PUT" if req.mode=="fixed_time" else "SELL"; reasons=dr
    return AnalysisResponse(symbol=req.symbol,timeframe=req.timeframe,mode=req.mode,direction=direction,
        score=min(score,100),reasons=reasons,data_source=source,is_live_data=live,
        disclaimer="درجة توافق قواعد وليست احتمال ربح أو ضمانًا. لا يُسمح بالتنفيذ إلا عبر مسار Exness الحي المحمي.",
        regime=advanced_regime["regime"],quality=quality,strategies=used,risk_notes=risk,indicator_values=indicator_values)

@app.post("/indicators/series")
def indicator_series_endpoint(req: AnalyzeRequest):
    """Return full aligned EMA/RSI/ATR history and confirmed regular divergences."""
    series = calculate_indicator_series(req.candles)
    divergence = detect_divergences(req.candles, series["rsi_14"])
    return {
        "symbol": req.symbol,
        "timeframe": req.timeframe,
        "mode": req.mode,
        "alignment": "Each array index corresponds to the same input candle index; warm-up values are null.",
        "series": series,
        "divergence": divergence,
        "execution": "analysis_only",
    }


def _get_latest_android_release():
    token = os.getenv("APP_UPDATE_GITHUB_TOKEN", "").strip()
    repository = os.getenv("APP_UPDATE_REPOSITORY", "maro570/trade-signal-lab").strip()
    if not token or "/" not in repository:
        raise HTTPException(503, detail="تحديث التطبيق غير مهيأ على الخادم: يلزم APP_UPDATE_GITHUB_TOKEN وAPP_UPDATE_REPOSITORY.")
    try:
        response = httpx.get(
            f"https://api.github.com/repos/{repository}/releases/latest",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28"},
            timeout=20.0,
        )
        response.raise_for_status()
        release = response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, detail="تعذر جلب أحدث إصدار من GitHub.") from None
    assets = release.get("assets") if isinstance(release, dict) else None
    apk = next((a for a in assets or [] if isinstance(a, dict) and a.get("name") == "app-release.apk"), None)
    checksum_asset = next((a for a in assets or [] if isinstance(a, dict) and a.get("name") == "android-apk-sha256.txt"), None)
    body = str(release.get("body") or "")
    code_match = re.search(r"TSL_VERSION_CODE=(\d+)", body)
    name_match = re.search(r"TSL_VERSION_NAME=([^\s]+)", body)
    if not apk or not checksum_asset or not code_match or not name_match:
        raise HTTPException(503, detail="آخر إصدار لا يحتوي على APK أو checksum أو بيانات إصدار صالحة.")
    try:
        checksum_response = httpx.get(
            checksum_asset["url"],
            headers={"Authorization": f"Bearer {token}", "Accept": "application/octet-stream",
                     "X-GitHub-Api-Version": "2022-11-28"},
            follow_redirects=True, timeout=20.0,
        )
        checksum_response.raise_for_status()
        checksum_match = re.search(r"^([a-fA-F0-9]{64})\s+", checksum_response.text, re.MULTILINE)
    except (httpx.HTTPError, KeyError):
        raise HTTPException(502, detail="تعذر التحقق من بصمة APK المنشورة.") from None
    if not checksum_match:
        raise HTTPException(503, detail="ملف checksum غير صالح.")
    return {"release": release, "asset": apk, "version_code": int(code_match.group(1)),
            "version_name": name_match.group(1), "sha256": checksum_match.group(1).lower(),
            "release_notes": body[:1800]}


@app.get("/app/config")
def app_config_endpoint():
    """Non-secret configuration the app loads so the user only types account and API key.

    Credentials are never part of this payload: the admin, live-confirmation,
    provider and broker secrets stay on the server and the privileged calls that
    need them happen here. The block also states, per value the app needs, whether
    it comes from the build, from the user or from the server.
    """
    import app_config as app_config_module
    import engine_config_store
    import strategy_engine

    try:
        provider_state = ai_provider_status()
        providers = ai_provider_router.available_providers(provider_state)
    except Exception:  # provider telemetry must never block the app configuration
        providers = []
    return app_config_module.build_app_config(
        profiles=exness_profile_status(),
        engines=engine_config_store.ENGINE_IDS,
        strategies=strategy_engine.STRATEGIES,
        providers=providers,
    )


@app.get("/app-update/latest")
def app_update_latest(x_admin_token: str = Header(default="")):
    if not _admin_authorized(x_admin_token):
        raise HTTPException(403, detail="رمز إدارة الخادم غير صحيح.")
    latest = _get_latest_android_release()
    return {"version_code": latest["version_code"], "version_name": latest["version_name"],
            "release_notes": latest["release_notes"], "asset_size": latest["asset"].get("size", 0),
            "published_at": latest["release"].get("published_at"), "download_ready": True, "sha256": latest["sha256"]}


@app.get("/app-update/download")
def app_update_download(x_admin_token: str = Header(default="")):
    if not _admin_authorized(x_admin_token):
        raise HTTPException(403, detail="رمز إدارة الخادم غير صحيح.")
    latest = _get_latest_android_release()
    if int(latest["asset"].get("size") or 0) > 180 * 1024 * 1024:
        raise HTTPException(413, detail="حجم APK يتجاوز الحد المسموح.")
    token = os.getenv("APP_UPDATE_GITHUB_TOKEN", "").strip()
    try:
        response = httpx.get(
            latest["asset"]["url"],
            headers={"Authorization": f"Bearer {token}", "Accept": "application/octet-stream",
                     "X-GitHub-Api-Version": "2022-11-28"},
            follow_redirects=True, timeout=90.0,
        )
        response.raise_for_status()
        content = response.content
    except (httpx.HTTPError, KeyError):
        raise HTTPException(502, detail="تعذر تنزيل APK من GitHub.") from None
    if len(content) < 1024 * 1024 or not content.startswith(b"PK"):
        raise HTTPException(502, detail="ملف APK المستلم غير صالح أو غير مكتمل.")
    if not hmac.compare_digest(hashlib.sha256(content).hexdigest(), latest["sha256"]):
        raise HTTPException(502, detail="فشل التحقق من SHA-256 لملف APK؛ أُوقف التثبيت.")
    return Response(content=content, media_type="application/vnd.android.package-archive",
                    headers={"Content-Disposition": 'attachment; filename="trade-signal-lab-update.apk"',
                             "Cache-Control": "no-store"})


@app.get("/deployment/status")
def deployment_status():
    """Expose safe deployment diagnostics; never returns secrets or filesystem paths."""
    platform = "render_free" if os.getenv("RENDER") == "true" else os.getenv("TSL_DEPLOYMENT_PLATFORM", "custom")
    persistent = os.getenv("TSL_JOURNAL_PERSISTENT", "false").strip().lower() in {"1", "true", "yes"}
    return {
        "platform": platform,
        "internet_required": True,
        "analysis_engine": "server_side",
        "ai_advisors": ai_provider_status(),
        "journal": {
            "backend": "postgresql" if os.getenv("DATABASE_URL", "").startswith(("postgres://", "postgresql://")) else "sqlite",
            "persistent_storage_claimed": bool(os.getenv("DATABASE_URL", "").startswith(("postgres://", "postgresql://"))) or persistent,
            "warning": None if os.getenv("DATABASE_URL", "").startswith(("postgres://", "postgresql://")) or persistent else "SQLite data may be lost when the hosting container restarts, sleeps, or redeploys. Configure a durable remote PostgreSQL database before relying on cloud journal history."
        },
        "live_execution_journal": {
            "backend": "sqlite",
            "persistent_storage_confirmed": persistent,
            "warning": None if persistent else "The live execution idempotency journal is SQLite. A durable mounted volume has not been explicitly confirmed; new positions are blocked."
        },
        "free_hosting_warning": "Free hosting may sleep, restart, enforce quotas, or change its terms. Continuous real-time monitoring is not guaranteed.",
        "broker_integration": "Exness signed account/market-data API plus guarded live-order transport; automated orders remain gated by eight-engine readiness and risk controls",
        "execution": "analysis_only"
    }



def _persist_exness_credentials(api_key: str, private_key: str, account_id: str, gateway: str) -> None:
    """Encrypt legacy single-profile credentials with the dedicated key when available."""
    master = os.getenv("TSL_EXNESS_CREDENTIALS_KEY", "").strip()
    if len(master) < 32:
        master = os.getenv("APP_CONFIG_TOKEN", "").strip()
    if len(master) < 32:
        raise ValueError("TSL_EXNESS_CREDENTIALS_KEY or legacy APP_CONFIG_TOKEN is not configured")
    material = hashlib.sha256(master.encode("utf-8")).digest()
    fernet_key = base64.urlsafe_b64encode(material)
    clear = json.dumps({"api_key": api_key, "private_key": private_key,
                        "account_id": account_id, "gateway": gateway}, separators=(",", ":")).encode("utf-8")
    encrypted = Fernet(fernet_key).encrypt(clear).decode("ascii")
    env_path = Path(__file__).with_name(".env")
    env_path.parent.mkdir(parents=True, exist_ok=True)
    replacement = f"EXN_CREDENTIALS_ENCRYPTED={encrypted}"
    legacy_names = {"EXN_API_KEY", "EXN_PRIVATE_KEY", "EXN_PRIVATE_KEY_B64", "EXN_ACCOUNT_ID", "EXN_DISCOVERY_BASE_URL"}
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    updated, written = [], False
    for line in lines:
        name = line.split("=", 1)[0] if "=" in line else None
        if name == "EXN_CREDENTIALS_ENCRYPTED":
            if not written: updated.append(replacement); written = True
        elif name not in legacy_names:
            updated.append(line)
    if not written: updated.append(replacement)
    fd, temp_name = tempfile.mkstemp(prefix=".env.exness.", dir=str(env_path.parent), text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write("\n".join(updated).rstrip() + "\n")
            stream.flush(); os.fsync(stream.fileno())
        os.chmod(temp_name, 0o600); os.replace(temp_name, env_path); os.chmod(env_path, 0o600)
    finally:
        if os.path.exists(temp_name): os.unlink(temp_name)
    os.environ["EXN_CREDENTIALS_ENCRYPTED"] = encrypted
    for name in legacy_names: os.environ.pop(name, None)


@app.post("/exness/api/configure")
async def exness_api_configure(request: Request, x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Save/change Exness API credentials; never echo secrets. Requires HTTPS and a configured admin token."""
    if not _admin_token_configured():
        raise HTTPException(503, "In-app Exness setup is disabled. Configure TSL_ADMIN_TOKEN (or the legacy APP_CONFIG_TOKEN) on the backend.")
    if not _admin_authorized(x_admin_token, allow_delegation=False):
        raise HTTPException(403, "Invalid app configuration token")
    if not _request_uses_https(request) and (request.client.host if request.client else "") not in {"127.0.0.1", "::1", "testclient"}:
        raise HTTPException(400, "Exness credentials may only be submitted over HTTPS")
    try:
        data = await request.json()
    except Exception as exc:
        raise HTTPException(400, "Invalid configuration request")
    if not isinstance(data, dict): raise HTTPException(422, "Invalid Exness configuration")
    api_key = data.get("api_key"); private_key = data.get("private_key")
    account_id = data.get("account_id")
    # Gateway is server-owned; never accept a client-supplied host.
    gateway = os.getenv("EXN_DISCOVERY_BASE_URL", "").strip()
    if not gateway:
        raise HTTPException(409, detail="gateway_missing")
    if not all(isinstance(v, str) for v in (api_key, private_key, account_id)):
        raise HTTPException(422, "Provide API key, private key and account ID")
    if not 8 <= len(api_key) <= 512 or api_key != api_key.strip():
        raise HTTPException(422, "Exness API key format is invalid")
    if not 1 <= len(private_key) <= 4096:
        raise HTTPException(422, "Exness private key format is invalid")
    if not re.fullmatch(r"[1-9][0-9]{0,19}", account_id) or int(account_id) > 2**64 - 1:
        raise HTTPException(422, "Exness account ID must be a positive uint64 decimal string")
    try:
        from exness_api import _load_private_key, _discovery_gateway_url
        _load_private_key(private_key)
        gateway = _discovery_gateway_url(gateway)
        _persist_exness_credentials(api_key, private_key, account_id, gateway)
    except (ValueError, OSError) as exc:
        raise HTTPException(422 if isinstance(exc, ValueError) else 500,
                            "Exness settings were not saved; verify key format, Gateway and backend storage.") from None
    return {"broker": "Exness", "configured": True, "saved": True,
            "credentials_returned": False, "storage": "encrypted backend/.env (0600)",
            "execution": "disabled", "note": "Credential presence is not proof of a successful Exness connection."}


@app.get("/exness/api/status")
def exness_api_status():
    status = configuration_status()
    status["in_app_configuration_available"] = _admin_token_configured()
    return status


@app.get("/exness/accounts/status")
def exness_accounts_status():
    """Return Demo/Real profile presence without exposing account identifiers or secrets."""
    return {"broker": "Exness", "profiles": exness_profile_status(),
            "secrets_returned": False, "execution": "not_changed"}


@app.post("/exness/accounts/{account_mode}/configure")
async def exness_account_profile_configure(account_mode: str, request: Request,
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Save a separate encrypted credential set for one selected Exness account."""
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, detail="account_mode must be demo or real")
    if not _admin_token_configured():
        raise HTTPException(503, detail="Admin token is not configured on the backend")
    if not _admin_authorized(x_admin_token, allow_delegation=False):
        raise HTTPException(403, detail="Invalid app configuration token")
    if not _request_uses_https(request) and (request.client.host if request.client else "") not in {"127.0.0.1", "::1", "testclient"}:
        raise HTTPException(400, detail="Exness credentials may only be submitted over HTTPS")
    try:
        data = await request.json()
    except Exception as exc:
        raise HTTPException(400, detail="Invalid configuration request")
    if not isinstance(data, dict):
        raise HTTPException(422, detail="Invalid Exness profile")
    api_key, private_key = data.get("api_key"), data.get("private_key")
    account_id = data.get("account_id")
    if not all(isinstance(v, str) for v in (api_key, private_key, account_id)):
        raise HTTPException(422, detail="أكمل مفتاح API والمفتاح الخاص ورقم الحساب.")
    if not 8 <= len(api_key) <= 512 or api_key != api_key.strip() or any(c.isspace() for c in api_key):
        raise HTTPException(422, detail="Exness API key format is invalid")
    if not 1 <= len(private_key) <= 4096:
        raise HTTPException(422, detail="Exness private key format is invalid")
    if not re.fullmatch(r"[1-9][0-9]{0,19}", account_id) or int(account_id) > 2**64 - 1:
        raise HTTPException(422, detail="Exness account ID must be a positive uint64 decimal string")
    try:
        from exness_api import _load_private_key, _discovery_gateway_url
        _load_private_key(private_key)
        try:
            existing_profile = get_exness_profile(account_mode)
        except ValueError:
            existing_profile = {}
        gateway = str(existing_profile.get("gateway", "")).strip()
        if not gateway:
            raise HTTPException(
                409,
                detail="عنوان بوابة Exness غير محفوظ لهذا الحساب. أضِفه من إعدادات الخادم أولاً.",
            )
        gateway = _discovery_gateway_url(gateway)
        save_exness_profile(account_mode, api_key, private_key, account_id, gateway)
    except HTTPException:
        raise
    except ValueError:
        raise HTTPException(
            422, detail="تعذر التحقق من بيانات حساب Exness. راجع إعدادات الحساب وحاول مرة أخرى."
        ) from None
    except OSError:
        raise HTTPException(
            500, detail="تعذر حفظ إعدادات حساب Exness على الخادم. حاول مرة أخرى."
        ) from None
    return {"broker": "Exness", "account_mode": account_mode, "configured": True,
            "account_id_suffix": account_id[-4:], "credentials_returned": False,
            "storage": "encrypted backend environment profile", "execution": "unchanged"}


@app.get("/exness/accounts/{account_mode}/snapshot")
def exness_account_profile_snapshot(account_mode: str):
    """Read-only account summary for the mobile account picker/dashboard."""
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, detail="account_mode must be demo or real")
    profile = exness_profile_status().get(account_mode, {})
    if not profile.get("configured", False):
        return {"broker": "Exness", "account_mode": account_mode,
                "configured": False, "status": "not_configured",
                "connection_verified": False, "read_only": True,
                "execution": "no_orders_sent"}
    try:
        client = ExnessReadOnlyClient.from_profile(account_mode)
        account = client.read_account()
        snapshot = client.read_snapshot()
        settings = account.get("settings", {}) if isinstance(account.get("settings"), dict) else {}
        state = snapshot.get("account_state", {}) if isinstance(snapshot.get("account_state"), dict) else {}
        positions = snapshot.get("positions", [])
        required = ("balance", "equity", "used_margin")
        if any(state.get(key) is None for key in required):
            raise ValueError("Exness account snapshot is missing balance/equity/margin fields")
        free_margin = state.get("free_margin")
        if free_margin is None:
            from decimal import Decimal, InvalidOperation
            try:
                free_margin = format(
                    Decimal(str(state["equity"])) - Decimal(str(state["used_margin"])),
                    "f",
                )
            except (InvalidOperation, TypeError, ValueError):
                raise ValueError("Exness account snapshot has no valid free margin or derivable equity/margin values") from None
        if not isinstance(positions, list):
            raise ValueError("Exness account snapshot positions are invalid")
        open_positions = []
        for position in positions:
            if not isinstance(position, dict):
                raise ValueError("Exness account snapshot contains an invalid position")
            if position.get("state", "open") != "open":
                continue
            open_positions.append({
                "position_id": position.get("position_id"),
                "instrument": position.get("instrument"),
                "direction": position.get("direction"),
                "volume": position.get("volume"),
                "initial_volume": position.get("initial_volume"),
                "open_price": position.get("open_price"),
                "commission": position.get("commission"),
                "swap": position.get("swap"),
                "create_time": position.get("create_time"),
                "state": position.get("state", "open"),
            })
        return {"broker": "Exness", "account_mode": account_mode,
                "configured": True, "status": "connected",
                "account_name": account.get("account_name", "Exness"),
                "account_id_suffix": client.account_id[-4:],
                "currency": settings.get("currency"), "leverage": settings.get("leverage"),
                "balance": state.get("balance"), "equity": state.get("equity"),
                "used_margin": state.get("used_margin"), "free_margin": free_margin,
                "open_positions_count": len(open_positions), "open_positions": open_positions,
                "connection_verified": True, "read_only": True}
    except ExnessConfigError as exc:
        raise HTTPException(503, detail=str(exc)) from None
    except (ExnessAPIError, ValueError, TypeError) as exc:
        _raise_exness_api_http_error(exc)


@app.post("/exness/accounts/{account_mode}/test-connection")
def exness_account_profile_test(account_mode: str):
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, detail="اختر حساب Exness Demo أو Real.")
    if not exness_profile_status().get(account_mode, {}).get("configured", False):
        return {"broker": "Exness", "account_mode": account_mode,
                "configured": False, "status": "not_configured",
                "connection_verified": False,
                "message": "بيانات حساب Exness غير محفوظة لهذا الحساب. احفظها على الخادم أولاً.",
                "execution": "read_only_test_no_orders_sent"}
    try:
        profile = get_exness_profile(account_mode)
        if not str(profile.get("gateway", "")).strip():
            return {"broker": "Exness", "account_mode": account_mode,
                    "configured": True, "status": "gateway_missing",
                    "connection_verified": False,
                    "message": "عنوان بوابة Exness غير محفوظ لهذا الحساب. أضِفه من إعدادات الخادم أولاً.",
                    "execution": "read_only_test_no_orders_sent"}
        client = ExnessReadOnlyClient.from_profile(account_mode)
        access_point = client.discover_access_point()
        account = client.read_account()
        if str(account.get("account_id", "")) != client.account_id:
            raise ValueError("Exness account identity did not match the configured profile")
        settings = account.get("settings", {}) if isinstance(account.get("settings"), dict) else {}
        return {"broker": "Exness", "account_mode": account_mode,
                "connection_verified": True, "account_read_succeeded": True,
                "account_id_suffix": client.account_id[-4:], "account_name": account.get("account_name"),
                "currency": settings.get("currency"), "leverage": settings.get("leverage"),
                "access_point_host": httpx.URL(access_point).host,
                "profile_label_is_user_selected": True,
                "message": "اتصال Exness ناجح وتم حفظ نقطة الوصول لهذا الحساب.",
                "execution": "read_only_test_no_orders_sent"}
    except (ExnessConfigError, ExnessAPIError, ValueError, OSError):
        return {"broker": "Exness", "account_mode": account_mode,
                "configured": True, "status": "connection_unavailable",
                "connection_verified": False,
                "message": "تعذر الاتصال بحساب Exness الآن. تحقق من إعدادات الحساب وحاول مرة أخرى.",
                "retry_attempted": True,
                "execution": "read_only_test_no_orders_sent"}


@app.get("/exness/accounts/{account_mode}/preflight")
def exness_account_profile_preflight(account_mode: str, instrument: str):
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, detail="account_mode must be demo or real")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,11}", instrument):
        raise HTTPException(422, detail="Invalid Exness instrument")
    if not exness_profile_status().get(account_mode, {}).get("configured", False):
        return {"broker": "Exness", "account_mode": account_mode, "instrument": instrument,
                "configured": False, "connection_read_verified": False,
                "readiness_blockers": ["exness_profile_not_configured"],
                "execution": "read_only_preflight_no_orders_sent"}
    try:
        client = ExnessReadOnlyClient.from_profile(account_mode)
        account = client.read_account()
        settings = account.get("settings", {}) if isinstance(account.get("settings"), dict) else {}
        conditions = client.read_instrument_conditions(instrument)
        snapshot = client.read_snapshot()
        limits = client.read_limits()
        positions = snapshot.get("positions", [])
        blockers = []
        if settings.get("trade_mode") != "enabled": blockers.append("account_trading_disabled")
        if settings.get("account_status") != "active": blockers.append("account_not_active_for_opening")
        if conditions.get("trade_mode") != "enabled": blockers.append("instrument_trading_disabled")
        if not isinstance(positions, list): blockers.append("snapshot_positions_unavailable")
        return {"broker": "Exness", "account_mode": account_mode, "instrument": instrument,
                "connection_read_verified": True,
                "account_state": {"trade_mode": settings.get("trade_mode"), "account_status": settings.get("account_status")},
                "instrument_conditions": conditions,
                "open_positions_count": len(positions) if isinstance(positions, list) else None,
                "api_limits_available": bool(limits), "readiness_blockers": blockers,
                "execution": "read_only_preflight_no_orders_sent"}
    except ExnessConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except ExnessAPIError as exc:
        _raise_exness_api_http_error(exc)



@app.get("/exness/research/execution-costs")
def exness_execution_cost_diagnostics(
    account_mode: str,
    instrument: str,
    timeframe: str = "1m",
    from_time: str = "",
    candle_count: int = 500,
    deal_limit: int = 200,
    x_admin_token: str = Header(default="", alias="X-Admin-Token"),
):
    """Read-only observed spread/commission audit; never estimates missing slippage."""
    if not _admin_authorized(x_admin_token):
        raise HTTPException(status_code=403, detail="Valid X-Admin-Token is required for execution-cost diagnostics")
    if account_mode not in {"demo", "real"}:
        raise HTTPException(status_code=422, detail="account_mode must be demo or real")
    timeframe_map = EXNESS_CANDLE_TIMEFRAMES
    if timeframe not in timeframe_map:
        raise HTTPException(status_code=422, detail=f"timeframe must be one of {', '.join(TIMEFRAMES)}")
    if not 120 <= candle_count <= 1000 or not 1 <= deal_limit <= 200:
        raise HTTPException(status_code=422, detail="candle_count must be 120..1000 and deal_limit 1..200")
    if not from_time:
        raise HTTPException(status_code=422, detail="from_time is required")
    try:
        client = ExnessReadOnlyClient.from_profile(account_mode)
        account = client.read_account()
        if str(account.get("account_id", "")) != client.account_id:
            raise ValueError("Exness account identity did not match the selected profile")
        conditions = client.read_instrument_conditions(instrument)
        quotes = client.read_candles(instrument, timeframe_map[timeframe], from_time,
                                     count=candle_count, price_type="both")
        deal_items = []
        cursor = None
        has_more = False
        pages_read = 0
        for page_index in range(10):
            page = client.read_deals(
                from_time=from_time if cursor is None else None,
                cursor=cursor, limit=deal_limit,
                instrument=instrument if cursor is None else None)
            pages_read += 1
            deal_items.extend(page.get("items", []))
            has_more = bool(page.get("has_more", False))
            if not has_more:
                break
            cursor = page.get("next_cursor")
            if not isinstance(cursor, str) or not cursor:
                break
        deals = {"items": deal_items, "has_more": has_more}
        from execution_cost_monitor import build_execution_cost_report
        currency = account.get("currency") or account.get("account_currency")
        report = build_execution_cost_report(
            candle_payload=quotes, deal_payload=deals,
            point_digits=conditions.get("point_digits"),
            account_currency=str(currency) if currency else None,
            slippage_observations=execution_cost_observations(account_mode, instrument))
        return {"broker":"Exness", "account_mode":account_mode, "instrument":instrument,
                "timeframe":timeframe, "deal_history_pages_read":pages_read,
                "execution_costs":report}
    except ExnessConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ExnessAPIError as exc:
        _raise_exness_api_http_error(exc)


def _ingest_demo_closed_deals(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Retain close-event evidence, but do not calculate or learn net PnL until broker cost semantics are verified."""
    observed = 0
    skipped = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        deal = item.get("deal")
        if not isinstance(deal, dict) or str(deal.get("type", "")).lower() != "close":
            continue
        observed += 1
        deal_id = str(deal.get("deal_id", "")).strip()
        if not deal_id:
            skipped += 1
            continue
        event_id = "demo-close-deal:" + deal_id
        ai_supervisor.record_event(
            event_id=event_id,
            account_mode="demo",
            event_type="execution_status",
            payload={
                "instrument": str(deal.get("instrument", ""))[:32],
                "status": "closed_cost_semantics_unverified",
                "reason": "Exness commission, fee, swap and account-currency semantics have not been independently verified; net PnL and strategy learning are blocked",
            },
        )
        skipped += 1
    return {
        "closed_deals_observed": observed,
        "outcomes_imported": 0,
        "outcomes_skipped": skipped,
        "deferred": True,
        "net_pnl_enabled": False,
        "blocker": "broker_cost_sign_and_currency_semantics_unverified",
    }


def _ingest_real_closed_deals(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Record Real close observations in the Real event stream only; never mix with Demo learning."""
    observed = skipped = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        deal = item.get("deal")
        if not isinstance(deal, dict) or str(deal.get("type", "")).lower() != "close":
            continue
        observed += 1
        deal_id = str(deal.get("deal_id", "")).strip()
        if not deal_id:
            skipped += 1
            continue
        ai_supervisor.record_event(
            event_id="real-close-deal:" + deal_id,
            account_mode="real",
            event_type="execution_status",
            payload={
                "instrument": str(deal.get("instrument", ""))[:32],
                "status": "real_close_observed_cost_semantics_unverified",
                "reason": "Real account close is isolated for monitoring; net PnL and strategy learning remain blocked until commissions, fees, swaps, currency conversion and position matching are verified.",
            },
        )
        skipped += 1
    return {"closed_deals_observed": observed, "outcomes_imported": 0,
            "outcomes_skipped": skipped, "net_pnl_enabled": False,
            "blocker": "real_broker_cost_and_position_semantics_unverified",
            "account_mode": "real"}


def _record_real_history_poll_event(sync_result: dict[str, Any]) -> bool:
    """Record useful Real history progress, but keep an absent optional profile out of alerts."""
    if sync_result.get("status") == "skipped_no_real_profile":
        return False
    ai_supervisor.record_event(
        event_id=f"real-history-sync:{time.time_ns()}",
        account_mode="real", event_type="execution_status",
        payload={"component": "real_history_sync",
                 "status": sync_result.get("status", "unknown"),
                 "reason": "isolated_broker_read_only_real_history_poll",
                 "details": {"pages_read": int(sync_result.get("pages_read", 0)),
                             "items_scanned": int(sync_result.get("items_scanned", 0)),
                             "outcomes_imported": int(sync_result.get("outcomes_imported", 0)),
                             "outcomes_skipped": int(sync_result.get("outcomes_skipped", 0))}}
    )
    return True


def _sync_real_learning_history() -> dict[str, Any]:
    """Read-only, separately persisted Real history; never writes to Demo evidence tables."""
    if os.getenv("TSL_AI_REAL_HISTORY_SYNC_ENABLED", "true").strip().lower() in {"0", "false", "no", "off"}:
        return {"status": "disabled", "account_mode": "real", "pages_read": 0}
    profile_state = exness_profile_status().get("real", {})
    if not profile_state.get("configured"):
        return {"status": "skipped_no_real_profile", "account_mode": "real", "pages_read": 0}
    if profile_state.get("gateway_valid") is False:
        return {"status": "blocked_gateway_update_required", "account_mode": "real",
                "gateway_requires_update": True, "pages_read": 0,
                "execution": "read_only_no_orders_sent"}
    client = ExnessReadOnlyClient.from_profile("real")
    account = client.read_account()
    if str(account.get("account_id", "")) != str(client.account_id):
        raise ValueError("Exness Real account identity did not match the saved profile")
    limits = client.read_limits()
    result = real_history_sync.sync(
        account_id=client.account_id, limits_response=limits,
        read_page=client.read_deals, ingest_closes=_ingest_real_closed_deals,
        max_pages=10)
    result["history_ledger"] = real_history_sync.status(client.account_id)
    result["evidence_report"] = real_history_sync.evidence_report(client.account_id)
    result["net_pnl_learning_enabled"] = False
    result["real_learning_blocker"] = "verified_net_pnl_and_strategy_attribution_required"
    try:
        order_result = real_order_history_sync.sync(
            account_id=client.account_id, limits_response=limits,
            read_page=client.read_orders, max_pages=10)
    except (ExnessConfigError, ExnessAPIError, ValueError, OSError) as exc:
        order_result = {"status": "unavailable_or_limits_not_published",
                        "error_type": type(exc).__name__, "completed": False,
                        "execution": "read_only_no_orders_sent"}
    result["order_history"] = order_result
    result["order_ledger"] = real_order_history_sync.status(client.account_id)
    result["account_mode"] = "real"
    result["learning_isolated_from_demo"] = True
    return result


@app.get("/ai/supervisor/real-history/status")
def ai_supervisor_real_history_status(
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Show separately stored Real history coverage; never submits or modifies orders."""
    _require_supervisor_admin(x_admin_token)
    profile_state = exness_profile_status().get("real", {})
    if not profile_state.get("configured"):
        return {"status": "skipped_no_real_profile", "account_mode": "real",
                "api_allowed_window_complete": False, "account_lifetime_complete": False}
    if profile_state.get("gateway_valid") is False:
        return {"status": "blocked_gateway_update_required", "account_mode": "real",
                "gateway_requires_update": True, "api_allowed_window_complete": False,
                "account_lifetime_complete": False}
    try:
        client = ExnessReadOnlyClient.from_profile("real")
        account = client.read_account()
        if str(account.get("account_id", "")) != str(client.account_id):
            raise ValueError("Exness Real account identity did not match the saved profile")
        result = real_history_sync.status(client.account_id)
        result["order_history"] = real_order_history_sync.status(client.account_id)
        result["evidence_report"] = real_history_sync.evidence_report(client.account_id)
        result["learning_isolated_from_demo"] = True
        result["net_pnl_learning_enabled"] = False
        result["real_learning_blocker"] = "verified_net_pnl_and_strategy_attribution_required"
        return result
    except (ExnessConfigError, ExnessAPIError, ValueError) as exc:
        _raise_exness_api_http_error(exc)


@app.post("/ai/supervisor/real-history/sync")
async def ai_supervisor_real_history_sync(
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Advance one bounded, read-only Real history batch in its own database."""
    _require_supervisor_admin(x_admin_token)
    try:
        return await asyncio.to_thread(_sync_real_learning_history)
    except (ExnessConfigError, ExnessAPIError, ValueError, OSError) as exc:
        _raise_exness_api_http_error(exc)


def _sync_demo_learning_history() -> dict[str, Any]:
    """Durably ingest every deal type inside Exness-published history age/range limits."""
    if os.getenv("TSL_AI_DEMO_HISTORY_SYNC_ENABLED", "true").strip().lower() in {"0", "false", "no", "off"}:
        return {"status": "disabled", "pages_read": 0, "outcomes_imported": 0}
    profile_state = exness_profile_status().get("demo", {})
    if not profile_state.get("configured"):
        return {"status": "skipped_no_demo_profile", "pages_read": 0, "outcomes_imported": 0}
    if profile_state.get("gateway_valid") is False:
        return {"status": "blocked_gateway_update_required", "account_mode": "demo",
                "gateway_requires_update": True, "pages_read": 0, "outcomes_imported": 0,
                "execution": "read_only_no_orders_sent"}
    client = ExnessReadOnlyClient.from_profile("demo")
    account = client.read_account()
    if str(account.get("account_id", "")) != str(client.account_id):
        raise ValueError("Exness Demo account identity did not match the saved profile")
    limits = client.read_limits()
    result = demo_history_sync.sync(
        account_id=client.account_id,
        limits_response=limits,
        read_page=client.read_deals,
        ingest_closes=_ingest_demo_closed_deals,
        max_pages=10,
    )
    result["history_ledger"] = demo_history_sync.status(client.account_id)
    try:
        order_result = demo_order_history_sync.sync(
            account_id=client.account_id,
            limits_response=limits,
            read_page=client.read_orders,
            max_pages=10,
        )
    except (ExnessConfigError, ExnessAPIError, ValueError, OSError) as exc:
        order_error = str(exc)
        rate_limited = isinstance(exc, ExnessAPIError) and (
            "HTTP 429" in order_error or "cooldown active" in order_error.lower()
        )
        retry_match = re.search(r"retry_after_seconds=(\d+)", order_error) if rate_limited else None
        order_result = {
            "status": "rate_limited" if rate_limited else "unavailable_or_limits_not_published",
            "retry_after_seconds": max(1, min(3600, int(retry_match.group(1)))) if retry_match else (30 if rate_limited else None),
            "error_type": type(exc).__name__,
            "completed": False,
            "orders_total": demo_order_history_sync.status(client.account_id).get("orders_total", 0),
            "execution": "read_only_no_orders_sent",
        }
    result["order_history"] = order_result
    result["order_ledger"] = demo_order_history_sync.status(client.account_id)
    return result


@app.get("/ai/supervisor/demo-history/status")
def ai_supervisor_demo_history_status(
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Show durable Demo history coverage and event-type counts; no orders are sent."""
    _require_supervisor_admin(x_admin_token)
    profile_state = exness_profile_status().get("demo", {})
    if not profile_state.get("configured"):
        return {"status": "skipped_no_demo_profile", "api_allowed_window_complete": False,
                "account_lifetime_complete": False}
    if profile_state.get("gateway_valid") is False:
        return {"status": "blocked_gateway_update_required", "account_mode": "demo",
                "gateway_requires_update": True, "api_allowed_window_complete": False,
                "account_lifetime_complete": False}
    try:
        client = ExnessReadOnlyClient.from_profile("demo")
        account = client.read_account()
        if str(account.get("account_id", "")) != str(client.account_id):
            raise ValueError("Exness Demo account identity did not match the saved profile")
        deal_status = demo_history_sync.status(client.account_id)
        deal_status["order_history"] = demo_order_history_sync.status(client.account_id)
        return deal_status
    except (ExnessConfigError, ExnessAPIError, ValueError) as exc:
        _raise_exness_api_http_error(exc)


@app.post("/ai/supervisor/demo-history/sync")
async def ai_supervisor_demo_history_sync(
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Manually advance a bounded, read-only Demo history sync batch."""
    _require_supervisor_admin(x_admin_token)
    try:
        result = await asyncio.to_thread(_sync_demo_learning_history)
        return result
    except (ExnessConfigError, ExnessAPIError, ValueError, OSError) as exc:
        _raise_exness_api_http_error(exc)


@app.get("/ai/supervisor/research-snapshot")
def ai_supervisor_research_snapshot(
        x_research_worker_token: str = Header(default="", alias="X-Research-Worker-Token")):
    """Expose only bounded, matured, identifier-free forecast rows to the isolated worker."""
    _require_research_worker_token(x_research_worker_token)
    import forecast_monitor
    try:
        max_age_days = int(os.getenv("TSL_RESEARCH_MAX_AGE_DAYS", "365").strip())
    except ValueError:
        raise HTTPException(status_code=503, detail="Research snapshot freshness policy is invalid") from None
    return forecast_monitor.research_snapshot(limit=10000, max_age_days=max_age_days)


@app.post("/ai/supervisor/research-evidence")
def ai_supervisor_store_research_evidence(
        req: ResearchEvidenceRequest,
        x_research_worker_token: str = Header(default="", alias="X-Research-Worker-Token")):
    """Accept only a bounded, sanitized report from the isolated research worker."""
    _require_research_worker_token(x_research_worker_token)
    try:
        saved = research_evidence_store.save_bundle(req.bundle)
        optimizer_envelope = req.bundle.get("reports", {}).get("strategy_parameter_optimizer", {})
        optimizer_report = optimizer_envelope.get("summary", {}) if isinstance(optimizer_envelope, dict) else {}
        changes = optimizer_report.get("changes", []) if isinstance(optimizer_report, dict) else []
        qualified = [row for row in changes if isinstance(row, dict)
                     and row.get("status") == "candidate_passed_holdout_research_only"]
        if qualified:
            generated = str(req.bundle.get("generated_at_utc", "latest"))[:48]
            optimizer_packet = _research_optimizer_review_packet()
            ai_supervisor.record_event(
                event_id=f"strategy-parameter-research:{generated}",
                account_mode="system", event_type="ai_review",
                payload={"status": "review_required", "component": "strategy_parameter_optimizer",
                         "reason": "research_candidates_require_verified_demo_cost_evidence",
                         "details": {
                             "summary": "محرك تحسين المعلمات وجد مرشحين اجتازوا اختبارًا بحثيًا؛ تمت إضافتهم لمراجعة AI، لكن لا يمكن اعتمادهم قبل تحقق خادم Exness Demo من مصدر البيانات والتكاليف.",
                             "candidate_count": optimizer_packet.get("candidate_count", 0),
                             "holdout_passed_research_candidates": optimizer_packet.get("holdout_passed_research_candidates", 0),
                             "approval_available": False,
                             "approval_block_reason": optimizer_packet.get("block_reason"),
                             "real_data_used": False,
                             "production_settings_changed": False,
                         }})
        return saved
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from None


@app.get("/ai/supervisor/research-evidence")
def ai_supervisor_latest_research_evidence(
        account_mode: str = "demo",
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token)
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, "account_mode must be demo or real")
    return research_evidence_store.latest_bundle(account_mode=account_mode)


def _summarize_demo_current_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Summarize current open positions and active orders without exposing broker IDs or balances."""
    from collections import Counter

    if not isinstance(snapshot, dict):
        raise ValueError("exness_demo_snapshot_invalid")
    orders = snapshot.get("orders")
    positions = snapshot.get("positions")
    if not isinstance(orders, list) or not isinstance(positions, list):
        raise ValueError("exness_demo_snapshot_orders_or_positions_missing")

    order_states: Counter[str] = Counter()
    order_instruments: Counter[str] = Counter()
    order_types: Counter[str] = Counter()
    pending_orders = 0
    for order in orders:
        if not isinstance(order, dict):
            continue
        state = str(order.get("state", "unknown")).strip().lower()[:32] or "unknown"
        order_states[state] += 1
        instrument = str(order.get("instrument", "")).strip().upper()
        if re.fullmatch(r"[A-Z0-9._-]{1,11}", instrument):
            order_instruments[instrument] += 1
        order_type = str(order.get("order_type", "unknown")).strip().lower()[:32] or "unknown"
        order_types[order_type] += 1
        if state in {"placed", "pending_new"}:
            pending_orders += 1

    position_instruments: Counter[str] = Counter()
    position_directions: Counter[str] = Counter()
    open_positions = 0
    for position in positions:
        if not isinstance(position, dict):
            continue
        state = str(position.get("state", "open")).strip().lower()
        if state != "open":
            continue
        open_positions += 1
        instrument = str(position.get("instrument", "")).strip().upper()
        if re.fullmatch(r"[A-Z0-9._-]{1,11}", instrument):
            position_instruments[instrument] += 1
        direction = str(position.get("direction", "unknown")).strip().lower()
        position_directions[direction if direction in {"buy", "sell"} else "unknown"] += 1

    return {
        "status": "available",
        "observed_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "active_orders_count": len(orders),
        "pending_orders_count": pending_orders,
        "orders_by_state": dict(sorted(order_states.items())),
        "orders_by_type": dict(sorted(order_types.items())),
        "orders_by_instrument": dict(order_instruments.most_common(25)),
        "open_positions_count": open_positions,
        "positions_by_instrument": dict(position_instruments.most_common(25)),
        "positions_by_direction": dict(sorted(position_directions.items())),
        "account_state_available": isinstance(snapshot.get("account_state"), dict),
        "account_balances_or_equity_sent_to_ai": False,
        "raw_order_or_position_ids_sent_to_ai": False,
        "execution": "read_only_current_state_summary_no_orders_sent",
    }


@app.get("/ai/supervisor/demo-history/report")
def ai_supervisor_demo_history_report(
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Preview the aggregate Demo evidence report; raw deals and IDs are never returned."""
    _require_supervisor_admin(x_admin_token)
    if not exness_profile_status().get("demo", {}).get("configured"):
        return {"status": "skipped_no_demo_profile", "account_mode": "demo"}
    try:
        client = ExnessReadOnlyClient.from_profile("demo")
        account = client.read_account()
        if str(account.get("account_id", "")) != str(client.account_id):
            raise ValueError("Exness Demo account identity did not match the saved profile")
        report = demo_history_sync.evidence_report(client.account_id)
        report["current_snapshot_summary"] = _summarize_demo_current_snapshot(client.read_snapshot())
        report["research_evidence"] = research_evidence_store.latest_bundle(account_mode="demo")
        report["strategy_performance"] = ai_supervisor.strategy_family_metrics()
        strategy_config = strategy_config_store.get_config()
        engine_config = engine_config_store.get_config()
        report["configuration_snapshot"] = {
            "strategy_revision": strategy_config["revision"],
            "strategy_weights": {key: value.get("weight") for key, value in strategy_config["strategies"].items()},
            "strategy_enabled": {key: value.get("enabled") for key, value in strategy_config["strategies"].items()},
            "engine_revision": engine_config["revision"],
            "engine_weights": {key: value.get("weight") for key, value in engine_config["engines"].items()},
            "engine_enabled": {key: value.get("enabled") for key, value in engine_config["engines"].items()},
        }
        return report
    except (ExnessConfigError, ExnessAPIError, ValueError, KeyError, TypeError) as exc:
        _raise_exness_api_http_error(exc)


@app.post("/ai/supervisor/demo-history/review")
async def ai_supervisor_demo_history_review(
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Ask each eligible AI reviewer to audit the same aggregate Demo evidence, sequentially."""
    _require_supervisor_admin(x_admin_token)
    if not exness_profile_status().get("demo", {}).get("configured"):
        return {"status": "skipped_no_demo_profile", "reviewers": {},
                "settings_changed": False, "orders_sent": False}
    try:
        client = ExnessReadOnlyClient.from_profile("demo")
        account = client.read_account()
        if str(account.get("account_id", "")) != str(client.account_id):
            raise ValueError("Exness Demo account identity did not match the saved profile")
        history_report = demo_history_sync.evidence_report(client.account_id)
        history_report["current_snapshot_summary"] = _summarize_demo_current_snapshot(client.read_snapshot())
        coverage = history_report.get("coverage", {})
        orders_complete = bool(history_report.get("order_history_api_window_complete"))
        if (not isinstance(coverage, dict) or not coverage.get("api_allowed_window_complete")
                or not orders_complete):
            return {
                "status": "demo_history_sync_incomplete",
                "coverage": coverage if isinstance(coverage, dict) else {},
                "order_history_api_window_complete": orders_complete,
                "reviewers": {}, "settings_changed": False, "orders_sent": False,
                "real_trading_enabled_by_ai": False,
                "next_step": "Finish both the Exness Demo deals and closed-orders history windows before requesting the five-provider review.",
            }
        strategy_config = strategy_config_store.get_config()
        engine_config = engine_config_store.get_config()
        snapshot = {
            "account_mode": "demo",
            "demo_history_evidence": history_report,
            "research_evidence": research_evidence_store.latest_bundle(account_mode="demo"),
            "strategy_performance": ai_supervisor.strategy_family_metrics(),
            "configuration_snapshot": {
                "strategy_revision": strategy_config["revision"],
                "strategy_weights": {key: value.get("weight") for key, value in strategy_config["strategies"].items()},
                "strategy_enabled": {key: value.get("enabled") for key, value in strategy_config["strategies"].items()},
                "engine_revision": engine_config["revision"],
                "engine_weights": {key: value.get("weight") for key, value in engine_config["engines"].items()},
                "engine_enabled": {key: value.get("enabled") for key, value in engine_config["engines"].items()},
            },
            "review_constraints": {
                "advisory_only": True, "may_recommend_settings": True,
                "may_change_settings": False, "may_execute_orders": False,
                "real_account_data_used": False, "raw_deals_or_identifiers_included": False,
            },
        }
        configured = ai_provider_status()
        eligible = set(ai_provider_router.available_providers(configured))
        estimated_tokens = _estimate_ai_tokens(snapshot, 900)
        run_id = str(time.time_ns())
        reviewers = {}
        review_provider_order = ["gemini", "groq", "cloudflare", "zai", "freellmapi"]
        for provider in review_provider_order:
            if not configured.get(provider, {}).get("configured"):
                reviewers[provider] = {"status": "skipped_not_configured"}
                continue
            if provider not in eligible:
                reviewers[provider] = {"status": "skipped_free_tier_not_confirmed_or_unavailable"}
                continue
            # Leave one provider's worth of budget for the veto. The review spending the
            # free tier down to the last request is what made every candidate's veto come
            # back veto_unavailable with four providers circuit_open.
            others = [name for name in eligible if name != provider]
            any_headroom = ai_provider_router.headroom_providers(eligible)
            if any_headroom and not ai_provider_router.headroom_providers(others):
                # This is the last provider with budget left, so the review leaves it for a
                # veto that arrives after it. When nothing reports headroom the review
                # proceeds as before: skipping everything would help nobody.
                reviewers[provider] = {"status": "skipped_reserved_for_veto"}
                continue
            if not ai_provider_router.reserve_request(provider, estimated_tokens):
                reviewers[provider] = {"status": "skipped_quota_or_cooldown"}
                continue
            started = time.monotonic()
            try:
                prompt = provider_system_prompt(provider, operational=True) + (
                    " Audit the supplied Exness Demo evidence and configuration snapshot. "
                    "Identify evidence gaps, strategy/engine configuration risks, and conservative "
                    "testable recommendations. Never invent net PnL when costs are incomplete. "
                    "Do not authorize or execute Real trading. Return the required review JSON."
                )
                result = await review_with_provider(provider, snapshot, system_prompt=prompt)
            except Exception as exc:
                result = {"provider": provider, "status": "review_failed",
                          "error_type": type(exc).__name__, "execution": "advisory_only"}
            ai_provider_router.record_result(
                provider, result.get("status", "unknown"),
                http_status=result.get("http_status"),
                latency_ms=int((time.monotonic() - started) * 1000),
                usage=result.get("usage"), estimated_tokens=estimated_tokens, reserved=True,
                retry_after_seconds=result.get("retry_after_seconds")
            )
            reviewers[provider] = result
            review = result.get("review", {}) if isinstance(result, dict) else {}
            try:
                ai_supervisor.record_event(
                    event_id=f"demo-history-review:{run_id}:{provider}",
                    account_mode="system", event_type="ai_review",
                    payload={"status": result.get("status", "unknown"),
                             "component": f"{provider}_demo_history_reviewer",
                             "reason": review.get("risk_level", "unavailable"),
                             "details": {"summary": str(review.get("summary", ""))[:160]}}
                )
            except Exception as exc:
                logging.warning("Demo history review event write failed: %s", type(exc).__name__)
        successful = [name for name, value in reviewers.items()
                      if isinstance(value, dict) and value.get("status") in {"ok", "reviewed"}]
        return {
            "status": "reviewed" if successful else "no_successful_reviewer",
            "reviewers": reviewers, "successful_reviewers": successful,
            "all_four_reviewers_succeeded": all(name in successful for name in ("gemini", "groq", "cloudflare", "zai")),
            "all_five_reviewers_succeeded": all(name in successful for name in ("gemini", "groq", "cloudflare", "zai", "freellmapi")),
            "provider_router": ai_provider_router.status(),
            "raw_deals_or_identifiers_sent_to_ai": False,
            "settings_changed": False, "settings_recommendations_require_manual_review": True,
            "orders_sent": False, "real_trading_enabled_by_ai": False,
            "execution": "sequential_advisory_review_only",
        }
    except (ExnessConfigError, ExnessAPIError, ValueError, KeyError, TypeError) as exc:
        _raise_exness_api_http_error(exc)


_EXNESS_DEALS_HISTORY_LIMIT_CACHE: dict[str, tuple[float, int, int]] = {}
_EXNESS_DEALS_HISTORY_LIMIT_CACHE_TTL_SECONDS = 15 * 60
_EXNESS_DEALS_HISTORY_SAFETY_MARGIN = timedelta(minutes=5)


def _exness_history_datetime(value: str, label: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ExnessConfigError(f"{label} must be a valid ISO-8601 date-time")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ExnessConfigError(f"{label} must be a valid ISO-8601 date-time") from None
    if parsed.tzinfo is None:
        raise ExnessConfigError(f"{label} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _exness_deal_history_limits(client: ExnessReadOnlyClient) -> tuple[int, int]:
    key = str(client.account_id)
    now_monotonic = time.monotonic()
    cached = _EXNESS_DEALS_HISTORY_LIMIT_CACHE.get(key)
    if cached and cached[0] > now_monotonic:
        return cached[1], cached[2]
    if cached:
        _EXNESS_DEALS_HISTORY_LIMIT_CACHE.pop(key, None)
    try:
        age_days, range_days = demo_history_sync.extract_deal_history_limits(client.read_limits())
    except (ExnessAPIError, ExnessConfigError):
        raise
    except ValueError:
        raise HTTPException(
            status_code=503,
            detail="Exness deal-history age/range limits are unavailable; retry later.",
        ) from None
    _EXNESS_DEALS_HISTORY_LIMIT_CACHE[key] = (
        now_monotonic + _EXNESS_DEALS_HISTORY_LIMIT_CACHE_TTL_SECONDS,
        age_days,
        range_days,
    )
    return age_days, range_days


def _bounded_exness_deal_history_window(
        client: ExnessReadOnlyClient, from_time: Optional[str], to_time: Optional[str]
) -> tuple[str, str, dict[str, Any]]:
    now = datetime.now(timezone.utc)
    requested_start = _exness_history_datetime(from_time, "from_time") if from_time else now - timedelta(days=30)
    effective_end = _exness_history_datetime(to_time, "to_time") if to_time else now
    if requested_start >= effective_end:
        raise ExnessConfigError("from_time must be earlier than to_time")
    age_days, range_days = _exness_deal_history_limits(client)
    earliest_allowed = max(
        now - timedelta(days=age_days) + _EXNESS_DEALS_HISTORY_SAFETY_MARGIN,
        effective_end - timedelta(days=range_days) + _EXNESS_DEALS_HISTORY_SAFETY_MARGIN,
    )
    effective_start = max(requested_start, earliest_allowed)
    if effective_start >= effective_end:
        raise ExnessConfigError("The Exness permitted deal-history window is too small for this request")
    def iso(value: datetime) -> str:
        return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

    return iso(effective_start), iso(effective_end), {
        "requested_from_time": iso(requested_start),
        "from_time": iso(effective_start),
        "to_time": iso(effective_end),
        "clamped_to_exness_limits": effective_start > requested_start,
        "history_age_days": age_days,
        "history_range_days": range_days,
        "safety_margin_seconds": int(_EXNESS_DEALS_HISTORY_SAFETY_MARGIN.total_seconds()),
    }


@app.get("/exness/accounts/{account_mode}/deals")
def exness_account_deals(request: Request, account_mode: str,
                         from_time: Optional[str] = None, to_time: Optional[str] = None,
                         cursor: Optional[str] = None,
                         limit: int = 100, deal_type: Optional[str] = None,
                         instrument: Optional[str] = None):
    """Read historical deals for exactly one saved Exness profile. No orders are sent."""
    if account_mode not in {"demo", "real"}:
        raise HTTPException(status_code=422, detail="account_mode must be demo or real")
    if not exness_profile_status().get(account_mode, {}).get("configured", False):
        return {"broker": "Exness", "account_mode": account_mode,
                "configured": False, "status": "not_configured", "items": [],
                "next_cursor": None, "has_more": False,
                "execution": "read_only_history_no_orders_sent"}
    stage = "profile_load"
    try:
        client = ExnessReadOnlyClient.from_profile(account_mode)

        # Verify that the selected encrypted profile still belongs to this account.
        stage = "account_verification"
        try:
            account = client.read_account()
        except ExnessAPIError as exc:
            raise ExnessAPIError(f"Exness deals pipeline failed during account_verification: {exc}") from None
        if str(account.get("account_id", "")) != client.account_id:
            raise ValueError("Exness account identity did not match the selected profile")

        stage = "deals_history"
        # Cursor pages remain cursor-only. Initial/range requests are clamped to
        # the account's published history-age and history-range limits, with a
        # small margin for device/server clock skew.
        history_window = None
        effective_from_time = from_time
        effective_to_time = to_time
        if cursor is None:
            effective_from_time, effective_to_time, history_window = _bounded_exness_deal_history_window(
                client, from_time, to_time
            )
        try:
            data = client.read_deals(
                from_time=effective_from_time, to_time=effective_to_time, cursor=cursor,
                limit=limit, deal_type=deal_type, instrument=instrument
            )
        except ExnessAPIError as exc:
            raise ExnessAPIError(f"Exness deals pipeline failed during deals_history: {exc}") from None
        if history_window is not None:
            data["range"] = history_window
        stage = "demo_learning_sync"
        learning_sync = _ingest_demo_closed_deals(data["items"]) if account_mode == "demo" else {
            "closed_deals_observed": 0, "outcomes_imported": 0, "outcomes_skipped": 0
        }
        return {
            "broker": "Exness",
            "account_mode": account_mode,
            "items": data["items"],
            "next_cursor": data.get("next_cursor"),
            "has_more": bool(data.get("has_more", False)),
            "range": data.get("range"),
            "execution": "read_only_history_no_orders_sent",
            "demo_learning_sync": learning_sync if account_mode == "demo" else None,
        }
    except ExnessConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ExnessAPIError as exc:
        # Preserve the sanitized Exness stage, upstream host and route in the
        # event itself; the generic HTTP middleware only sees the final 502.
        _record_server_error_event(
            request, "exness_upstream_error", 502, exc,
            diagnostic_summary=str(exc),
        )
        _raise_exness_api_http_error(exc)


@app.post("/exness/api/test-connection")
def exness_api_test_connection():
    """Perform only signed GET discovery and account-read requests."""
    try:
        client = ExnessReadOnlyClient.from_env()
        access_point = client.discover_access_point()
        account = client.read_account()
        return {
            "broker": "Exness",
            "api": "Trader API",
            "connection_verified": True,
            "access_point_discovered": True,
            "account_read_succeeded": True,
            "access_point_host": access_point,
            "account_fields": sorted(str(k) for k in account.keys()),
            "execution": "disabled",
        }
    except ExnessConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except ExnessAPIError as exc:
        _raise_exness_api_http_error(exc)


class ExnessLiveOrderRequest(BaseModel):
    instrument: str = Field(min_length=1, max_length=11, pattern=r"^[A-Za-z0-9._-]+$")
    side: str
    volume: str = Field(min_length=1, max_length=24)
    stop_loss_price: str = Field(min_length=1, max_length=32)
    take_profit_price: str = Field(min_length=1, max_length=32)
    idempotency_key: str = Field(min_length=5, max_length=128, pattern=r"^[A-Za-z0-9._~-]+$")

    @model_validator(mode="after")
    def validate_live_order(self):
        if self.side not in {"buy", "sell"}:
            raise ValueError("side must be buy or sell")
        return self


def _exness_journal_key(account_mode: Optional[str], client_request_id: str) -> str:
    """Keep identical client request IDs isolated between Demo and Real journals."""
    if account_mode in {"demo", "real"}:
        return f"{account_mode}:{client_request_id}"
    return client_request_id


def _reconcile_exness_transaction_event(account_mode: str, event: dict) -> bool:
    """Persist only final, correlated transaction outcomes; snapshots are not deltas."""
    if account_mode not in {"demo", "real"} or event.get("event_type") != "transaction_event":
        return False
    request_id = event.get("client_request_id")
    final_status = {"success": "confirmed", "rejected": "rejected", "failed": "failed"}.get(event.get("status"))
    if not isinstance(request_id, str) or not request_id or not final_status:
        return False
    journal_key = _exness_journal_key(account_mode, request_id)
    update_request(journal_key, final_status,
                   str(event.get("operation_id", "")) or None,
                   str(event.get("error_message", event.get("status", ""))))
    if final_status == "confirmed":
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        deals = payload.get("deals")
        if not isinstance(deals, list):
            singular = payload.get("deal")
            deals = [singular] if isinstance(singular, dict) else []
        for deal in deals:
            if not isinstance(deal, dict):
                continue
            if (deal.get("type") not in {"open", "close"} or not deal.get("deal_id")
                    or not deal.get("instrument") or deal.get("direction") not in {"buy", "sell"}):
                continue
            try:
                record_execution_fill(
                    account_mode=account_mode, client_request_id=request_id,
                    deal_id=str(deal["deal_id"]),
                    position_id=str(deal.get("position_id", "")) or None,
                    instrument=str(deal["instrument"]),
                    direction=str(deal["direction"]),
                    fill_price=float(deal["price"]),
                    fill_timestamp=str(deal.get("create_time") or event.get("event_time") or ""),
                    volume=str(deal.get("volume", "")) or None,
                    commission=float(deal["commission"]) if deal.get("commission") not in (None, "") else None,
                    swap=float(deal["swap"]) if deal.get("swap") not in (None, "") else (
                        float(deal["storage"]) if deal.get("storage") not in (None, "") else None),
                    fee=float(deal["fee"]) if deal.get("fee") not in (None, "") else None,
                )
            except (KeyError, TypeError, ValueError):
                logging.warning("Exness confirmed deal could not be added to the execution-cost journal")
    return True


@app.get("/exness/live/status")
def exness_live_status():
    """Live trading is opt-in at deployment and remains off by default."""
    enabled = os.getenv("LIVE_TRADING_ENABLED", "false").strip().lower() == "true"
    demo_enabled = os.getenv("LIVE_TRADING_DEMO_ENABLED", "false").strip().lower() == "true"
    real_enabled = os.getenv("LIVE_TRADING_REAL_ENABLED", "false").strip().lower() == "true"
    profiles = exness_profile_status()
    configured = {mode: bool(profiles.get(mode, {}).get("configured")) for mode in ("demo", "real")}
    auto_demo_blocker = _auto_live_flags("demo")
    auto_blocker = _auto_live_flags("real")
    auto_real_enabled = auto_blocker is None
    return {"broker": "Exness", "live_trading_enabled": enabled,
            "account_execution": {"demo": demo_enabled, "real": real_enabled},
            "account_profiles_configured": configured,
            "credentials_configured": any(configured.values()) or configuration_status().get("configured", False),
            "execution": "auto_ready" if (auto_demo_blocker is None or auto_real_enabled) else "disabled",
            "automatic_execution": bool(auto_demo_blocker is None or auto_real_enabled),
            "automatic_execution_by_account": {"demo": auto_demo_blocker is None, "real": auto_real_enabled},
            "automatic_execution_blocker": auto_blocker,
            "automatic_execution_blocker_by_account": {"demo": auto_demo_blocker, "real": auto_blocker},
            "required_api_scope": "Trading Full for the selected Exness profile; Demo and Real credentials remain separate",
            "limits": {"max_daily_loss_pct": _live_daily_loss_limit(),
                       "max_net_usd_exposure_pct": __import__("dollar_exposure").cap_pct()},
            **daily_loss_guard.status(),
            "live_controls": {"max_volume_hard_cap": str(_configured_live_volume_cap("real")),
                              "max_volume_hard_cap_by_account": {mode: str(_configured_live_volume_cap(mode)) for mode in DEFAULT_VOLUME_CAP},
                              "max_open_positions_default": 1,
                              "max_daily_requests_default": (_live_daily_open_limit() or None), "analysis_daily_request_cap": None,
                              "stop_loss_required": True,
                              "take_profit_required": True, "duplicate_request_blocking": True},
            "known_gaps": ([
                "daily realized-loss accounting requires complete Exness deal-history pagination and live account validation before any execution gate can be approved"
            ] if not daily_loss_guard.status()["daily_loss_guard_verified"] else []) + [
                "Android background delivery depends on OS notification and battery policies"
            ],
            "safety_note": "Demo and Real execution are independently disabled by default and require their own selected saved profile and backend enable flag."}


@app.post("/exness/live/open-position")
def exness_live_open_position(req: ExnessLiveOrderRequest, account_mode: Optional[str] = None,
                              x_live_trade_confirm: str = Header(default="", alias="X-Live-Trade-Confirm")):
    """Explicit manual order path. It is disabled unless separately armed on the backend."""
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, detail="Select a saved Exness Demo or Real account profile")
    live_flag = "LIVE_TRADING_DEMO_ENABLED" if account_mode == "demo" else "LIVE_TRADING_REAL_ENABLED"
    if os.getenv(live_flag, "false").strip().lower() != "true":
        raise HTTPException(423, detail=f"Live trading for {account_mode or 'legacy'} profile is disabled on the backend. No order was sent.")
    if not _live_execution_journal_persistent():
        raise HTTPException(423, detail="Durable live execution journal storage is not confirmed; no new position was sent.")
    if not _live_confirmation_matches(x_live_trade_confirm):
        raise HTTPException(403, detail="Explicit live-trade confirmation is required")
    # Conservative deployment cap; this supplements instrument conditions,
    # the finalized-deal daily-loss gate, and asynchronous operation reconciliation.
    try:
        volume = float(req.volume)
    except (TypeError, ValueError):
        raise HTTPException(422, detail="Invalid volume") from None
    # Per-mode ceiling: the demo may size for a real sweep, the real account keeps 0.01.
    # An unknown mode is treated as real, because that is the expensive mistake.
    cap_mode = account_mode if account_mode in {"demo", "real"} else "real"
    max_volume = float(_configured_live_volume_cap(cap_mode))
    if not math.isfinite(volume) or volume <= 0 or volume > max_volume:
        raise HTTPException(422, detail="Volume exceeds the configured ceiling for this account")
    max_positions = _open_position_ceiling(account_mode)
    # Closing positions stay unrestricted; opening requests are capped at three per UTC day.
    max_daily = _live_daily_open_limit(account_mode)
    try:
        if account_mode not in {None, "demo", "real"}:
            raise ValueError("account_mode must be demo or real")
        client = ExnessLiveClient.from_profile(account_mode) if account_mode else ExnessLiveClient.from_env()
        account = client.read_account()
        account_settings = account.get("settings", {}) if isinstance(account.get("settings"), dict) else {}
        if account_settings.get("trade_mode") != "enabled":
            raise ValueError("Exness account trade_mode is not enabled")
        if account_settings.get("account_status") != "active":
            raise ValueError("Exness account is not active for opening positions (close_only or restricted)")
        conditions = client.read_instrument_conditions(req.instrument)
        snapshot = client.read_snapshot()
        positions = snapshot.get("positions", [])
        account_state = snapshot.get("account_state")
        if not isinstance(positions, list) or not isinstance(account_state, dict):
            raise ValueError("Exness snapshot did not return valid positions and account_state")
        currency = str(account_settings.get("currency", "")).upper()
        if not currency:
            raise ValueError("account_currency_unavailable")
        from daily_realized_risk import fetch_today_deal_pages, evaluate_daily_loss
        daily_risk = evaluate_daily_loss(
            fetch_today_deal_pages(client),
            balance=account_state.get("balance"),
            equity=account_state.get("equity"),
            account_currency=currency,
            max_loss_pct=_live_daily_loss_limit(),
        )
        if daily_risk["breached"]:
            raise ValueError("daily_realized_loss_limit_reached")
        if len(positions) >= max_positions:
            raise ValueError("Open-position safety limit reached; no new position sent")
        if conditions.get("trade_mode") != "enabled":
            raise ValueError("Instrument is not currently enabled for trading at Exness")
        category = str(conditions.get("category", "")).lower()
        if "stock" in category or category in {"index", "indices"}:
            raise ValueError("Exness Trader API currently does not support stock or index instruments")
        journal_key = _exness_journal_key(account_mode, req.idempotency_key)
        reservation = reserve_request(journal_key,
            {"account_mode": account_mode or "legacy", "instrument": req.instrument, "side": req.side, "volume": req.volume,
             "stop_loss_price": req.stop_loss_price, "take_profit_price": req.take_profit_price}, max_daily)
        _execution_event("reserved", account_mode or "",
                         {"candidate_id": req.idempotency_key, "instrument": req.instrument},
                         reason="journal_reservation", extra={"journal_key": journal_key})
        try:
            tick = client.read_tick(req.instrument)
            point_digits = conditions.get("point_digits")
            if not isinstance(point_digits, int):
                raise ValueError("instrument_price_precision_unavailable_for_execution_quote")
            record_execution_quote(
                account_mode=account_mode, client_request_id=req.idempotency_key,
                instrument=req.instrument, action="open", bid=tick["bid"], ask=tick["ask"],
                quote_timestamp=tick["timestamp"], point_digits=point_digits,
            )
            result = client.open_position(req.instrument, req.side, req.volume,
                                          req.idempotency_key, req.stop_loss_price,
                                          req.take_profit_price, hard_cap=max_volume)
            update_request(journal_key, "accepted", str(result["operation_id"]), "ACK accepted; final result pending")
        except (ExnessAPIError, ValueError) as exc:
            state = "unknown" if isinstance(exc, ExnessAPIError) and "outcome is unknown" in str(exc).lower() else "rejected"
            update_request(journal_key, state, detail=str(exc))
            raise
        response_payload = {"broker": "Exness", "account_mode": account_mode, "request_accepted": True,
                "final_execution_confirmed": False, "operation": result,
                "preflight": {"instrument_trade_mode": conditions.get("trade_mode"),
                              "open_positions_before_request": len(positions),
                              "max_open_positions": max_positions,
                              "daily_pnl": daily_risk,
                              "daily_request_reservation": reservation},
                "warning": "ACK is not execution confirmation. Poll operation status or reconcile transaction events before any further order."}
        try:
            ai_supervisor.record_event(
                event_id=f"exness-order-ack:{account_mode}:{req.idempotency_key}",
                account_mode=account_mode or "system", event_type="execution_status",
                payload={"instrument": req.instrument, "direction": req.side,
                         "status": "acknowledged_pending_final_reconciliation",
                         "reason": "broker_ack_is_not_execution_confirmation"}
            )
        except Exception as exc:
            logging.warning("AI supervisor execution journal write failed: %s", type(exc).__name__)
        return response_payload
    except (ExnessConfigError, ValueError) as exc:
        raise HTTPException(422, detail=str(exc)) from None
    except ExnessAPIError as exc:
        _raise_exness_api_http_error(exc)


@app.get("/exness/live/preflight")
def exness_live_preflight(instrument: str, account_mode: Optional[str] = None):
    """Read-only live readiness check; it never sends or stages an order."""
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,11}", instrument):
        raise HTTPException(422, detail="Invalid Exness instrument")
    try:
        if account_mode not in {None, "demo", "real"}:
            raise ValueError("account_mode must be demo or real")
        client = ExnessReadOnlyClient.from_profile(account_mode) if account_mode else ExnessReadOnlyClient.from_env()
        account = client.read_account()
        account_settings = account.get("settings", {}) if isinstance(account.get("settings"), dict) else {}
        conditions = client.read_instrument_conditions(instrument)
        snapshot = client.read_snapshot()
        limits = client.read_limits()
        positions = snapshot.get("positions", [])
        account_state = snapshot.get("account_state")
        blockers = []
        daily_pnl_check = {"available": False, "blocker": "daily_realized_pnl_unavailable"}
        try:
            from daily_realized_risk import fetch_today_deal_pages, evaluate_daily_loss
            if not isinstance(account_state, dict):
                raise ValueError("account_state_unavailable")
            currency = str(account_settings.get("currency", "")).upper()
            if not currency:
                raise ValueError("account_currency_unavailable")
            daily_risk = evaluate_daily_loss(
                fetch_today_deal_pages(client),
                balance=account_state.get("balance"),
                equity=account_state.get("equity"),
                account_currency=currency,
                max_loss_pct=_live_daily_loss_limit(),
            )
            daily_pnl_check = {"available": True, "result": daily_risk}
            if daily_risk["breached"]:
                blockers.append("daily_realized_loss_limit_reached")
        except Exception:
            blockers.append("daily_realized_pnl_unavailable")
        if not _live_execution_journal_persistent(): blockers.append("execution_journal_storage_not_confirmed")
        if account_settings.get("trade_mode") != "enabled": blockers.append("account_trading_disabled")
        if account_settings.get("account_status") != "active": blockers.append("account_not_active_for_opening")
        if conditions.get("trade_mode") != "enabled": blockers.append("instrument_trading_disabled")
        category = str(conditions.get("category", "")).lower()
        if "stock" in category or category in {"index", "indices"}: blockers.append("instrument_category_not_supported_by_trader_api")
        if not isinstance(positions, list): blockers.append("snapshot_positions_unavailable")
        return {"broker": "Exness", "instrument": instrument,
                "connection_read_verified": True,
                "account_fields": sorted(account.keys()),
                "account_trading_state": {"trade_mode": account_settings.get("trade_mode"),
                                          "account_status": account_settings.get("account_status")},
                "instrument_conditions": conditions,
                "open_positions_count": len(positions) if isinstance(positions, list) else None,
                "account_state_fields": sorted(account_state.keys()) if isinstance(account_state, dict) else [],
                "daily_pnl_check": daily_pnl_check,
                "api_limits_fields": sorted(limits.keys()),
                "live_trading_enabled": os.getenv("LIVE_TRADING_ENABLED", "false").strip().lower() == "true",
                "readiness_blockers": blockers,
                "execution": "read_only_preflight_no_orders_sent"}
    except ExnessConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except ExnessAPIError as exc:
        _raise_exness_api_http_error(exc)


@app.get("/exness/live/operations/{operation_id}")
def exness_live_operation_status(operation_id: str, account_mode: str):
    """Read the final status using the explicitly selected saved account profile."""
    try:
        if account_mode not in {"demo", "real"}:
            raise ValueError("account_mode must be demo or real")
        client = ExnessReadOnlyClient.from_profile(account_mode)
        result = client.read_operation_status(operation_id)
        request_id = str(result.get("client_request_id", ""))
        if request_id and result.get("status") in {"pending", "confirmed", "rejected", "failed"}:
            update_request(_exness_journal_key(account_mode, request_id), result["status"], str(operation_id), str(result.get("error_message", "")))
        return {"broker": "Exness", "account_mode": account_mode, "operation": result,
                "final_execution_confirmed": result.get("status") == "confirmed"}
    except ExnessConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ExnessAPIError as exc:
        _raise_exness_api_http_error(exc)


@app.delete("/exness/live/positions/{position_id}")
def exness_live_close_position(position_id: str, account_mode: Optional[str] = None,
                               idempotency_key: str = Header(default="", alias="X-Idempotency-Key"),
                               x_live_trade_confirm: str = Header(default="", alias="X-Live-Trade-Confirm")):
    """Explicitly confirmed close for the selected saved Exness Demo or Real profile."""
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, detail="Select a saved Exness Demo or Real account profile")
    live_flag = "LIVE_TRADING_DEMO_ENABLED" if account_mode == "demo" else "LIVE_TRADING_REAL_ENABLED"
    if os.getenv(live_flag, "false").strip().lower() != "true":
        raise HTTPException(423, detail=f"Live trading for {account_mode or 'legacy'} profile is disabled on the backend")
    if not _live_confirmation_matches(x_live_trade_confirm):
        raise HTTPException(403, detail="Explicit live-trade confirmation is required")
    if not re.fullmatch(r"[0-9]{1,20}", position_id):
        raise HTTPException(422, detail="Invalid position_id")
    if not re.fullmatch(r"[A-Za-z0-9._~-]{5,128}", idempotency_key):
        raise HTTPException(422, detail="A valid X-Idempotency-Key is required for close requests")
    try:
        if account_mode not in {None, "demo", "real"}:
            raise ValueError("account_mode must be demo or real")
        client = ExnessLiveClient.from_profile(account_mode) if account_mode else ExnessLiveClient.from_env()
        account = client.read_account()
        settings = account.get("settings", {}) if isinstance(account.get("settings"), dict) else {}
        if settings.get("trade_mode") != "enabled":
            raise ValueError("Exness account trading mode is disabled; close operation is unavailable")
        snapshot = client.read_snapshot()
        positions = snapshot.get("positions", [])
        if not isinstance(positions, list):
            raise ValueError("Exness snapshot did not return a valid positions list")
        position = next((p for p in positions if isinstance(p, dict)
                         and str(p.get("position_id", "")) == position_id), None)
        if position is None:
            raise ValueError("Position was not found in the current Exness account snapshot")
        instrument = str(position.get("instrument", "")).strip().upper()
        side = str(position.get("direction", position.get("side", ""))).strip().lower()
        volume = str(position.get("volume", "")).strip()
        if not instrument or side not in {"buy", "sell"} or not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", volume):
            raise ValueError("Open position snapshot lacks valid instrument, side, or volume; close request refused")
        journal_key = _exness_journal_key(account_mode, idempotency_key)
        reserve_request(journal_key, {"action": "close", "position_id": position_id,
            "instrument": instrument, "side": side, "volume": volume}, 3)
        try:
            conditions = client.read_instrument_conditions(instrument)
            tick = client.read_tick(instrument)
            digits = conditions.get("point_digits")
            if isinstance(digits, int):
                record_execution_quote(account_mode=account_mode, client_request_id=idempotency_key,
                    instrument=instrument, action="close", bid=tick["bid"], ask=tick["ask"],
                    quote_timestamp=tick["timestamp"], point_digits=digits)
        except Exception as quote_exc:
            logging.warning("Could not record pre-close quote for slippage analysis: %s", type(quote_exc).__name__)
        try:
            result = client.close_position(position_id, idempotency_key)
            update_request(journal_key, "accepted", str(result["operation_id"]), "Close ACK accepted; final close confirmation pending")
        except (ExnessAPIError, ValueError) as exc:
            state = "unknown" if isinstance(exc, ExnessAPIError) and "outcome is unknown" in str(exc).lower() else "rejected"
            update_request(journal_key, state, detail=str(exc))
            raise
        return {"broker": "Exness", "account_mode": account_mode, "close_request_accepted": True,
                "final_close_confirmed": False, "operation": result,
                "warning": "Close ACK is not final close confirmation; reconcile the operation status."}
    except (ExnessConfigError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ExnessAPIError as exc:
        _raise_exness_api_http_error(exc)


@app.get("/exness/live/journal")
def exness_live_journal(account_mode: str, limit: int = 20):
    if account_mode not in {"demo", "real"}:
        raise HTTPException(status_code=422, detail="account_mode must be demo or real")
    return {"account_mode": account_mode, "requests": recent_requests(limit, account_mode=account_mode),
            "execution": "journal_only"}


@app.get("/exness/api/instruments")
def exness_api_instruments():
    """List instruments available to the configured Exness account (read-only)."""
    try:
        client = ExnessReadOnlyClient.from_env()
        data = client.read_instruments()
        return {"broker": "Exness", "instruments": data.get("instruments", []), "execution": "disabled"}
    except ExnessConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except ExnessAPIError as exc:
        _raise_exness_api_http_error(exc)


@app.get("/exness/accounts/{account_mode}/connectivity")
def exness_account_connectivity(account_mode: str):
    """Bounded, account-scoped, read-only Exness connectivity inventory."""
    if account_mode not in {"demo", "real"}:
        raise HTTPException(status_code=422, detail="account_mode must be demo or real")
    if not exness_profile_status().get(account_mode, {}).get("configured", False):
        return {
            "broker": "Exness", "account_mode": account_mode,
            "configured": False, "connection_verified": False,
            "status": "not_configured", "checks": {},
            "execution": "read_only_discovery_no_orders_sent",
        }

    checks: dict[str, dict] = {}
    result = {
        "broker": "Exness", "api": "Trader API", "account_mode": account_mode,
        "configured": True, "connection_verified": False,
        "account_id_suffix": None, "access_point_host": None,
        "account": {}, "limits": {}, "snapshot": {},
        "instrument_count": 0, "instruments": [],
        "checks": checks, "execution": "read_only_discovery_no_orders_sent",
    }

    def safe_fields(payload: dict, allowed: tuple[str, ...]) -> dict:
        if not isinstance(payload, dict):
            return {}
        scalar_types = (str, int, float, bool, type(None))
        summary = {}
        for key in allowed:
            value = payload.get(key)
            if isinstance(value, scalar_types):
                summary[key] = value
            elif key == "rate_limits" and isinstance(value, dict):
                summary[key] = {
                    str(nested_key): nested_value
                    for nested_key, nested_value in value.items()
                    if str(nested_key) == "requests" and isinstance(nested_value, scalar_types)
                }
        return summary

    try:
        client = ExnessReadOnlyClient.from_profile(account_mode)
        result["account_id_suffix"] = client.account_id[-4:]
        try:
            access_point = client.discover_access_point()
            result["access_point_host"] = urlsplit(access_point).hostname
            checks["access_point"] = {"status": "ok"}
        except ExnessAPIError as exc:
            checks["access_point"] = {"status": "error", "error": str(exc)[:240]}
            result["status"] = "partially_connected"
            return result

        try:
            account = client.read_account()
            if str(account.get("account_id", "")) != client.account_id:
                raise ValueError("Exness account identity did not match selected profile")
            settings = account.get("settings") if isinstance(account.get("settings"), dict) else {}
            result["account"] = {
                **safe_fields(account, (
                    "currency", "balance", "equity", "margin", "free_margin",
                    "leverage", "account_type", "name", "trade_mode", "account_status",
                )),
                "settings": safe_fields(settings, (
                    "trade_mode", "account_status", "leverage",
                    "margin_call_level", "stop_out_level",
                )),
            }
            checks["account"] = {"status": "ok", "identity_verified": True}
        except (ExnessAPIError, ValueError) as exc:
            checks["account"] = {"status": "error", "error": str(exc)[:240]}

        for name, reader, allowed in (
            ("limits", client.read_limits, ("rate_limits", "limits", "history", "market_data")),
            ("snapshot", client.read_snapshot, (
                "balance", "equity", "margin", "free_margin", "positions", "orders", "pending_orders", "account",
            )),
        ):
            try:
                payload = reader()
                summary = safe_fields(payload, allowed)
                if name == "snapshot":
                    for collection in ("positions", "orders", "pending_orders"):
                        if isinstance(payload.get(collection), list):
                            summary[collection + "_count"] = len(payload[collection])
                            summary.pop(collection, None)
                result[name] = summary
                checks[name] = {"status": "ok", "fields": sorted(str(key) for key in allowed if key in payload)}
            except ExnessAPIError as exc:
                checks[name] = {"status": "error", "error": str(exc)[:240]}

        try:
            payload = client.read_instruments()
            raw = payload.get("instruments", [])
            symbols = []
            if isinstance(raw, list):
                for item in raw:
                    symbol = item if isinstance(item, str) else (
                        item.get("instrument") or item.get("symbol") if isinstance(item, dict) else None
                    )
                    if isinstance(symbol, str) and re.fullmatch(r"[A-Za-z0-9._-]{1,32}", symbol):
                        symbols.append(symbol.upper())
            result["instruments"] = sorted(set(symbols))
            result["instrument_count"] = len(result["instruments"])
            checks["instruments"] = {
                "status": "ok",
                "returned_count": len(raw) if isinstance(raw, list) else 0,
                "valid_symbol_count": result["instrument_count"],
            }
        except ExnessAPIError as exc:
            checks["instruments"] = {"status": "error", "error": str(exc)[:240]}

        result["connection_verified"] = checks.get("account", {}).get("identity_verified") is True
        statuses = [item.get("status") for item in checks.values()]
        result["status"] = (
            "connected" if statuses and all(status == "ok" for status in statuses)
            else "partially_connected"
        )
        result["next_step"] = (
            "Audit instrument conditions, historical candles and live ticks separately; "
            "instrument listing alone does not prove market-data or execution support."
        )
        return result
    except ExnessConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@app.get("/exness/accounts/{account_mode}/universe")
def exness_account_instrument_universe(
    account_mode: str,
    refresh: bool = False,
    cursor: int = 0,
    batch_size: int = 10,
    probe_historical_data: bool = False,
):
    """Read-only, resumable account-scoped Exness instrument audit."""
    if account_mode not in {"demo", "real"}:
        raise HTTPException(status_code=422, detail="account_mode must be demo or real")
    if cursor < 0 or batch_size < 1 or batch_size > 50:
        raise HTTPException(status_code=422, detail="cursor must be >= 0 and batch_size must be 1..50")
    if not exness_profile_status().get(account_mode, {}).get("configured", False):
        return {"broker": "Exness", "account_mode": account_mode,
                "configured": False, "status": "not_configured", "instruments": [],
                "next_cursor": None, "has_more": False, "audit_complete": False,
                "execution": "read_only_universe_audit_no_orders_sent"}
    try:
        client = ExnessReadOnlyClient.from_profile(account_mode)
        account = client.read_account()
        if str(account.get("account_id", "")) != client.account_id:
            raise ValueError("Exness account identity did not match the selected profile")
        account_settings = account.get("settings") if isinstance(account.get("settings"), dict) else {}
        account_trade_mode = account_settings.get("trade_mode")
        account_status = account_settings.get("account_status")
        cache_key = f"{account_mode}:{client.account_id}:{account_trade_mode}:{account_status}:conditions:{cursor}:{batch_size}:history:{int(probe_historical_data)}"
        cached = _EXNESS_UNIVERSE_AUDIT_CACHE.get(cache_key)
        if cached and not refresh and time.time() - cached[0] < 900:
            result = dict(cached[1])
            result["cache"] = "hit"
            return result
        if refresh and cursor == 0:
            _AUTO_SCAN_UNIVERSE_CACHE.pop(f"{account_mode}:{client.account_id}", None)
        symbols = _auto_scan_universe(client, account_mode)
        if cursor > len(symbols):
            raise ValueError("cursor is beyond the end of the current Exness instrument universe")
        page_symbols = symbols[cursor:cursor + batch_size]
        instruments = []
        rate_limited = False
        retry_after_seconds = 60
        next_cursor = cursor
        for offset, symbol in enumerate(page_symbols):
            absolute_index = cursor + offset
            try:
                conditions = client.read_instrument_conditions(symbol)
                item = classify_instrument(symbol, conditions)
                if probe_historical_data:
                    from datetime import datetime, timedelta, timezone
                    from timeframe_catalog import EXNESS_CANDLE_TIMEFRAMES
                    history_start = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
                    timeframe_results = {}
                    for display_timeframe, api_timeframe in EXNESS_CANDLE_TIMEFRAMES.items():
                        try:
                            history = client.read_candles(
                                symbol, api_timeframe, history_start, count=1, price_type="bid"
                            )
                            candles = history.get("candles", []) if isinstance(history, dict) else []
                            timeframe_results[display_timeframe] = bool(candles)
                        except ExnessAPIError as probe_exc:
                            if "HTTP 429" in str(probe_exc) or "cooldown active" in str(probe_exc).lower():
                                rate_limited = True
                                retry_match = re.search(r"retry_after_seconds=(\d+)", str(probe_exc))
                                retry_after_seconds = max(1, min(900, int(retry_match.group(1)))) if retry_match else 60
                                timeframe_results[display_timeframe] = None
                                break
                            timeframe_results[display_timeframe] = False
                    item["historical_data_by_timeframe"] = timeframe_results
                    item["historical_data_supported"] = (
                        all(value is True for value in timeframe_results.values())
                        if len(timeframe_results) == len(EXNESS_CANDLE_TIMEFRAMES) else None
                    )
                    item["historical_probe_timeframes_checked"] = list(timeframe_results)
                item["account_trade_mode"] = account_trade_mode
                item["account_status"] = account_status
                if account_trade_mode is not None and account_trade_mode != "enabled":
                    item["trade_supported_by_conditions"] = False
                    item["trade_reason"] = "account_trade_mode_not_enabled"
                elif account_status is not None and account_status != "active":
                    item["trade_supported_by_conditions"] = False
                    item["trade_reason"] = "account_status_not_active"
                instruments.append(item)
                next_cursor = absolute_index if rate_limited else absolute_index + 1
            except ExnessAPIError as exc:
                if "HTTP 429" in str(exc) or "cooldown active" in str(exc).lower():
                    rate_limited = True
                    retry_match = re.search(r"retry_after_seconds=(\d+)", str(exc))
                    retry_after_seconds = max(1, min(900, int(retry_match.group(1)))) if retry_match else 60
                    instruments.append({
                        "instrument": symbol, "category": "unknown",
                        "category_source": "not_checked_rate_limit",
                        "market_data_supported": None,
                        "trade_supported_by_conditions": False, "execution_eligible": False,
                        "trade_reason": "audit_deferred_api_rate_limit",
                    })
                    next_cursor = absolute_index
                else:
                    instruments.append({
                        "instrument": symbol, "category": "unknown",
                        "category_source": "conditions_request_failed",
                        "market_data_supported": None, "historical_data_supported": None,
                        "trade_supported_by_conditions": False, "execution_eligible": False,
                        "trade_reason": "instrument_conditions_unavailable",
                        "conditions_error": str(exc),
                    })
                    next_cursor = absolute_index + 1
            if rate_limited:
                for remaining in page_symbols[offset + 1:]:
                    instruments.append({
                        "instrument": remaining, "category": "unknown",
                        "category_source": "not_checked_rate_limit",
                        "market_data_supported": None, "historical_data_supported": None,
                        "trade_supported_by_conditions": False, "execution_eligible": False,
                        "trade_reason": "audit_deferred_api_rate_limit",
                    })
                break
        if not page_symbols:
            next_cursor = cursor
        counts = {}
        market_class_counts = {}
        for item in instruments:
            category = item.get("category", "unknown")
            counts[category] = counts.get(category, 0) + 1
            market_class = item.get("market_class", "unverified")
            market_class_counts[market_class] = market_class_counts.get(market_class, 0) + 1
        audit_complete = next_cursor >= len(symbols) and not rate_limited
        result = {
            "broker": "Exness", "account_mode": account_mode,
            "account_id_suffix": client.account_id[-4:],
            "account_trade_mode": account_trade_mode,
            "account_status": account_status,
            "instrument_count": len(instruments), "universe_count": len(symbols),
            "cursor": cursor, "next_cursor": next_cursor,
            "batch_size": batch_size, "has_more": next_cursor < len(symbols),
            "audit_complete": audit_complete, "rate_limited": rate_limited,
            "retry_after_seconds": retry_after_seconds if rate_limited else None,
            "category_counts": counts, "market_class_counts": market_class_counts, "instruments": instruments,
            "api_documented_exclusions": {
                "stocks": "not_supported_for_trading_or_market_data_by_current_Trader_API",
                "indices": "not_supported_for_trading_or_market_data_by_current_Trader_API",
            },
            "execution": "read_only_audit_no_orders_sent",
            "important": "Instrument-list membership and conditions do not prove live tick/WebSocket availability; verify the live tick stream separately.",
            "cache": "miss",
        }
        if not rate_limited:
            _EXNESS_UNIVERSE_AUDIT_CACHE[cache_key] = (time.time(), result)
        return result
    except ExnessConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except ExnessAPIError as exc:
        _raise_exness_api_http_error(exc)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@app.get("/exness/api/candles")
def exness_api_candles(instrument: str, timeframe: str, start: str,
                       count: int = 300, price_type: str = "bid", account_mode: Optional[str] = None):
    """Read historical Exness OHLC candles. This endpoint cannot place trades."""
    try:
        if account_mode not in {None, "demo", "real"}:
            raise ValueError("account_mode must be demo or real")
        client = ExnessReadOnlyClient.from_profile(account_mode) if account_mode else ExnessReadOnlyClient.from_env()
        data = client.read_candles(instrument, timeframe, start, count, price_type)
        return {"broker": "Exness", "account_mode": account_mode, "instrument": instrument, "timeframe": timeframe,
                "price_type": price_type, "candles": data["candles"], "execution": "disabled"}
    except ExnessConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ExnessAPIError as exc:
        _raise_exness_api_http_error(exc)


@app.get("/exness/api/analyze")
def exness_api_analyze(instrument: str, timeframe: str, start: str,
                       count: int = 300, price_type: str = "bid", mode: str = "forex",
                       account_mode: Optional[str] = None):
    """Fetch historical Exness candles and pass them directly into the analysis engine.

    Historical candles are deliberately marked non-live. This endpoint is read-only
    and returns an observation only; it never submits or stages an order.
    """
    timeframe_map = EXNESS_CANDLE_TIMEFRAMES
    if timeframe not in timeframe_map:
        raise HTTPException(status_code=422, detail=f"Supported analysis timeframes: {', '.join(TIMEFRAMES)}")
    if mode not in {"forex", "fixed_time"}:
        raise HTTPException(status_code=422, detail="mode must be forex or fixed_time")
    if not isinstance(count, int) or count < 60 or count > 1000:
        raise HTTPException(status_code=422, detail="count must be between 60 and 1000")
    try:
        if account_mode not in {None, "demo", "real"}:
            raise ValueError("account_mode must be demo or real")
        client = ExnessReadOnlyClient.from_profile(account_mode) if account_mode else ExnessReadOnlyClient.from_env()
        raw = client.read_candles(instrument, timeframe_map[timeframe], start, count, price_type)
        expected_seconds = TIMEFRAME_SECONDS[timeframe]
        now_ts = int(datetime.now(timezone.utc).timestamp())
        normalized = []
        spread_close_values = []
        forming_candles_excluded = 0
        for item in raw.get("candles", []):
            if not isinstance(item, dict):
                raise ValueError("Unexpected Exness candle item")
            stamp = item.get("timestamp", item.get("time", item.get("datetime")))
            if isinstance(stamp, str):
                parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    raise ValueError("Exness candle timestamps must include a timezone")
                stamp = int(parsed.timestamp())
            elif isinstance(stamp, (int, float)) and not isinstance(stamp, bool) and math.isfinite(stamp) and stamp > 0:
                stamp = int(stamp / 1000) if stamp > 10_000_000_000 else int(stamp)
            else:
                raise ValueError("Exness candle is missing a valid time field")
            if stamp > now_ts + 5:
                raise ValueError("Exness returned a future-dated candle")
            if stamp + expected_seconds > now_ts:
                forming_candles_excluded += 1
                continue
            if price_type == "both":
                bid, ask = item.get("bid"), item.get("ask")
                if not isinstance(bid, dict) or not isinstance(ask, dict):
                    raise ValueError("Exness bid/ask candle payload is incomplete")
                values = {key: (float(bid[key]) + float(ask[key])) / 2.0
                          for key in ("open", "high", "low", "close")}
                spread_close = float(ask["close"]) - float(bid["close"])
                if not math.isfinite(spread_close) or spread_close < 0:
                    raise ValueError("Exness bid/ask spread is invalid")
                spread_close_values.append(spread_close)
            else:
                side = item.get(price_type)
                values = side if isinstance(side, dict) else item
            normalized.append(Candle(
                timestamp=stamp,
                open=float(values["open"]), high=float(values["high"]),
                low=float(values["low"]), close=float(values["close"]),
                volume=float(item["volume"]) if item.get("volume") is not None else None,
            ))
        if len(normalized) < 60:
            raise ValueError("Exness returned fewer than 60 completed candles")
        if len(normalized) > count:
            raise ValueError("Exness returned more candles than requested")
        _validate_request_candles(normalized)
        timestamp_gaps = []
        for previous, current in zip(normalized, normalized[1:]):
            delta = current.timestamp - previous.timestamp
            if delta < expected_seconds * 0.9:
                raise ValueError("Exness candle timestamps do not match the requested timeframe")
            if delta > expected_seconds * 1.5:
                timestamp_gaps.append({
                    "from_timestamp": previous.timestamp,
                    "to_timestamp": current.timestamp,
                    "elapsed_seconds": delta,
                    "expected_interval_seconds": expected_seconds,
                    "missing_intervals_estimate": max(1, int(round(delta / expected_seconds)) - 1),
                })
        request = AnalyzeRequest(symbol=instrument, timeframe=timeframe, mode=mode, candles=normalized)
        result = analyze(request, source="Exness Trader API historical candles", live=False)
        payload = result.model_dump()
        latest_age_seconds = max(0, now_ts - (normalized[-1].timestamp + expected_seconds))
        recent_window_start = normalized[max(0, len(normalized) - 20)].timestamp
        recent_gap_count = sum(1 for gap in timestamp_gaps if gap["to_timestamp"] >= recent_window_start)
        quality_blockers = []
        if latest_age_seconds > expected_seconds * 2:
            quality_blockers.append("stale_latest_completed_candle")
        if recent_gap_count:
            quality_blockers.append("recent_candle_gap_unclassified")
        payload.update({"broker": "Exness", "account_mode": account_mode,
                        "price_type": "mid" if price_type == "both" else price_type,
                        "candles_received": len(normalized), "execution": "disabled",
                        "data_is_historical": True,
                        "analysis_blocked_by_data_quality": bool(quality_blockers),
                        "data_quality": {
                            "source": "Exness Trader API",
                            "timestamp_semantics": "candle_open_time",
                            "timestamps_strictly_increasing": True,
                            "completed_candles_only": True,
                            "expected_interval_seconds": expected_seconds,
                            "latest_completed_candle_age_seconds": latest_age_seconds,
                            "freshness_status": "fresh" if latest_age_seconds <= expected_seconds * 2 else "stale",
                            "gap_count": len(timestamp_gaps),
                            "recent_gap_count": recent_gap_count,
                            "estimated_missing_intervals": sum(gap["missing_intervals_estimate"] for gap in timestamp_gaps),
                            "timestamp_gaps": timestamp_gaps[:100],
                            "gap_classification": "unknown_without_instrument_session_calendar" if timestamp_gaps else "no_gaps_detected",
                            "quality_blockers": quality_blockers,
                            "broker_source_verified": True,
                            "spread_observations": len(spread_close_values),
                            "average_close_spread_price": (sum(spread_close_values) / len(spread_close_values)
                                if spread_close_values else None),
                        }})
        if quality_blockers:
            payload["direction"] = "WAIT"
            payload["score"] = 0
            payload["quality"] = "rejected"
            payload["reasons"] = list(payload.get("reasons", [])) + [
                "تم حجب الإشارة: أحدث شمعة مكتملة قديمة أو توجد فجوة حديثة غير مصنفة في بيانات Exness."
            ]
            payload["risk_notes"] = list(payload.get("risk_notes", [])) + [
                "لا تعتمد على إشارة قبل وصول شموع مكتملة وحديثة واجتياز فحص الفجوات."
            ]
        return payload
    except ExnessConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ExnessAPIError as exc:
        _raise_exness_api_http_error(exc)
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"Invalid Exness candle payload: {type(exc).__name__}") from None


# ---------------------------------------------------------------------------
# Auto-live trading (opt-in). Every order still goes through exness_live_open_position,
# so all manual-path safety gates (env flags, 0.01 cap, SL/TP, 1 position, daily limit,
# idempotency) apply. Extra gates here: per-candle dedup, signal quality, daily equity-loss
# lock (fail-closed), 3-failure halt, and a kill switch.
# ---------------------------------------------------------------------------
class AutoLiveAccountSelectRequest(BaseModel):
    account_mode: str


class AutoLiveStartRequest(BaseModel):
    # Defaulted for the documented start contract. The demo exemption additionally
    # requires the field to have been sent explicitly, so a default never buys it.
    account_mode: str = "demo"
    instrument: str = Field(default="EURUSD", min_length=1, max_length=11, pattern=r"^[A-Za-z0-9._-]+$")
    timeframe: str = "5m"
    min_score: int = Field(default=90, ge=50, le=100)
    position_value: str = Field(default="100.00", min_length=1, max_length=24)
    ai_provider: str = ""  # optional advisory veto layer: gemini|groq|cloudflare|zai, empty = off
    scan_all_assets: bool = False
    require_trade_approval: bool = True
    # Required, with no default: a session never starts by omission. Demo may arm with
    # the app key alone when this is true; Real still needs the confirmation token.
    confirm: bool


def _live_execution_journal_persistent() -> bool:
    """Only an explicit deployment attestation can authorize new orders.

    DATABASE_URL currently backs the research journal, not live_execution_store.
    A durable mounted volume for the SQLite idempotency journal must be confirmed
    separately by the deployment operator.
    """
    return os.getenv("TSL_JOURNAL_PERSISTENT", "false").strip().lower() in {"1", "true", "yes", "on"}


def _live_daily_open_limit(account_mode: str | None = None) -> int:
    """Enforce the agreed three-opening-requests-per-UTC-day hard ceiling.

    Deployments may choose a stricter positive limit, but zero or a larger
    value can never disable or raise the application safety ceiling.

    The one exception is a demo exercise run, where the sample is the point: it gets the
    exercise ceiling, and only on the demo book. The real book keeps the three.
    """
    if str(account_mode or "").strip().lower() == "demo" and _exercise_env_requested():
        try:
            import exercise_mode
            return exercise_mode.max_daily_orders()
        except Exception:
            return 3
    try:
        configured = int(os.getenv("LIVE_TRADING_MAX_DAILY_TRADES", "3"))
    except (TypeError, ValueError):
        configured = 3
    return min(3, max(1, configured))


def _open_position_ceiling(account_mode: str | None) -> int:
    """How many open positions this account may hold. The demo exercise run may hold more."""
    if str(account_mode or "").strip().lower() == "demo" and _exercise_env_requested():
        try:
            import exercise_mode
            return exercise_mode.max_open_positions()
        except Exception:
            return 1
    return min(1, max(1, int(os.getenv("LIVE_TRADING_MAX_OPEN_POSITIONS", "1"))))


def _live_daily_loss_limit() -> float:
    """The configured daily loss threshold may be lower, never higher than two percent."""
    try:
        configured = float(os.getenv("LIVE_AUTO_MAX_DAILY_LOSS_PCT", "2"))
    except (TypeError, ValueError):
        configured = 2.0
    if configured <= 0:
        return 0.0
    return min(2.0, configured)


_DEMO_SINGLE_ENGINE_SWITCH = "LIVE_AUTO_DEMO_SINGLE_ENGINE"
_DEMO_SINGLE_ENGINE_ID_SWITCH = "LIVE_AUTO_DEMO_ENGINE"


def _demo_single_engine_allowed(account_mode: str) -> Optional[str]:
    """The one approved engine that may drive Demo automatic execution.

    This is the only path that lets Demo run without the full eight-engine
    batch. It never applies to Real: any mode other than demo gets None, so the
    ensemble requirement below still decides Real. It needs both
    LIVE_AUTO_DEMO_SINGLE_ENGINE=true and LIVE_AUTO_DEMO_ENGINE naming an engine
    the runtime can actually load: one of the approved eight, or one of the
    Demo-only engines, which are approved for this path alone and cannot join the
    ensemble. Anything else leaves the ensemble gate in force.
    """
    if account_mode != "demo":
        return None
    if os.getenv(_DEMO_SINGLE_ENGINE_SWITCH, "false").strip().lower() != "true":
        return None
    engine_id = os.getenv(_DEMO_SINGLE_ENGINE_ID_SWITCH, "").strip()
    if not engine_id:
        return None
    from decision_fusion import APPROVED_ENGINE_IDS
    from eight_engine_runtime import DEMO_ONLY_ENGINE_IDS
    if engine_id in APPROVED_ENGINE_IDS or engine_id in DEMO_ONLY_ENGINE_IDS:
        return engine_id
    return None


def _calibration_gate_block(account_mode: str, instrument: str, timeframe: str,
                            engine_report: dict) -> Optional[str]:
    """The calibration gate's veto as a reason string, or None when the cell may trade.

    Demo only: real is locked by its own flags, and this does not touch them. The gate asks
    whether this engine's realised hit rate on this instrument and timeframe clears the
    break-even rate this slot's measured cost implies, by more than chance would. It fails
    closed, and the reason names which state stopped it so a block can be read rather than
    guessed at.
    """
    if account_mode != "demo":
        return None
    engine_id = str((engine_report or {}).get("engine_id") or "").strip()
    if not engine_id:
        return "calibration_gate_blocked:no_engine_identified"
    try:
        import calibration_gate
        decision = calibration_gate.evaluate(engine_id, instrument, timeframe)
    except Exception as exc:  # noqa: BLE001 - a gate that cannot answer must not allow
        return "calibration_gate_blocked:gate_error_" + type(exc).__name__
    if decision.get("allowed") is True:
        return None
    return ("calibration_gate_blocked:" + str(decision.get("state"))
            + ":effective_" + str(decision.get("effective_observations", 0))
            + "_of_" + str(decision.get("minimum_effective_observations",
                                        calibration_gate.MIN_EFFECTIVE_OBSERVATIONS)))


def _run_demo_single_engine(engine_id: str, candles: list, timeframe: str,
                            instrument: str) -> dict:
    """Run exactly one approved engine and report it in ensemble shape.

    Demo only. The record says plainly that one engine ran, so nothing
    downstream can mistake it for an eight-engine ensemble.
    """
    from eight_engine_runtime import run_engine_forecast
    try:
        result = run_engine_forecast(engine_id, candles, timeframe, prediction_length=3)
    except Exception as exc:
        return {"complete": False, "engines_succeeded": 0, "engines_expected": 1,
                "engine_id": engine_id, "error": str(exc)[:500],
                "median_return_pct": None, "research_direction": "WAIT",
                "live_eligible": False, "demo_single_engine": True,
                "execution": "research_only_no_orders_sent"}
    return_pct = float(result["return_pct"])
    direction = "BUY" if return_pct > 0 else "SELL" if return_pct < 0 else "WAIT"
    return {
        "complete": True, "engines_succeeded": 1, "engines_expected": 1,
        "engine_id": engine_id, "active_engine_ids": [engine_id],
        "engines": [result], "failures": [],
        "median_return_pct": return_pct, "return_dispersion_pct": 0.0,
        "research_direction": direction,
        "instrument": str(instrument or "").strip().upper(), "timeframe": timeframe,
        "live_eligible": False, "demo_single_engine": True,
        "live_blockers": ["eight_engine_ensemble_not_integrated_for_live",
            "chronological_out_of_sample_calibration_not_completed",
            "spread_commission_slippage_cost_model_not_validated",
            "forecast_to_trade_thresholds_not_calibrated",
            "broker_execution_and_reconciliation_not_verified"],
        "execution": "research_only_no_orders_sent",
    }


def _demo_single_engine_consensus(engine_report: dict, strategy_report: dict,
                                  engine_id: str) -> dict:
    """Aligned one-engine consensus for the Demo-only automatic path.

    Same shape as fuse_research_decisions so the candidate and execution steps
    are unchanged, but engine_count is 1 and the record says it is not an
    ensemble. live_eligible stays False: this authorizes no order by itself.
    """
    from decision_fusion import APPROVED_REGIMES
    engine_direction = str(engine_report.get("research_direction", "WAIT")).upper()
    strategy_direction = str(strategy_report.get("direction", "WAIT")).upper()
    regime = str(strategy_report.get("market_regime", "unknown")).lower()
    blockers: list[str] = []
    if engine_report.get("complete") is not True:
        blockers.append("demo_single_engine_incomplete")
    if engine_direction not in {"BUY", "SELL"}:
        blockers.append("demo_single_engine_direction_not_actionable")
    if strategy_direction not in {"BUY", "SELL"}:
        blockers.append("strategy_direction_not_actionable")
    if engine_direction != strategy_direction:
        blockers.append("engine_strategy_direction_disagreement")
    if regime not in APPROVED_REGIMES:
        blockers.append("market_regime_not_approved_for_research_consensus")
    consensus = engine_direction if not blockers else "WAIT"
    return {
        "direction": consensus,
        "consensus_status": ("aligned_demo_single_engine_signal"
                             if consensus in {"BUY", "SELL"} else "blocked_wait"),
        "engine_direction": engine_direction,
        "engine_id": engine_id,
        "engine_count": 1,
        "engine_batch_complete": engine_report.get("complete") is True,
        "demo_single_engine": True,
        "strategy_direction": strategy_direction,
        "strategy_market_regime": regime,
        "strategy_agreement_ratio": strategy_report.get("agreement_ratio"),
        "strategy_score": strategy_report.get("score"),
        "blockers": blockers,
        "live_eligible": False,
        "execution": "research_only_no_orders_sent",
        "warning": ("One approved engine, Demo only: research evidence, not a calibrated "
                    "probability and not proof of profitability."),
    }


def _auto_live_flags(account_mode: str) -> Optional[str]:
    """Apply independent opt-in execution gates for Demo and Real profiles."""
    if account_mode not in {"demo", "real"}:
        return "account_mode must be demo or real"
    on = lambda name: os.getenv(name, "false").strip().lower() == "true"
    account_flag = "LIVE_TRADING_DEMO_ENABLED" if account_mode == "demo" else "LIVE_TRADING_REAL_ENABLED"
    if not on(account_flag):
        return account_flag + " is not true on the backend"
    # Real always needs the full integrated ensemble. Demo may run one approved
    # engine only when the explicit Demo-only switch names it; the switch is
    # ignored for every other mode.
    if _demo_single_engine_allowed(account_mode) is None:
        ensemble = model_registry().get("active_eight_engine_ensemble", {})
        if not ensemble.get("ready_for_live_execution", False):
            return "Eight-engine live ensemble is not integrated and approved; automatic orders are fail-closed"
        if not on("LIVE_AUTO_ENGINE_ENSEMBLE_READY"):
            return "LIVE_AUTO_ENGINE_ENSEMBLE_READY is not true on the backend"
    if account_mode == "real" and not on("LIVE_AUTO_REAL_ENABLED"):
        return "LIVE_AUTO_REAL_ENABLED is not true on the backend (real auto-trading is separately locked)"
    if account_mode == "demo" and not on("LIVE_AUTO_DEMO_ENABLED"):
        return "LIVE_AUTO_DEMO_ENABLED is not true on the backend"
    if not _live_execution_journal_persistent():
        return "Durable live execution journal storage is not confirmed; new positions are blocked"
    return None


_CANDLE_PAGE_LIMIT = 4


def _auto_live_market_data_age_limit(timeframe: str) -> int:
    """How old the newest closed bar's open may be before the cycle calls the feed stale.

    The fetch in _auto_live_candles accepts a bar that closed up to three intervals
    ago, which is four intervals from that bar's open. This gate measures from the
    open, so it allows four as well: a pair the fetch has just accepted must not be
    refused one step later. A feed that has stopped still ages past the limit.
    """
    return auto_live.INTERVALS[timeframe] * 4


# Bars already fetched for a series, so the next cycle can ask for the delta instead of
# re-downloading the whole window to learn one new bar. The broker's 429 on these fetches is
# the throughput ceiling on the sweep: a full pass was 172 slots x 513 bars.
_CANDLE_DELTA_MAX_MISSING = 12
_CANDLE_FETCH_STATS: dict[str, int] = {
    "delta_series": 0, "full_series": 0, "delta_fallbacks": 0,
    "delta_bars_requested": 0, "full_bars_requested": 0,
}


# The broker's throttling is the live ceiling on this project, so it is counted where the
# cooldown is set rather than inferred later from a proxy. Buckets are per UTC hour so a rate
# can be read without keeping a log.
_RATE_LIMIT_STATS: dict[str, Any] = {"total": 0, "last_at": 0, "by_hour": {}, "by_scope": {}}


def _note_rate_limit(scope: str, retry_seconds: int | None = None, now: int | None = None) -> None:
    stamp = int(now if now is not None else time.time())
    bucket = datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H")
    _RATE_LIMIT_STATS["total"] = int(_RATE_LIMIT_STATS.get("total", 0)) + 1
    _RATE_LIMIT_STATS["last_at"] = stamp
    hours = _RATE_LIMIT_STATS.setdefault("by_hour", {})
    hours[bucket] = int(hours.get(bucket, 0)) + 1
    for stale in sorted(hours)[:-24]:
        hours.pop(stale, None)
    scopes = _RATE_LIMIT_STATS.setdefault("by_scope", {})
    scopes[scope] = int(scopes.get(scope, 0)) + 1


def rate_limit_stats() -> dict[str, Any]:
    """How often the broker told us to slow down, per hour and by where it happened."""
    return {"total": int(_RATE_LIMIT_STATS.get("total", 0)),
            "last_at": int(_RATE_LIMIT_STATS.get("last_at", 0)),
            "by_hour": dict(_RATE_LIMIT_STATS.get("by_hour", {})),
            "by_scope": dict(_RATE_LIMIT_STATS.get("by_scope", {}))}


def candle_fetch_stats() -> dict[str, int]:
    """How many bars the sweep actually asked for, split by path."""
    return dict(_CANDLE_FETCH_STATS)


def _candle_history_key(client, instrument: str, timeframe: str) -> str:
    account = str(getattr(client, "account_id", "") or getattr(client, "account_mode", "") or "")
    return f"{account}|{instrument}|{timeframe}"


def _merge_candle_items(collected: dict[int, Candle], items, *, now_ts: int, seconds: int) -> int:
    """Parse broker candles into the collected map. Returns how many were added."""
    added = 0
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("invalid_exness_candle_item")
        stamp = item.get("timestamp", item.get("time", item.get("datetime")))
        if isinstance(stamp, str):
            parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError("exness_candle_timezone_missing")
            stamp = int(parsed.timestamp())
        elif isinstance(stamp, (int, float)) and not isinstance(stamp, bool) and math.isfinite(stamp) and stamp > 0:
            stamp = int(stamp / 1000) if stamp > 10_000_000_000 else int(stamp)
        else:
            raise ValueError("exness_candle_timestamp_invalid")
        if stamp > now_ts + 5:
            raise ValueError("exness_candle_timestamp_in_future")
        if stamp + seconds > now_ts:
            continue
        # Exness may return flat OHLC fields or nested bid/ask price legs.
        # The scanner requests bid candles, but accept a nested bid leg as well.
        prices = item.get("bid") if isinstance(item.get("bid"), dict) else item
        required_prices = ("open", "high", "low", "close")
        if any(prices.get(key) is None for key in required_prices):
            raise ValueError("exness_candle_ohlc_fields_missing")
        try:
            ohlc = {key: float(prices[key]) for key in required_prices}
            volume_raw = item.get("volume")
            volume = float(volume_raw) if volume_raw is not None else None
        except (TypeError, ValueError, OverflowError):
            raise ValueError("exness_candle_numeric_fields_invalid") from None
        if int(stamp) in collected:
            continue
        collected[int(stamp)] = Candle(timestamp=int(stamp), **ohlc, volume=volume)
        added += 1
    return added


def _validate_live_candles(out, client, instrument: str, timeframe: str, count: int,
                           now_ts: int):
    """The guards every returned window must pass, whichever path fetched it."""
    seconds = TIMEFRAME_SECONDS[timeframe]
    _validate_request_candles(out)
    if len(out) < count:
        raise ValueError("insufficient_completed_exness_candles")
    for previous, current in zip(out, out[1:]):
        if current.timestamp - previous.timestamp < seconds * 0.9:
            raise ValueError("exness_candle_timeframe_mismatch")
    # Judge a hole against the instrument's own trading calendar. Metals are shut daily,
    # so a two-hour hole in a one-hour series is the session, not missing data; a pair that
    # trades continuously has no closed seconds and keeps the strict allowance.
    import market_calendar
    sessions = market_calendar.sessions_for(client, instrument)
    recent = out[-3:]
    for previous, current in zip(recent, recent[1:]):
        delta = current.timestamp - previous.timestamp
        if delta < seconds * 0.9:
            raise ValueError("exness_candle_timeframe_mismatch")
        allowance = seconds * 1.5 + market_calendar.closed_seconds(
            sessions, previous.timestamp, current.timestamp)
        if delta > allowance:
            raise ValueError("exness_recent_candle_gap_detected")
    # A live feed lags a little. One extra interval of tolerance keeps a normal
    # delay, which was 31 seconds on the 5m feed, from skipping the pair, while a
    # feed that has actually stopped is still refused. A break extends the allowance by
    # exactly the closed time since that candle finished.
    age_after_close = now_ts - (out[-1].timestamp + seconds)
    age_allowance = seconds * 3 + market_calendar.closed_seconds(
        sessions, out[-1].timestamp + seconds, now_ts)
    if age_after_close < -5 or age_after_close > age_allowance:
        raise ValueError("exness_latest_closed_candle_is_stale")
    return out[-count:]


def _auto_live_candles_full(client, instrument: str, timeframe: str, count: int, key: str):
    """Fetch the whole window. The cold-cache path, and the answer whenever a delta fails."""
    tf = EXNESS_CANDLE_TIMEFRAMES[timeframe]
    seconds = TIMEFRAME_SECONDS[timeframe]
    now_ts = int(datetime.now(timezone.utc).timestamp())
    collected: dict[int, Candle] = {}

    window_start_ts = now_ts - seconds * (count + 3)
    for _ in range(_CANDLE_PAGE_LIMIT):
        start = datetime.fromtimestamp(window_start_ts, timezone.utc).isoformat()
        # Request one extra bar because Exness may include the currently forming candle.
        _CANDLE_FETCH_STATS["full_bars_requested"] += count + 1
        raw = client.read_candles(instrument, tf, start, count + 1, "bid")
        added = _merge_candle_items(collected, raw.get("candles", []),
                                    now_ts=now_ts, seconds=seconds)
        closed = [stamp for stamp in collected if stamp + seconds <= now_ts]
        if len(closed) >= count or added == 0:
            break
        # Ask for the window that ends just before the oldest bar we hold.
        window_start_ts = min(collected) - seconds * (count + 1)

    out = _validate_live_candles([collected[stamp] for stamp in sorted(collected)],
                                 client, instrument, timeframe, count, now_ts)
    _CANDLE_FETCH_STATS["full_series"] += 1
    candle_cache.series_put(key, out)
    return out


def _auto_live_candles_delta(client, instrument: str, timeframe: str, count: int,
                             held: list[Candle], key: str):
    """Ask only for the bars newer than the ones we already hold."""
    tf = EXNESS_CANDLE_TIMEFRAMES[timeframe]
    seconds = TIMEFRAME_SECONDS[timeframe]
    now_ts = int(datetime.now(timezone.utc).timestamp())
    last_held = held[-1].timestamp
    if last_held + seconds > now_ts:
        raise ValueError("candle_delta_held_bar_not_closed")
    newest_closed = (now_ts // seconds) * seconds - seconds
    if last_held >= newest_closed:
        # Nothing has closed since the newest bar we hold: no request at all. Asking anyway
        # would come back empty and send us to a full window for no reason.
        _CANDLE_FETCH_STATS["delta_series"] += 1
        return held[-count:]
    # How many bars have closed since the newest one we hold.
    missing = (newest_closed - last_held) // seconds
    if missing > _CANDLE_DELTA_MAX_MISSING:
        # Too far behind to chain safely: a gap this size is cheaper to answer whole.
        raise ValueError(f"candle_delta_too_far_behind:{missing}")
    start = datetime.fromtimestamp(last_held + seconds, timezone.utc).isoformat()
    # One extra bar because Exness may include the currently forming candle.
    _CANDLE_FETCH_STATS["delta_bars_requested"] += missing + 1
    raw = client.read_candles(instrument, tf, start, missing + 1, "bid")
    collected = {bar.timestamp: bar for bar in held}
    _merge_candle_items(collected, raw.get("candles", []), now_ts=now_ts, seconds=seconds)
    newer = [stamp for stamp in collected if stamp > last_held]
    if not newer:
        raise ValueError("candle_delta_returned_no_new_bars")
    # The hole that matters is at the seam: a delta that starts later than the bar after the
    # one we hold leaves a gap the recent-bar check would never look at, because it only
    # examines the newest three bars.
    import market_calendar
    sessions = market_calendar.sessions_for(client, instrument)
    seam = min(newer)
    allowance = seconds * 1.5 + market_calendar.closed_seconds(sessions, last_held, seam)
    if seam - last_held > allowance:
        raise ValueError("candle_delta_seam_gap")
    out = _validate_live_candles([collected[stamp] for stamp in sorted(collected)],
                                 client, instrument, timeframe, count, now_ts)
    _CANDLE_FETCH_STATS["delta_series"] += 1
    candle_cache.series_put(key, out)
    return out


def _auto_live_candles(client, instrument: str, timeframe: str, count: int = 512):
    """Fetch closed, correctly spaced, fresh Exness candles for live evaluation.

    Exness answers a candle request forward from the start it is given, and only
    with the history the account still holds, so a window that spans a weekend
    comes back short: 513 bars of 15m is about eight calendar days of market time
    and the account returns roughly 325. Rather than failing such a pair, walk one
    window further back at a time until the count is met or the history runs out.

    Once a series is held, ask only for the bars that are newer than it. The broker's 429 on
    these fetches is the sweep's throughput ceiling, and re-downloading 512 bars to learn one
    is what spends it. Anything that makes the delta untrustworthy - a cold cache, too many
    missing bars, an empty answer, a hole at the seam, or any guard the merged window fails -
    falls back to the whole window, which is the safe answer and is counted as such.
    """
    if timeframe not in EXNESS_CANDLE_TIMEFRAMES or not isinstance(count, int) or not 60 <= count <= 999:
        raise ValueError("invalid_live_candle_request")
    key = _candle_history_key(client, instrument, timeframe)
    held = candle_cache.series_get(key)
    if held:
        try:
            return _auto_live_candles_delta(client, instrument, timeframe, count, held, key)
        except Exception as exc:
            _CANDLE_FETCH_STATS["delta_fallbacks"] += 1
            logging.info("Candle delta unusable for %s %s (%s: %s); fetching the full window",
                         instrument, timeframe, type(exc).__name__, str(exc)[:120])
    return _auto_live_candles_full(client, instrument, timeframe, count, key)

_AUTO_SCAN_UNIVERSE_META: dict[str, dict[str, Any]] = {}


def _apply_cost_profile(pairs: list[tuple[str, str]]
                        ) -> tuple[list[tuple[str, str]], dict[str, dict[str, Any]]]:
    """Drop the slots the measured profile has pruned, and say which and why.

    The slot is the unit: an instrument can pay on the hour and not on five minutes, so the
    sweep keeps the frame that earns its place and drops the one that does not. The profile is
    measured from the feed and recomputed each time, so pruning is reversible - a slot whose
    spread tightens comes back on its own numbers, with no list to edit. A profile that cannot
    be read prunes nothing, because a missing measurement is not evidence against a slot.
    """
    try:
        import instrument_cost_profile
        pruned = instrument_cost_profile.pruned_slots()
    except Exception as exc:
        logging.error("Instrument cost profile unavailable (no pruning applied): %s: %s",
                      type(exc).__name__, str(exc)[:160])
        return list(pairs), {}
    if not pruned:
        return list(pairs), {}
    _SCAN_SLOT_PRUNE_META.clear()
    _SCAN_SLOT_PRUNE_META.update({
        key: {"instrument": row["instrument"], "timeframe": row["timeframe"],
              "median_cost_per_r": (row["feed"] or row["ledger"] or {}).get("median_cost_per_r"),
              "pruned_by": row["pruned_by"]}
        for key, row in pruned.items()})
    return [pair for pair in pairs if f"{pair[0]}|{pair[1]}" not in pruned], pruned


_SCAN_SLOT_PRUNE_META: dict[str, dict[str, Any]] = {}


def _auto_scan_universe(client, account_mode: str) -> list[str]:
    """Return the instruments this deployment scans, in the configured scope.

    The default scope is the curated liquid list (see scan_universe): the full universe
    is 153 instruments across four frames, 612 slots, which at a full ensemble cycle
    time is more than a day per sweep. LIVE_AUTO_SCAN_UNIVERSE=full restores the whole
    universe for anyone who wants it.
    """
    from scan_universe import AVAILABLE, eligible_universe, scan_mode, select_scan_universe
    mode = scan_mode()
    cache_key = f"{account_mode}:{getattr(client, 'account_id', '') or 'legacy'}:{mode}"
    cached = _AUTO_SCAN_UNIVERSE_CACHE.get(cache_key)
    if cached and time.time() - cached[0] < 300:
        return cached[1]
    payload = client.read_instruments()
    raw = payload.get("instruments", [])
    found: list[str] = []
    def visit(value):
        if isinstance(value, str):
            if re.fullmatch(r"[A-Za-z0-9._-]{1,11}", value): found.append(value.upper())
        elif isinstance(value, dict):
            for key in ("instrument", "name", "symbol", "code"):
                item = value.get(key)
                if isinstance(item, str) and re.fullmatch(r"[A-Za-z0-9._-]{1,11}", item):
                    found.append(item.upper()); break
            else:
                for item in value.values():
                    if isinstance(item, (dict, list)): visit(item)
        elif isinstance(value, list):
            for item in value: visit(item)
    visit(raw)
    # Avoid wasting scan cycles on stock/share and unclassified ticker symbols
    # (e.g. ABBV). Exness Trader API market-data support is not implied by the
    # account instrument list; only recognized supported market families enter
    # the scan. Candle availability is still checked per instrument/timeframe.
    from exness_universe import is_market_data_scan_candidate
    universe = sorted(symbol for symbol in set(found)
                      if is_market_data_scan_candidate(symbol))
    if not universe:
        raise ValueError("Exness returned no supported instrument symbols in recognized market categories for this account")
    excluded: dict[str, list[str]] = {}
    if mode == AVAILABLE:
        # Everything the account offers, minus what this app cannot size, with the reason
        # kept per instrument. The universe is allowed to be empty: a weekend or a fully
        # filtered set is a state to report, not an error to raise.
        account_currency = str(auto_live.get_state(account_mode).get("account_currency")
                               or os.getenv("TSL_ACCOUNT_CURRENCY", "USD")).upper()
        selected, excluded = eligible_universe(universe, account_currency)
        missing = []
    else:
        selected, missing = select_scan_universe(universe, mode)
        if mode == "curated" and not selected:
            # Fail visibly: a curated list that matches nothing means the account's symbol
            # names changed, and silently scanning the whole universe instead would hide it.
            raise ValueError("curated_scan_universe_matches_no_account_instrument")
    _AUTO_SCAN_UNIVERSE_META[cache_key] = {
        "scan_universe_mode": mode,
        "account_instruments": len(universe),
        "scanned_instruments": len(selected),
        "curated_missing": missing,
        "excluded_instruments": {reason: len(symbols) for reason, symbols in excluded.items()},
        "excluded_sample": {reason: symbols[:6] for reason, symbols in excluded.items()},
    }
    _AUTO_SCAN_UNIVERSE_CACHE[cache_key] = (time.time(), selected)
    return selected


def _auto_scan_pairs(universe: list[str]) -> list[tuple[str, str]]:
    """Stable account-instrument × configured-timeframe scan order.

    The frames come from configuration, not from every supported frame: a frame the sweep
    cannot trade profitably is a cycle spent finding that out again.
    """
    pairs = [(symbol, timeframe) for symbol in universe for timeframe in scan_timeframes()]
    return _apply_cost_profile(pairs)[0]


# Demo may size for a real sweep; the real account keeps the smallest cap that can still
# trade, because a demo position value must never become a real lot size.
DEFAULT_VOLUME_CAP = {"demo": "0.10", "real": "0.01"}


def _configured_live_volume_cap(account_mode: str = "demo"):
    """The volume cap for one account, per mode.

    Parsed so a malformed value cannot escape validation. The old shared
    LIVE_TRADING_MAX_VOLUME still applies as an upper bound for both modes when it is set,
    so an operator cannot raise the real cap by accident.
    """
    from decimal import Decimal, InvalidOperation
    # An unknown mode is treated as real: the conservative reading of "I don't know which
    # account this is" is the one that cannot put a large lot on the funded account.
    mode = account_mode if account_mode in DEFAULT_VOLUME_CAP else "real"
    variable = "LIVE_TRADING_MAX_VOLUME_" + mode.upper()
    raw = os.getenv(variable, DEFAULT_VOLUME_CAP[mode])
    shared = os.getenv("LIVE_TRADING_MAX_VOLUME", "").strip()
    try:
        cap = Decimal(raw)
        # Validated before the comparison, so a malformed shared value cannot disappear
        # into a min() and leave the mode's own default in place.
        if shared:
            shared_cap = Decimal(shared)
            if not shared_cap.is_finite() or shared_cap <= 0:
                raise ValueError("configured_volume_cap_invalid")
            cap = min(cap, shared_cap)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("configured_volume_cap_invalid") from None
    if not cap.is_finite() or cap <= 0:
        raise ValueError("configured_volume_cap_invalid")
    return cap


_CONVERSION_CROSS_CACHE: dict[str, tuple[float, float]] = {}


def _conversion_cross_price(client, symbol: str) -> float | None:
    """The newest price of a conversion symbol, cached for a minute.

    One quote per order preparation, not per cycle: the rate only has to be right enough
    to size a demo position, and a cached minute is far inside the broker's own tolerance.
    """
    name = str(symbol or "").strip().upper()
    if not name:
        return None
    cached = _CONVERSION_CROSS_CACHE.get(name)
    if cached and time.time() - cached[0] < 60:
        return cached[1]
    try:
        start = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        # The client validates against the broker's own frame names, so "1m" is rejected
        # where "M1" is accepted. This is why a yen pair could not be converted.
        payload = client.read_candles(name, EXNESS_CANDLE_TIMEFRAMES["1m"], start, 1, "bid")
        rows = payload.get("candles") or []
        last = rows[-1] if rows else None
        price = None
        if isinstance(last, dict):
            price = last.get("close")
            if price is None and isinstance(last.get("bid"), dict):
                price = last["bid"].get("close")
        price = float(price) if price is not None else None
    except Exception as exc:
        logging.warning("Conversion rate fetch failed for %s: %s", name, type(exc).__name__)
        return None
    if price is None or not math.isfinite(price) or price <= 0:
        return None
    _CONVERSION_CROSS_CACHE[name] = (time.time(), price)
    return price


def _auto_live_prepare_order(client, candidate: dict, candles: list, state: dict) -> dict:
    """Build a bounded, broker-rule-compliant order proposal; never submits it."""
    from decimal import Decimal
    from exness_live import validate_instrument_volume, validate_price_precision

    account = client.read_account()
    settings = account.get("settings", {}) if isinstance(account.get("settings"), dict) else {}
    if settings.get("trade_mode") != "enabled" or settings.get("account_status") != "active":
        raise ValueError("account_not_enabled_for_new_positions")
    currency = str(settings.get("currency", "")).upper()
    if not currency:
        raise ValueError("account_currency_unavailable")

    snapshot = client.read_snapshot()
    positions = snapshot.get("positions")
    account_state = snapshot.get("account_state")
    if not isinstance(positions, list) or not isinstance(account_state, dict):
        raise ValueError("account_snapshot_incomplete")
    if len(positions) >= _open_position_ceiling(candidate.get("account_mode")):
        raise ValueError("open_position_limit_reached")
    from daily_loss_guard import verify as verify_daily_loss
    max_loss = _live_daily_loss_limit()
    try:
        daily_risk = verify_daily_loss(
            client,
            max_loss_pct=max_loss,
            balance=account_state["balance"],
            equity=account_state["equity"],
            account_currency=currency,
            ttl_seconds=0,
        )
    except Exception as exc:
        auto_live.halt("daily_realized_pnl_unavailable")
        raise ValueError(
            "daily_realized_pnl_unavailable:" + type(exc).__name__ + ":" + str(exc)[:160]
        ) from None
    if daily_risk["breached"]:
        auto_live.halt("daily_realized_loss_limit_reached")
        raise ValueError("daily_realized_loss_limit_reached")

    conditions = client.read_instrument_conditions(candidate["instrument"])
    from exness_universe import classify_instrument
    market_classification = classify_instrument(candidate["instrument"], conditions)
    if market_classification.get("market_class") == "otc":
        raise ValueError("otc_execution_blocked_until_separate_validation")
    if conditions.get("trade_mode") != "enabled":
        raise ValueError("instrument_trading_disabled")
    category = str(conditions.get("category", "")).lower()
    if "stock" in category or category in {"index", "indices"}:
        raise ValueError("instrument_category_not_supported_by_trader_api")
    digits = conditions.get("point_digits")
    if not isinstance(digits, int):
        raise ValueError("instrument_price_precision_unavailable")

    candle_rows = [
        {"open": float(row.open), "high": float(row.high), "low": float(row.low), "close": float(row.close)}
        for row in candles[-512:]
    ]
    import entry_modes
    strategy_mode = str(state.get("strategy_mode", "") or entry_modes.BALANCED)
    levels = auto_live.compute_levels(candidate["direction"], candle_rows, digits,
                                      target_ratio=entry_modes.target_multiple(strategy_mode))
    if abs(float(levels["entry"]) - float(candidate["reference_price"])) > max(float(candidate["strategy_atr"]) * 0.25, 10 ** (-digits)):
        raise ValueError("candidate_reference_price_mismatch")
    # A pair that does not quote in the account currency is sizeable when the rate between
    # the two is known. The rate comes from a symbol the account already trades, never from
    # a constant, and a missing one still refuses the order.
    import notional_conversion
    conversion = notional_conversion.conversion_plan(
        conditions.get("base_currency"), conditions.get("quote_currency"), currency,
        float(levels["entry"]))
    if conversion.get("supported") and conversion.get("rate") is None:
        conversion = notional_conversion.resolve_rate(
            conversion, _conversion_cross_price(client, str(conversion.get("symbol") or "")))
    # An unresolved rate is passed through as nothing rather than raised here: the sizing
    # gate is the one place that decides what it can and cannot size, and it fails closed
    # on a missing rate with its own reason.
    quote_rate = conversion.get("rate")
    # Unknown account means real, the same conservative reading the cap itself uses.
    configured_cap = _configured_live_volume_cap(str(candidate.get("account_mode") or state.get("account_mode") or "real"))
    sized = auto_live.size_position(
        state.get("position_value", ""), levels["entry"], conditions, currency,
        hard_cap=str(configured_cap),
        quote_rate_to_account=str(quote_rate) if quote_rate is not None else None,
    )
    volume, notional = sized["volume"], sized["notional"]
    leverage = str(settings.get("leverage", "") or "")
    margin = ""
    try:
        if leverage:
            margin = format((Decimal(notional) / Decimal(leverage)).quantize(Decimal("0.01")), "f")
    except Exception:
        margin = ""
    # The automatic path builds the candidate he approves, so it has to be checked against the
    # same per-account cap the submission path uses. Without the cap here the old 0.01 default
    # refused every demo candidate sized above it.
    validate_instrument_volume(volume, conditions, hard_cap=configured_cap)
    # Two instruments that both carry the dollar are one bet seen twice, so the cap is on the
    # net dollar exposure of the book plus this trade, not on the number of positions.
    import dollar_exposure
    exposure = dollar_exposure.check(
        positions,
        (account_state or {}).get("equity") or (account_state or {}).get("balance"),
        candidate={"instrument": candidate.get("instrument"), "volume": volume,
                   "price": levels["entry"], "contract_size": conditions.get("contract_size")},
        # Demo exercise run only: the sample needs more than one position on a side, and the
        # exercise journal already counts correlated tickets as a single idea.
        allow_same_side=_exercise_mode_active(client, candidate.get("account_mode")),
    )
    try:
        auto_live.set_state(usd_exposure_net=exposure.get("projected_usd") or "",
                            usd_exposure_at=datetime.now(timezone.utc).isoformat())
    except Exception:
        logging.warning("Could not publish the dollar exposure reading")
    if not exposure["allowed"]:
        raise ValueError(exposure["reason"])
    validate_price_precision("stop_loss_price", levels["stop_loss"], conditions)
    validate_price_precision("take_profit_price", levels["take_profit"], conditions)
    risk_reward = abs(float(levels["take_profit"]) - float(levels["entry"])) / abs(float(levels["entry"]) - float(levels["stop_loss"]))
    sub_minimum_exception = ""
    if not math.isfinite(risk_reward):
        raise ValueError("risk_reward_not_finite")
    if risk_reward < 1.25:
        if not entry_modes.permits_sub_minimum_ratio(strategy_mode):
            raise ValueError("risk_reward_below_minimum")
        sub_minimum_exception = "mode_declared_nearer_target:" + strategy_mode
    return {
        "entry": levels["entry"], "stop_loss": levels["stop_loss"],
        "take_profit": levels["take_profit"], "volume": volume,
        "strategy_mode": strategy_mode, "risk_reward_exception": sub_minimum_exception,
        "notional": notional, "account_currency": currency,
        # What the approval is actually for: the lot that will be sent, what it is worth,
        # the margin it holds, and whether the target was clamped to fit the instrument.
        "requested_notional": sized["requested_notional"],
        "volume_clamped": sized["clamped"],
        "volume_min": sized["volume_min"],
        "volume_cap": sized["volume_cap"],
        "leverage": leverage,
        "margin": margin,
        "equity_snapshot": format(Decimal(str(account_state["equity"])), "f"),
        "risk_reward": round(risk_reward, 4),
        "daily_pnl": daily_risk,
        "max_daily_loss_pct": daily_risk["max_loss_pct"],
        "open_positions_before_order": len(positions),
        "status": "pretrade_checks_passed_waiting_for_explicit_approval",
    }


def _auto_live_execute_candidate(candidate: dict) -> dict:
    """Revalidate and submit one pre-authorized automatic candidate for its selected account."""
    mode = candidate.get("account_mode")
    if mode not in {"demo", "real"}:
        raise ValueError("automatic_candidate_account_mode_invalid")
    _execution_event("submit_started", str(mode), candidate)
    blocked = _auto_live_flags(mode)
    if blocked:
        raise ValueError("automatic_execution_gate:" + blocked)
    lifecycle = auto_live.get_state(mode)
    if lifecycle.get("lifecycle_status") != "healthy" or lifecycle.get("account_mode") != mode:
        raise ValueError("automatic_execution_requires_healthy_selected_account_lifecycle")
    if not _live_confirmation_configured():
        raise ValueError("automatic_execution_confirmation_secret_unavailable")
    client = ExnessReadOnlyClient.from_profile(mode)
    candles = _auto_live_candles(client, candidate["instrument"], candidate["timeframe"], count=513)
    latest = candles[-1]
    interval = auto_live.INTERVALS[candidate["timeframe"]]
    age = int(time.time()) - int(latest.timestamp)
    if age < interval or age > interval * 2:
        raise ValueError("automatic_execution_market_data_stale")
    if int(latest.timestamp) != int(candidate["candle_timestamp"]):
        raise ValueError("automatic_execution_signal_candle_superseded")
    prepared = _auto_live_prepare_order(client, candidate, candles, auto_live.get_state(mode))
    # Second cost stage: the screen may have used an earlier observation, but nothing is sent
    # on a stale one. A fresh quote is required here, and an unreadable quote refuses the
    # order instead of sending it blind.
    import trade_cost
    exercise = _exercise_mode_active(client, mode)
    entry_spread_pct = None
    entry_cost_per_r = None
    try:
        tick = client.read_tick(candidate["instrument"])
        bid, ask = float(tick["bid"]), float(tick["ask"])
        if bid > 0 and ask >= bid:
            entry_spread_pct = (ask - bid) / bid * 100.0
            entry_cost_per_r = trade_cost.cost_per_r(
                entry_spread_pct, prepared["entry"], prepared["stop_loss"])
    except Exception as exc:
        if not exercise:
            raise ValueError("cost_gate_fresh_quote_unavailable:" + type(exc).__name__) from None
    if not exercise:
        if entry_cost_per_r is None or entry_cost_per_r > trade_cost.MAX_COST_PER_R:
            raise ValueError("cost_gate_fresh_cost_per_r_above_ceiling")
        candidate["fresh_cost_per_r"] = entry_cost_per_r
    order = ExnessLiveOrderRequest(
        instrument=candidate["instrument"],
        side=str(candidate["direction"]).lower(),
        volume=prepared["volume"],
        stop_loss_price=prepared["stop_loss"],
        take_profit_price=prepared["take_profit"],
        idempotency_key=candidate["idempotency_key"],
    )
    ack = exness_live_open_position(order, mode, _live_confirmation_value())
    # The exercise journal needs the cost on the way in; a result without it is not evidence.
    try:
        import exercise_trades
        exercise_trades.record_open(candidate, prepared, ack, spread_pct=entry_spread_pct,
                                    cost_per_r=entry_cost_per_r)
    except Exception as exc:
        logging.warning("Exercise trade open record failed: %s", type(exc).__name__)
    return ack


def _position_supervisor_close(client, account_mode: str, position: dict, reason: str) -> dict:
    """Close one managed position through the same journal discipline as every other exit.

    The request id is derived from the position and the reason, so a retry after a restart
    sends the same idempotent close instead of a second one - the safety lives at the broker,
    not only in our own table.
    """
    from exness_live import ExnessLiveClient
    position_id = str(position.get("position_id", "")).strip()
    if not re.fullmatch(r"[0-9]{1,20}", position_id):
        raise ValueError("position_close_invalid_position_id")
    instrument = str(position.get("symbol", "")).strip().upper()
    reason_code = re.sub(r"[^a-z0-9_]", "", str(reason or "unknown").lower())[:16] or "unknown"
    request_id = f"tsl-posclose-{account_mode}-{position_id}-{reason_code}"
    journal_key = _exness_journal_key(account_mode, request_id)
    reserve_request(journal_key, {"action": "close", "position_id": position_id,
                                  "instrument": instrument,
                                  "reason": "position_supervisor:" + reason_code,
                                  "timeframe": str(position.get("timeframe", ""))}, 3)
    live_client = ExnessLiveClient.from_profile(account_mode)
    requested_price = None
    try:
        tick = live_client.read_tick(instrument)
        requested_price = tick.get("bid") if str(position.get("direction")).upper() == "BUY" else tick.get("ask")
    except Exception as quote_exc:
        logging.warning("Position close quote unavailable: %s", type(quote_exc).__name__)
    requested_at = time.time()
    try:
        result = live_client.close_position(position_id, request_id)
        update_request(journal_key, "accepted", str(result.get("operation_id", "")),
                       "Position supervisor close accepted; final broker confirmation pending")
    except Exception as exc:
        update_request(journal_key, "rejected", detail=str(exc)[:300])
        raise
    filled_at = time.time()
    try:
        import exercise_trades
        exercise_trades.record_close(position_id, exit_price=(result or {}).get("price"),
                                     reason=reason_code)
    except Exception as record_exc:
        logging.warning("Exercise trade close record failed: %s", type(record_exc).__name__)
    try:
        import execution_quality
        execution_quality.record(
            record_id=request_id, account_mode=account_mode, instrument=instrument,
            action="exit", side=str(position.get("direction", "")), requested_price=requested_price,
            filled_price=(result or {}).get("price"), requested_at=requested_at,
            filled_at=filled_at, order_id=str((result or {}).get("operation_id", "")),
            source="position_supervisor")
    except Exception as record_exc:
        logging.warning("Exit execution-quality record failed: %s", type(record_exc).__name__)
    return {"position_id": position_id, "reason": reason_code,
            "operation_id": str((result or {}).get("operation_id", ""))}


def _position_supervisor_pass(client, account_mode: str, timeframe: str) -> dict:
    """Register what the broker holds, then let every open position be evaluated once.

    The broker's own snapshot is the source of truth for what is open, so a position opened
    before a restart - or by another path - is picked up and managed rather than forgotten.
    """
    import candle_cache
    import position_manager
    import position_supervisor
    registered: list[str] = []
    try:
        snapshot = client.read_snapshot()
        positions = snapshot.get("positions") if isinstance(snapshot, dict) else None
        auto_live.set_state(position_snapshot_ok_at=str(int(time.time())), position_snapshot_error="")
    except Exception as exc:
        # The message, not just the type: this is how a local 429 cooldown came to look like
        # a broker fault for a whole night. ExnessAPIError carries the status and the retry
        # delay in its own text.
        logging.warning("Position supervisor snapshot unavailable: %s: %s",
                        type(exc).__name__, str(exc)[:200])
        auto_live.set_state(position_snapshot_ok_at="",
                            position_snapshot_error=(type(exc).__name__ + ":" + str(exc))[:200])
        positions = None
    if isinstance(positions, list):
        managed = {row["position_id"] for row in position_manager.open_positions()}
        for raw in positions:
            if not isinstance(raw, dict):
                continue
            position_id = str(raw.get("position_id", "")).strip()
            if not position_id or position_id in managed:
                continue
            side = str(raw.get("direction", raw.get("side", ""))).strip().upper()
            try:
                position_manager.open_position(
                    position_id=position_id, symbol=str(raw.get("instrument", "")).upper(),
                    timeframe=str(raw.get("timeframe", "") or timeframe or "5m"), direction=side,
                    entry=raw.get("price", raw.get("entry_price")),
                    stop_loss=raw.get("stop_loss"), take_profit=raw.get("take_profit"),
                    opened_at=int(time.time()))
                registered.append(position_id)
                try:
                    import exercise_trades
                    exercise_trades.bind_position(position_id,
                                                  instrument=str(raw.get("instrument", "")),
                                                  direction=side)
                except Exception as bind_exc:
                    logging.warning("Exercise trade bind failed: %s", type(bind_exc).__name__)
            except Exception as exc:
                logging.warning("Position %s could not be registered: %s", position_id,
                                type(exc).__name__)
    report = position_supervisor.run_pass(
        fetch_candles=lambda symbol, frame: candle_cache.shared(TIMEFRAME_SECONDS).get(
            symbol, frame, 200,
            lambda: _auto_live_candles(client, symbol, frame, count=200)),
        close_position=lambda position, reason: _position_supervisor_close(
            client, account_mode, position, reason))
    report["registered"] = registered
    if report.get("closed") or report.get("errors"):
        logging.info("Position supervisor (%s): registered=%s closed=%s held=%s errors=%s",
                     account_mode, registered, report.get("closed"), report.get("held"),
                     sorted(report.get("errors", {})))
    return report


def _auto_live_close_opposite_position(client, account_mode: str, instrument: str,
                                       timeframe: str, candle_timestamp: int,
                                       consensus: dict, research_only: bool = False) -> Optional[dict]:
    """Close an existing same-instrument position only on a calibrated opposite signal.

    This is a risk-reducing action, but remains separately disabled by default.
    It never opens or reverses a position and requires a healthy, protected,
    fully reconciled broker lifecycle before submitting an idempotent close.
    """
    if research_only or os.getenv("LIVE_AUTO_EXIT_ON_OPPOSITE_SIGNAL", "false").strip().lower() != "true":
        return None
    if not isinstance(consensus, dict) or consensus.get("live_eligible") is not True:
        return None
    if account_mode not in {"demo", "real"} or not re.fullmatch(r"[A-Za-z0-9._-]{1,11}", instrument):
        return None
    market_direction = str(consensus.get("direction", "")).upper()
    if market_direction not in {"BUY", "SELL"}:
        return None

    snapshot = client.read_snapshot()
    positions = snapshot.get("positions")
    if not isinstance(positions, list):
        raise ValueError("exit_position_snapshot_unavailable")
    matching = [p for p in positions if isinstance(p, dict)
                and str(p.get("instrument", "")).strip().upper() == instrument.upper()]
    if not matching:
        return None
    if len(matching) != 1:
        raise ValueError("exit_refused_multiple_positions_for_instrument")
    position = matching[0]
    position_id = str(position.get("position_id", "")).strip()
    side = str(position.get("direction", position.get("side", ""))).strip().lower()
    volume = str(position.get("volume", "")).strip()
    if not re.fullmatch(r"[0-9]{1,20}", position_id):
        raise ValueError("exit_refused_invalid_position_id")
    if side not in {"buy", "sell"} or not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", volume):
        raise ValueError("exit_refused_invalid_position_side_or_volume")
    if (market_direction == "BUY" and side != "sell") or (market_direction == "SELL" and side != "buy"):
        return None

    lifecycle = _reconcile_live_lifecycle(account_mode)
    if lifecycle.get("status") != "healthy" or lifecycle.get("positions") is None:
        raise ValueError("exit_refused_account_lifecycle_not_healthy")
    if int(lifecycle.get("positions", -1)) < 1:
        return None

    live_client = ExnessLiveClient.from_profile(account_mode)
    account = live_client.read_account()
    if str(account.get("account_id", "")) != str(live_client.account_id):
        raise ValueError("exit_refused_account_identity_mismatch")
    settings = account.get("settings", {}) if isinstance(account.get("settings"), dict) else {}
    if settings.get("trade_mode") != "enabled":
        raise ValueError("exit_refused_account_trade_mode_not_enabled")

    request_id = f"tsl-exit-{account_mode}-{position_id}-{int(candle_timestamp)}"
    journal_key = _exness_journal_key(account_mode, request_id)
    reserve_request(journal_key, {"action": "close", "position_id": position_id,
        "instrument": instrument.upper(), "side": side, "volume": volume,
        "reason": "calibrated_opposite_consensus", "timeframe": timeframe,
        "signal_candle_timestamp": int(candle_timestamp)}, 3)
    try:
        conditions = live_client.read_instrument_conditions(instrument)
        tick = live_client.read_tick(instrument)
        digits = conditions.get("point_digits")
        if isinstance(digits, int):
            record_execution_quote(account_mode=account_mode, client_request_id=request_id,
                instrument=instrument, action="close", bid=tick["bid"], ask=tick["ask"],
                quote_timestamp=tick["timestamp"], point_digits=digits)
    except Exception as quote_exc:
        logging.warning("Could not record pre-close quote for slippage analysis: %s", type(quote_exc).__name__)
    try:
        result = live_client.close_position(position_id, request_id)
        update_request(journal_key, "accepted", str(result["operation_id"]),
                       "Automatic opposite-signal close accepted; final broker confirmation pending")
    except (ExnessAPIError, ValueError, KeyError) as exc:
        state = "unknown" if isinstance(exc, ExnessAPIError) and "outcome is unknown" in str(exc).lower() else "rejected"
        update_request(journal_key, state, detail=str(exc)[:300])
        raise
    return {"decision": "EXIT_REQUEST_ACCEPTED", "account_mode": account_mode,
            "instrument": instrument.upper(), "position_id": position_id,
            "operation_id": str(result["operation_id"]),
            "final_close_confirmed": False,
            "reason": "calibrated_opposite_consensus",
            "execution": "close_only_idempotent_request_pending_reconciliation"}


def _verify_daily_loss_when_due(client, mode: str) -> None:
    """Record fresh daily-loss evidence on a schedule, without ever blocking a scan.

    The order path keeps its own fail-closed check; this exists so the status page can
    report a measured result instead of a constant, and so a broken pagination shows up
    while the account is idle rather than at the moment an order is being authorised.
    """
    try:
        from daily_loss_guard import is_due, record_failure, verify
        if not is_due(mode):
            return
        account = client.read_account()
        settings = account.get("settings", {}) if isinstance(account.get("settings"), dict) else {}
        currency = str(settings.get("currency", "")).upper()
        snapshot = client.read_snapshot()
        account_state = snapshot.get("account_state") if isinstance(snapshot, dict) else None
        if not isinstance(account_state, dict) or not currency:
            raise ValueError("account_snapshot_or_currency_unavailable")
        verify(client, max_loss_pct=_live_daily_loss_limit(),
               balance=account_state.get("balance"), equity=account_state.get("equity"),
               account_currency=currency, account_mode=mode, ttl_seconds=20)
    except Exception as exc:
        logging.warning("Daily loss guard verification deferred: %s", str(exc)[:160])
        try:
            from daily_loss_guard import record_failure
            record_failure(f"{type(exc).__name__}:{exc}", account_mode=mode)
        except Exception:
            logging.warning("Daily loss guard failure could not be recorded")


_SCAN_CONTINUING_DECISIONS = {"WAIT", "SKIPPED", "VETOED", "SIGNAL_CANDIDATE"}


def _scan_slot_can_continue(outcome: Any) -> bool:
    """Whether the scheduler may walk another scan slot in this same tick."""
    if not isinstance(outcome, dict):
        return False
    if str(outcome.get("decision", "")).upper() not in _SCAN_CONTINUING_DECISIONS:
        return False
    reason = str(outcome.get("reason", "")).lower()
    return not any(token in reason for token in
                   ("rate_limited", "cooldown", "halted", "unavailable_fail_closed"))


_INSTRUMENT_OPEN_CACHE: dict[str, tuple[float, bool]] = {}

# Pairs that trade through the weekend. Everything else follows the session clock when the
# broker's own calendar cannot be read.
_ALWAYS_OPEN_PAIRS = {"BTCUSD", "ETHUSD", "BCHUSD", "LTCUSD", "XRPUSD", "SOLUSD",
                      "ADAUSD", "DOGEUSD", "BNBUSD", "AVAXUSD"}


def _instrument_open_by_session_clock(instrument: str) -> bool:
    """Whether the session clock says this instrument's market is open right now."""
    if str(instrument or "").strip().upper() in _ALWAYS_OPEN_PAIRS:
        return True
    try:
        import session_filter
        return bool(session_filter.session_state(datetime.now(timezone.utc)).get("open", True))
    except Exception:
        return True


def _instrument_is_open(client, instrument: str, *, ttl_seconds: float = 300.0) -> bool:
    """Whether the broker's own calendar has this instrument trading right now.

    A shut instrument cannot produce a new candle, so spending a cycle on it is a slot
    spent on nothing. When the calendar cannot be read the instrument is treated as open:
    a missing calendar must never quietly remove coverage.
    """
    name = str(instrument or "").strip().upper()
    if not name:
        return True
    now = time.monotonic()
    cached = _INSTRUMENT_OPEN_CACHE.get(name)
    if cached and now - cached[0] < ttl_seconds:
        return cached[1]
    try:
        import market_calendar
        sessions = market_calendar.sessions_for(client, name)
        if sessions is None:
            # No calendar for this instrument. It used to count as open, and on a weekend
            # that sent the sweep into shut FX slots that could only answer "stale candle":
            # 55 such cycles against 10 real evaluations in one afternoon. Fall back to the
            # session clock for everything that is not a pair that trades around the clock.
            is_open = _instrument_open_by_session_clock(name)
        else:
            is_open = market_calendar.is_open(sessions, time.time())
    except Exception:
        is_open = True
    _INSTRUMENT_OPEN_CACHE[name] = (now, is_open)
    return is_open


def _cycle_seconds_field(cycle_started: float) -> dict[str, str]:
    """The measured duration of one cycle, as the status payload reads it.

    Written on every way a cycle can end. It used to be written only by done(), so an account
    whose cycles all ended in a consensus wait reported a null estimate forever even though the
    cycles were taking exactly as long as any other.
    """
    return {"scan_last_cycle_seconds": format(time.monotonic() - cycle_started, ".1f")}


_IDLE_REPLAY_LAST_AT = 0.0


def _idle_replay_cooldown_seconds() -> float:
    try:
        return max(60.0, float(os.getenv("TSL_IDLE_REPLAY_COOLDOWN_SECONDS", "900")))
    except (TypeError, ValueError):
        return 900.0


def _idle_replay_pass(client, mode: str, timeframe: str, *, idle_reason: str,
                      instruments: list[str] | None = None) -> dict:
    """Replay history while the cycle has nothing to trade, inside a budget it cannot overrun.

    Idle means a closed market or nothing tradeable. The pass is rate-limited, bounded by
    idle_replay's own clock and memory floors, and it never raises: whatever it does or
    cannot do is recorded and the cycle carries on.
    """
    global _IDLE_REPLAY_LAST_AT
    try:
        import idle_replay
    except Exception as exc:
        logging.warning("Idle replay unavailable: %s", type(exc).__name__)
        return {"skipped": "import_failed"}
    universe = [str(item) for item in (instruments or []) if str(item or "").strip()]
    if not idle_replay.should_replay(tradeable_instruments=len(universe),
                                     market_open=idle_reason != "market_closed"):
        return {"skipped": "not_idle"}
    now = time.monotonic()
    if now - _IDLE_REPLAY_LAST_AT < _idle_replay_cooldown_seconds():
        return {"skipped": "cooldown"}
    _IDLE_REPLAY_LAST_AT = now

    from exness_universe import infer_category
    from eight_engine_runtime import memory_headroom_mb
    import historical_validation
    import trade_cost

    def evaluate(symbol: str) -> dict:
        category, _source = infer_category(symbol)
        market = {"forex_candidate": "forex", "commodities_candidate": "metals",
                  "indices_candidate": "indices", "crypto_candidate": "crypto"}.get(category, "forex")
        if market == "metals" and symbol.startswith(("USOIL", "UKOIL", "XNG", "NGAS")):
            market = "energies"
        interval = EXNESS_CANDLE_TIMEFRAMES[timeframe]
        quoted = client.read_candles(
            symbol, interval,
            (datetime.now(timezone.utc) - timedelta(seconds=interval * 3)).isoformat(), 1, "both")
        spread_pct = trade_cost.spread_pct_from_candles(quoted, float(quoted[-1]["close"]))
        if spread_pct is None:
            # No cost observation means no net-of-cost replay. Recorded, never guessed.
            raise ValueError("replay_cost_unobserved")
        bars = client.read_candles(
            symbol, interval,
            (datetime.now(timezone.utc) - timedelta(seconds=interval * 600)).isoformat(), 600, "bid")
        report = historical_validation.walk_forward_evaluate(
            bars, symbol, timeframe, market=market,
            round_trip_cost_bps=round(spread_pct * 100.0, 4),
            strategy_config=strategy_config_store.get_config())
        families = [{"strategy": row.get("strategy_key"),
                     "closed_trades": row.get("closed_trades"),
                     "expectancy_bps": row.get("expectancy_bps")}
                    for row in (report.get("results") or []) if row.get("closed_trades")]
        families.sort(key=lambda row: (row.get("expectancy_bps") or 0.0), reverse=True)
        return {"symbol": symbol, "market": market, "bars": report.get("total_bars"),
                "cost_bps": round(spread_pct * 100.0, 4), "families": families[:3]}

    report = idle_replay.run(universe, evaluate, memory_probe=memory_headroom_mb)
    report["idle_reason"] = idle_reason
    logging.info(
        "Idle replay (%s): ran=%s failed=%s stopped=%s headroom=%sMB in %ss",
        idle_reason, [item["instrument"] for item in report.get("ran", [])],
        sorted(report.get("failed", {})), report.get("stopped_reason"),
        report.get("headroom_mb"), report.get("seconds"))
    try:
        import ai_supervisor
        ai_supervisor.record_event(
            event_id=f"idle-replay:{time.time_ns()}",
            account_mode=mode, event_type="idle_replay",
            payload={"status": "recorded", "component": "idle_replay",
                     "reason": idle_reason,
                     "details": {"ran": [item["instrument"] for item in report.get("ran", [])],
                                 "failed": report.get("failed", {}),
                                 "stopped_reason": report.get("stopped_reason"),
                                 "seconds": report.get("seconds"),
                                 "headroom_mb": report.get("headroom_mb")}})
    except Exception as exc:
        logging.warning("Idle replay event write failed: %s", type(exc).__name__)
    return report


def _demo_auto_approval(account_mode: str) -> bool:
    """Whether this account may place a candidate without a person approving it first.

    Demo only, and as a property of the account rather than a global switch: the demo exists
    to produce measurements, and a candidate that waits for a human who is asleep produces a
    queue instead. The real book is manual forever - this returns False for it whatever the
    environment says and whatever the state asks for, so no flag can turn real execution on.

    Every gate that already exists still runs on the demo path: cost eligibility, the veto,
    the loss brake and the pre-trade checks can all still refuse.
    """
    if str(account_mode or "").strip().lower() != "demo":
        return False
    return os.getenv("LIVE_AUTO_DEMO_AUTO_APPROVE", "true").strip().lower() == "true"


def _exercise_trade_summary() -> dict:
    """The exercise journal's tally, or an empty object when it has nothing to say."""
    try:
        import exercise_trades
        return exercise_trades.summary()
    except Exception:
        return {}


def _exercise_env_requested() -> bool:
    """Whether the deployment switched exercise mode on, without asking the broker."""
    try:
        import exercise_mode
        return exercise_mode.requested()
    except Exception:
        return False


def _exercise_mode_active(client, account_mode: str) -> bool:
    """Whether this cycle runs the demo exercise mode (see exercise_mode).

    Off unless the deployment asks for it, the book is the demo book, and the broker
    itself says the profile is a trial account. Any doubt - a failed broker read, an
    import error - leaves it off, and it never applies to the real book.
    """
    if str(account_mode or "").strip().lower() != "demo":
        return False
    try:
        import exercise_mode
        if not exercise_mode.requested():
            return False
        return exercise_mode.active(account_mode, exercise_mode.verified(client, account_mode))
    except Exception as exc:
        logging.warning("Exercise mode check failed; staying off: %s", type(exc).__name__)
        return False


def _execution_event(stage: str, account_mode: str, candidate: dict, *,
                     reason: str = "", error: BaseException | None = None,
                     extra: dict | None = None) -> None:
    """One durable record per execution stage.

    A candidate that passes every gate and then fails on its way to the broker used to leave
    no trace: the reason lived in `last_reason`, which the next thirty-second cycle
    overwrites. Two candidates did exactly that on 17 December and nobody can say why. Each
    stage now writes its own event, so the handoff is reconstructable after the fact.
    """
    try:
        import ai_supervisor
        payload: dict[str, Any] = {
            "stage": stage,
            "reason": str(reason)[:200],
            "candidate_id": str((candidate or {}).get("candidate_id", ""))[:80],
            "instrument": str((candidate or {}).get("instrument", ""))[:20],
            "timeframe": str((candidate or {}).get("timeframe", ""))[:8],
            "account_mode": str(account_mode or ""),
            "exception_type": type(error).__name__ if error is not None else "",
            "exception_message": str(error)[:200] if error is not None else "",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        for key, value in (extra or {}).items():
            if isinstance(value, (str, int, float, bool)):
                payload[str(key)] = value
        ai_supervisor.record_event(
            event_id=f"execution:{stage}:{payload['candidate_id']}:{int(time.time() * 1000)}",
            account_mode=account_mode if account_mode in {"demo", "real"} else "system",
            event_type="execution_status", payload=payload)
    except Exception as exc:
        logging.warning("Execution stage event failed (%s): %s", stage, type(exc).__name__)


def _may_execute_without_human(account_mode: str, state: dict) -> bool:
    """Whether this account may place a candidate with nobody approving it.

    Demo only, and never the real book. `require_trade_approval=0` plus unattended orders used
    to execute a real candidate, which contradicted the promise that the real account stays
    manual: two settings that were each reasonable alone added up to an unattended real book.
    The unattended branch is now routed through the same mode-aware gate, so those two settings
    can only ever mean "the demo does not need a person". An unattended real book would have to
    be written deliberately and reviewed on its own.
    """
    if str(account_mode or "").strip().lower() != "demo":
        return False
    if _demo_auto_approval(account_mode):
        return True
    return (str(state.get("require_trade_approval", "1")) == "0"
            and os.getenv("LIVE_AUTO_UNATTENDED_ORDERS_ENABLED", "false").strip().lower() == "true")


def candidate_strategy_allowed(dominant: str) -> tuple[bool, str]:
    """Whether the strategy that produced a candidate is a live rule.

    The owner kept two strategies live and disabled the other four behind a switch
    (2026-12-18). A disabled strategy still computes and still records its signal, so its
    evidence keeps accumulating, but a candidate it produced is evidence rather than a trade.
    An unattributed candidate is not refused here: no attribution is not evidence against it,
    and the other gates still decide.
    """
    from strategy_config_store import active_strategy_ids
    name = str(dominant or "").strip()
    if not name:
        return True, ""
    active = active_strategy_ids()
    if name in active:
        return True, ""
    return False, "strategy_disabled:" + name


def _auto_live_cycle() -> dict:
    """Run one serialized account cycle with matching isolated engine and strategy settings."""
    from contextlib import ExitStack
    with auto_live.active_account_cycle() as mode:
        with ExitStack() as stack:
            stack.enter_context(engine_config_store.account_scope(mode))
            stack.enter_context(strategy_config_store.account_scope(mode))
            return _auto_live_cycle_for_active_account()


def _auto_live_cycle_for_active_account() -> dict:
    """One evaluation pass. Safe to call repeatedly; acts at most once per closed candle."""
    st = auto_live.get_state()
    cycle_started = time.monotonic()
    if st["armed"] != "1":
        return {"decision": "IDLE"}
    mode, instrument, timeframe = st["account_mode"], st["instrument"], st["timeframe"]
    cooldown_until = int(st.get("market_data_cooldown_until", "0") or 0)
    if cooldown_until > int(time.time()):
        return {"decision": "WAIT", "reason": "exness_market_data_cooldown_active",
                "retry_after_seconds": cooldown_until - int(time.time()),
                "orders_sent": False}
    # Keep an existing opportunity available until it is accepted, rejected, or expires.
    # It no longer stops the scan: a pending 1h candidate used to freeze the whole sweep
    # for two hours, so the cursor now keeps moving and any further signal is recorded in
    # the shadow ledger instead of being queued. One candidate is shown at a time.
    pending_held = False
    if st.get("pending_candidate"):
        try:
            pending = json.loads(st["pending_candidate"])
            if int(time.time()) <= int(pending.get("expires_at", 0)):
                pending_held = True
            else:
                auto_live.set_state(pending_candidate="", pending_expires_at="0", pending_candidate_id="")
        except (TypeError, ValueError):
            auto_live.set_state(pending_candidate="", pending_expires_at="0", pending_candidate_id="")
    now = datetime.now(timezone.utc).isoformat()
    scan_context: dict[str, Any] = {}

    def advance_scan(candle_ts: Optional[int] = None):
        if not scan_context:
            return
        cursor = int(scan_context["cursor"])
        total = int(scan_context["total"])
        updates: dict[str, Any] = {
            "scan_cursor": (cursor + 1) % total,
            "scan_processed": int(st.get("scan_processed", "0")) + 1,
            "scan_last_instrument": instrument,
            "scan_last_timeframe": timeframe,
        }
        # When this slot was last spent a cycle on, whatever the outcome. This is what the
        # scheduler ranks by; the candle map below only says which candle we judged, and a
        # WAIT path has no new candle to record, which is what froze the sweep.
        try:
            looked = json.loads(st.get("scan_slot_looked_at", "{}"))
            if not isinstance(looked, dict):
                looked = {}
        except (TypeError, ValueError):
            looked = {}
        looked[f"{instrument}|{timeframe}"] = int(time.time())
        if len(looked) > 3000:
            looked = dict(list(looked.items())[-2500:])
        updates["scan_slot_looked_at"] = json.dumps(looked, separators=(",", ":"))
        if candle_ts is not None:
            try:
                seen = json.loads(st.get("scan_candle_cursors", "{}"))
                if not isinstance(seen, dict):
                    seen = {}
            except (TypeError, ValueError):
                seen = {}
            seen[f"{instrument}|{timeframe}"] = int(candle_ts)
            if len(seen) > 3000:
                seen = dict(list(seen.items())[-2500:])
            updates["scan_candle_cursors"] = json.dumps(seen, separators=(",", ":"))
        auto_live.set_state(**updates)

    def done(decision: str, reason: str, candle_ts: Optional[int] = None,
             advance: bool = False, worked: bool = False):
        fields = {"last_decision": decision, "last_reason": reason[:200], "last_run_at": now}
        # Only a cycle that actually evaluated a market is a measurement of a sweep slot. A
        # cycle that found no new closed candle took half a second and would otherwise
        # overwrite the timing and collapse the sweep estimate.
        if worked:
            fields.update(_cycle_seconds_field(cycle_started))
        if candle_ts is not None and not scan_context:
            fields["last_candle_ts"] = candle_ts
        auto_live.set_state(**fields)
        if advance:
            advance_scan(candle_ts)
        try:
            ai_supervisor.record_event(
                event_id=f"auto-cycle:{time.time_ns()}",
                account_mode=mode if mode in {"demo", "real"} else "system",
                event_type="risk_gate" if decision in {"RISK_BLOCKED", "HALTED", "WAIT"} else "execution_status",
                payload={"instrument": instrument, "timeframe": timeframe,
                         "decision": decision, "reason": reason[:180],
                         "status": "blocked_or_waiting" if decision in {"RISK_BLOCKED", "HALTED", "WAIT"} else "observed"}
            )
        except Exception as exc:
            logging.warning("AI supervisor cycle journal write failed: %s", type(exc).__name__)
        return {"decision": decision, "reason": reason}

    if mode not in {"demo", "real"}:
        auto_live.halt("invalid_account_mode")
        return {"decision": "HALTED", "reason": "invalid_account_mode"}
    research_only = st.get("research_only", "0") == "1"
    if not research_only:
        blocked = _auto_live_flags(mode)
        if blocked:
            auto_live.halt(blocked); return {"decision": "HALTED", "reason": blocked}

    # Unified fresh-market signal cycle: the eight model forecasts and six OHLC
    # strategy families use the same rolling window of recently closed candles.
    # This scanner may emit non-executable candidates; order authorization and
    # broker submission remain separate, fail-closed lifecycle stages.
    try:
        from eight_engine_runtime import memory_headroom_mb
        minimum_headroom = max(256, int(os.getenv("TSL_ENGINE_MIN_HEADROOM_MB", "450")))
        available_headroom = memory_headroom_mb()
        if available_headroom is None:
            return done("WAIT", "engine_memory_headroom_unavailable_fail_closed")
        if available_headroom < minimum_headroom:
            return done("WAIT", f"engine_memory_headroom_low:{available_headroom}MB_below_{minimum_headroom}MB")

        client = ExnessReadOnlyClient.from_profile(mode)
        exercise = _exercise_mode_active(client, mode)
        _verify_daily_loss_when_due(client, mode)
        # Watch what is already open before looking for anything new. A failing pass is
        # reported and the cycle carries on: an exit failure raises inside the pass, and that
        # must be visible rather than swallowed, so it is logged at error level here.
        try:
            _position_supervisor_pass(client, mode, st.get("timeframe", ""))
        except Exception as exc:
            logging.error("Position supervisor pass failed: %s: %s", type(exc).__name__, str(exc)[:200])
        if st.get("scan_all", "0") == "1":
            # A closed market is left alone until it opens, and the sweep resumes where it
            # stopped instead of walking a hundred dead slots to arrive back here.
            try:
                import session_filter
                closed = session_filter.session_state(datetime.now(timezone.utc))
            except Exception as exc:
                logging.warning("Session filter unavailable: %s", type(exc).__name__)
                closed = {"open": True, "session": "unknown", "reason": ""}
            if not closed.get("open", True) and not exercise:
                # A closed market is idle time, not a dead cycle: replay history instead of
                # polling a shut session, bounded by idle_replay's clock and memory floors.
                try:
                    _idle_replay_pass(client, mode, timeframe, idle_reason="market_closed",
                                      instruments=_auto_scan_universe(client, mode))
                except Exception as exc:
                    logging.warning("Idle replay pass failed: %s", type(exc).__name__)
                return done("WAIT", "market_closed:" + str(closed.get("reason", ""))[:80])
            if not closed.get("open", True) and exercise:
                # The weekday calendar shuts every market at the weekend, including the
                # crypto pairs that keep trading. In exercise mode the broker's own
                # per-instrument calendar decides instead, at slot selection.
                logging.warning(
                    "EXERCISE MODE (demo only, no edge claim): %s would stop the sweep; "
                    "scanning the instruments the broker's own calendar has open instead",
                    closed.get("reason", "market_closed"))
            universe = _auto_scan_universe(client, mode)
            if not universe:
                # Everything the account offers was filtered out. That is a state to report
                # with its reasons, not an error, and the loop keeps polling for when it
                # changes.
                coverage = _scan_coverage_meta(mode)
                excluded = coverage.get("excluded_instruments") or {}
                reason = ("no_tradeable_instrument:" + ",".join(
                    f"{name}={count}" for name, count in sorted(excluded.items()))
                ) if excluded else "exness_instrument_universe_empty"
                auto_live.set_state(scan_total=0, scan_cursor=0)
                try:
                    _idle_replay_pass(client, mode, timeframe, idle_reason="no_tradeable_instrument",
                                      instruments=[])
                except Exception as exc:
                    logging.warning("Idle replay pass failed: %s", type(exc).__name__)
                return done("WAIT", reason[:200])
            scan_pairs = _auto_scan_pairs(universe)
            cursor = int(st.get("scan_cursor", "0"))
            if cursor >= len(scan_pairs):
                cursor = 0
            try:
                seen_cursors = json.loads(st.get("scan_candle_cursors", "{}"))
                if not isinstance(seen_cursors, dict):
                    seen_cursors = {}
            except (TypeError, ValueError):
                seen_cursors = {}
            try:
                looked_cursors = json.loads(st.get("scan_slot_looked_at", "{}"))
                if not isinstance(looked_cursors, dict):
                    looked_cursors = {}
            except (TypeError, ValueError):
                looked_cursors = {}
            # Round robin gives a 1m slot the same attention as a 1h slot, which is how a
            # 172-slot sweep ends up looking at a 1m pair once every eighty minutes. Spend
            # each cycle on the stalest due slot instead, and never on a shut instrument.
            import scan_scheduler
            try:
                choice = scan_scheduler.next_slot(
                    scan_pairs, seen_cursors, time.time(),
                    is_open=lambda name: _instrument_is_open(client, name),
                    order_start=cursor, last_looked=looked_cursors)
            except Exception as exc:
                logging.warning("Scan scheduler unavailable: %s", type(exc).__name__)
                choice = {"due": True, "instrument": scan_pairs[cursor][0],
                          "timeframe": scan_pairs[cursor][1], "cursor": cursor,
                          "closed_skipped": 0}
            if not choice.get("due"):
                # Nothing is due or nothing is open. The cycle is not dead: it says which.
                auto_live.set_state(scan_total=len(scan_pairs), scan_cursor=cursor,
                                    scan_closed_skipped=int(choice.get("closed_skipped") or 0))
                return done("WAIT", "no_due_slot_this_cycle")
            instrument, timeframe = choice["instrument"], choice["timeframe"]
            cursor = int(choice["cursor"])
            scan_context.update({"cursor": cursor, "total": len(scan_pairs),
                                 "staleness_ratio": choice.get("staleness_ratio"),
                                 "closed_skipped": choice.get("closed_skipped")})
            auto_live.set_state(scan_total=len(scan_pairs), scan_cursor=cursor,
                                scan_closed_skipped=int(choice.get("closed_skipped") or 0))
            last_evaluated = int(seen_cursors.get(f"{instrument}|{timeframe}", 0) or 0)
        try:
            # One fetch per series per interval, however many slots touch it. Most of a
            # slot's cost was re-fetching the same series, which is what the broker
            # answered with 429.
            import candle_cache
            candles = candle_cache.shared(TIMEFRAME_SECONDS).get(
                instrument, timeframe, 513,
                lambda: _auto_live_candles(client, instrument, timeframe, count=513))
        except ExnessAPIError as exc:
            message = str(exc)
            if "HTTP 429" in message or "cooldown active" in message.lower():
                import candle_cache
                candle_cache.shared().note_throttle()
                retry_seconds = candle_cache.retry_after_seconds(message)
                _note_rate_limit("scan_fetch", retry_seconds)
                auto_live.set_state(market_data_cooldown_until=str(int(time.time()) + retry_seconds))
                return done("WAIT", f"exness_market_data_rate_limited_retry_in_{retry_seconds}s")
            if any(code in message for code in ("HTTP 400", "HTTP 403", "HTTP 404", "HTTP 422")):
                status_match = re.search(r"HTTP (400|403|404|422)", message)
                status_code = status_match.group(1) if status_match else "unknown"
                reason = "market_data_unavailable_for_instrument_http_" + status_code
                if scan_context:
                    auto_live.set_state(scan_skipped=int(st.get("scan_skipped", "0")) + 1)
                    advance_scan()
                    return done("SKIPPED", reason)
                # A single selected instrument may be disabled, renamed, or unavailable
                # for this account. Report a safe WAIT state instead of surfacing EXEC error.
                return done("WAIT", reason)
            raise
        except (ValueError, KeyError, TypeError) as exc:
            if scan_context:
                auto_live.set_state(scan_skipped=int(st.get("scan_skipped", "0")) + 1)
                advance_scan()
                # Preserve the validator's bounded, non-secret reason so a
                # skipped symbol/timeframe can be diagnosed from the event log.
                reason_detail = re.sub(r"[^A-Za-z0-9_.:-]+", "_", str(exc))[:120]
                return done("SKIPPED", "invalid_market_candle_payload:"
                            + type(exc).__name__ + ":" + reason_detail)
            raise
        # What this slot costs, measured from the feed rather than from a candidate that may
        # never appear: a sample of ticks against the stop the strategy would actually place.
        # A failed probe is not a reason to skip the slot - it just leaves the slot unmeasured.
        if os.getenv("LIVE_AUTO_COST_PROBE_ENABLED", "true").strip().lower() == "true":
            try:
                import cost_probe
                cost_probe.measure_slot(client, instrument, timeframe, candles)
            except Exception as exc:
                logging.warning("Slot cost probe failed for %s %s: %s: %s",
                                instrument, timeframe, type(exc).__name__, str(exc)[:120])
        interval = auto_live.INTERVALS[timeframe]
        now_epoch = int(time.time())
        closed_candles = [
            candle for candle in candles
            if now_epoch - int(candle.timestamp) >= interval
        ]
        try:
            import candidate_shadow
            candidate_shadow.resolve(instrument=instrument, timeframe=timeframe,
                                     candles=closed_candles, now_epoch=now_epoch)
        except Exception as exc:
            logging.warning("Candidate shadow resolve failed: %s", type(exc).__name__)
        if len(closed_candles) < 512:
            return done("WAIT", "insufficient_closed_candles_for_eight_engine_pipeline",
                        advance=bool(scan_context))
        candles = closed_candles[-512:]
        latest = candles[-1]
        candle_ts = int(latest.timestamp)
        age = now_epoch - candle_ts
        if age > _auto_live_market_data_age_limit(timeframe):
            # The candle the feed actually gave us, even though it is too old to trade on:
            # freshness should be measured from the feed, not from pick order.
            return done("WAIT", "market_data_stale", candle_ts=candle_ts,
                        advance=bool(scan_context))
        if scan_context:
            try:
                seen = json.loads(st.get("scan_candle_cursors", "{}"))
                if not isinstance(seen, dict):
                    seen = {}
            except (TypeError, ValueError):
                seen = {}
            if candle_ts <= int(seen.get(f"{instrument}|{timeframe}", 0)):
                return done("WAIT", "no_new_closed_candle_for_scanned_market",
                            candle_ts, advance=True)
        elif candle_ts <= int(st.get("last_candle_ts", "0")):
            return done("WAIT", "no_new_closed_candle", candle_ts)

        from eight_engine_runtime import run_eight_engine_ensemble
        from strategy_engine import evaluate_strategies
        from decision_fusion import fuse_research_decisions, build_signal_candidate

        # Always execute the full eight-engine batch and all six strategies on the
        # same closed-candle window. A strategy WAIT is evidence for fusion, not
        # permission to skip the independent model ensemble.
        from exness_universe import infer_category
        category, _category_source = infer_category(instrument.upper().removesuffix("M").removesuffix("C"))
        strategy_market = {
            "forex_candidate": "forex", "commodities_candidate": "metals",
            "indices_candidate": "indices", "crypto_candidate": "crypto",
        }.get(category, "unknown")
        if strategy_market == "metals" and instrument.upper().startswith(("USOIL", "UKOIL", "XNG", "NGAS")):
            strategy_market = "energies"
        saved_strategy_config = strategy_config_store.get_config()
        strategy_report = evaluate_strategies(candles[-512:], timeframe,
            config={"global": saved_strategy_config["global"],
                    "strategies": saved_strategy_config["strategies"]},
            market=strategy_market)
        from strategy_forward_monitor import record_and_resolve as record_strategy_forward
        strategy_forward_journal = record_strategy_forward(
            account_mode=mode, symbol=instrument, timeframe=timeframe,
            candles=candles[-512:], strategy_report=strategy_report)
        strategy_report["forward_learning_journal"] = strategy_forward_journal
        strategy_report["strategy_config_revision"] = int(saved_strategy_config["revision"])
        # The ensemble confirms a signal; it does not invent one. Six strategy families cost
        # about four milliseconds here, the eight-engine batch about twenty seconds, so a
        # candle nothing voted on is recorded as evaluated with no signal instead of
        # spending the cycle. The count of those stays visible as scan_no_signal.
        try:
            import scan_scheduler
            prefilter = scan_scheduler.prefilter(strategy_report)
        except Exception as exc:
            logging.warning("Strategy pre-filter unavailable: %s", type(exc).__name__)
            prefilter = {"run_ensemble": True, "reason": "prefilter_unavailable", "votes": 0}
        # A fixed share of WAIT slots still gets an ensemble pass, recorded and never acted
        # on, so the calibration journal keeps filling at a twentieth of the cost and we can
        # still tell later whether the ensemble was ever right on those slots.
        record_only_forecast = False
        if not prefilter["run_ensemble"]:
            if scan_context:
                auto_live.set_state(scan_no_signal=int(st.get("scan_no_signal", "0")) + 1)
            try:
                sample = scan_scheduler.wait_sample_decision(instrument, timeframe, candle_ts)
            except Exception:
                sample = {"sample": False, "rate": 0.0}
            if not sample.get("sample"):
                return done("WAIT", "evaluated_no_strategy_signal:" + str(prefilter["reason"]),
                            candle_ts=candle_ts, advance=bool(scan_context))
            record_only_forecast = True
            auto_live.set_state(
                scan_wait_forecast_sampled=int(st.get("scan_wait_forecast_sampled", "0")) + 1)
        demo_engine_id = _demo_single_engine_allowed(mode)
        if demo_engine_id:
            # Demo-only path: one approved engine, no ensemble. Its forecast is journaled
            # for the calibration gate rather than for ensemble calibration: one engine is
            # not a comparable batch, and the row says so.
            engine_report = _run_demo_single_engine(
                demo_engine_id, candles[-512:], timeframe, instrument)
            if engine_report.get("complete") is not True:
                return done("WAIT", "demo_single_engine_incomplete:"
                            + str(engine_report.get("error", "failed"))[:120])
            try:
                from forecast_monitor import record_single_engine_forecasts
                record_single_engine_forecasts(
                    symbol=instrument, timeframe=timeframe, candles=candles[-512:],
                    engine=(engine_report.get("engines") or [{}])[0], account_mode=mode)
            except Exception as exc:  # noqa: BLE001 - a journal fault must not stop the run
                logging.warning("Single-engine forecast journal failed: %s", type(exc).__name__)
            consensus = _demo_single_engine_consensus(
                engine_report, strategy_report, demo_engine_id)
        else:
            engine_report = run_eight_engine_ensemble(
                candles[-512:], timeframe, prediction_length=3,
                engine_config=engine_config_store.get_config())
            if record_only_forecast:
                # Recorded for calibration, never fused and never made into a candidate.
                return done("WAIT", "wait_slot_forecast_recorded_for_calibration",
                            advance=bool(scan_context))
            from forecast_monitor import record_engine_ensemble_forecasts
            if (engine_report.get("complete") is not True
                    or int(engine_report.get("engines_succeeded", 0))
                    != len(engine_config_store.ENGINE_IDS)):
                # Do not advance the all-assets scanner or candle cursor on a resource
                # shortage/incomplete ensemble. Retry this exact market and timeframe
                # on the next bounded server cycle; partial models can never create orders.
                failure_ids = [
                    str(item.get("engine_id", "unknown")) + ":" + str(item.get("error", "failed"))[:100]
                    for item in engine_report.get("failures", []) if isinstance(item, dict)
                ]
                return done("WAIT", "eight_engine_ensemble_incomplete:" + ",".join(failure_ids), worked=True)
            # Only complete eight-engine batches enter calibration; partial forecasts
            # are not comparable to full ensembles and must never pollute the journal.
            calibration_journal = record_engine_ensemble_forecasts(
                symbol=instrument, timeframe=timeframe, candles=candles[-512:], ensemble=engine_report,
                account_mode=mode)
            consensus = fuse_research_decisions(engine_report, strategy_report)
        try:
            exit_result = _auto_live_close_opposite_position(
                client, mode, instrument, timeframe, candle_ts, consensus, research_only
            )
        except ValueError as exc:
            if str(exc) != "exit_refused_multiple_positions_for_instrument":
                raise
            # Refuse the ambiguous close, but do not let one instrument with
            # multiple positions pin the all-assets scanner forever.
            if scan_context:
                advance_scan(candle_ts)
            return done("WAIT", "opposite_signal_exit_refused_multiple_positions", candle_ts, worked=True)
        if exit_result is not None:
            if scan_context:
                advance_scan(candle_ts)
            else:
                auto_live.set_state(last_candle_ts=candle_ts)
            auto_live.set_state(
                last_decision="EXIT_REQUEST_ACCEPTED",
                last_reason="calibrated_opposite_signal_close:" + str(exit_result.get("position_id", "")),
                last_run_at=now,
            )
            return {**exit_result, "consensus": consensus,
                    "candidate_created": False, "orders_sent": False}
        # Per-market candle cursors prevent one symbol from suppressing another.
        if scan_context:
            advance_scan(candle_ts)
        else:
            auto_live.set_state(last_candle_ts=candle_ts)
        if consensus.get("direction") in {"BUY", "SELL"}:
            # The calibration gate sits in front of every demo entry: an engine that has
            # not cleared its own measured cost, by more than chance, does not trade. It
            # cannot create or size an entry, only refuse one, and the reason it gives is
            # the state that stopped it rather than a bare WAIT.
            gate_block = _calibration_gate_block(mode, instrument, timeframe, engine_report)
            if gate_block:
                auto_live.set_state(scan_skipped=int(st.get("scan_skipped", "0")) + 1)
                return done("WAIT", gate_block, candle_ts, advance=bool(scan_context))
            # A signal in a dead market is not an opportunity. Refuse it here, before it
            # becomes a candidate, and carry the reason so the skip is visible.
            try:
                import session_filter
                market_window = session_filter.allow(
                    datetime.now(timezone.utc), candles)
            except Exception as exc:
                logging.warning("Session filter unavailable: %s", type(exc).__name__)
                market_window = {"allowed": True, "session": "unknown", "reason": "",
                                 "liquidity_ratio": None}
            if not market_window.get("allowed", True):
                auto_live.set_state(scan_skipped=int(st.get("scan_skipped", "0")) + 1)
                return done("SKIPPED", "dead_market:" + str(market_window.get("reason", ""))[:80],
                            candle_ts, advance=bool(scan_context))
            candidate = build_signal_candidate(
                consensus,
                instrument=instrument,
                timeframe=timeframe,
                candle_timestamp=candle_ts,
                reference_price=float(latest.close),
                engine_median_return_pct=engine_report.get("median_return_pct"),
                strategy_atr=strategy_report.get("atr"),
                strategy_votes=strategy_report.get("votes"),
                strategy_signals=strategy_report.get("strategy_signals"),
            )
            from exness_universe import classify_instrument
            candidate["market_class"] = classify_instrument(instrument, {}).get("market_class", "unverified")
            # Preserve the exact saved account profile through approval and
            # execution; otherwise the approval endpoint cannot resolve the
            # real-only profile from the pending candidate.
            candidate["account_mode"] = mode
            if mode == "demo" and not research_only:
                strategy_signature = [
                    {"strategy": str(item.get("strategy", "")),
                     "direction": str(item.get("direction", "WAIT")),
                     "strength": int(item.get("strength", 0)),
                     "reason": str(item.get("reason", ""))[:180]}
                    for item in strategy_report.get("strategy_signals", [])
                    if isinstance(item, dict)
                ]
                strategy_signature.sort(key=lambda item: item["strategy"])
                strategy_digest = hashlib.sha256(json.dumps(
                    {"pipeline": "eight_engine_six_strategy_v1",
                     "timeframe": timeframe, "signals": strategy_signature},
                    sort_keys=True, separators=(",", ":")
                ).encode("utf-8")).hexdigest()[:16]
                strategy_key = f"ens8six-v1-{timeframe}-{strategy_digest}"
                candidate["strategy_key"] = strategy_key
                try:
                    ai_supervisor.record_candidate_attribution(
                        candidate_id=str(candidate["candidate_id"]),
                        client_request_id="tsl-" + str(candidate["candidate_id"]),
                        strategy_key=strategy_key, instrument=instrument,
                        timeframe=timeframe, direction=str(consensus["direction"]).lower(),
                        candle_timestamp=candle_ts,
                        strategy_signature={
                            "pipeline": "eight_engine_six_strategy_v1",
                            "timeframe": timeframe,
                            "market_regime": strategy_report.get("market_regime"),
                            "strategy_votes": strategy_report.get("votes"),
                            "agreement_ratio": strategy_report.get("agreement_ratio"),
                            "strategy_signals": strategy_signature,
                            "engine_count": int(engine_report.get("engines_succeeded", 0)),
                            "engine_consensus_direction": consensus.get("direction")
                        }
                    )
                except Exception as exc:
                    logging.warning("AI supervisor Demo attribution write failed: %s", type(exc).__name__)
            try:
                ai_supervisor.record_event(
                    event_id=f"signal-candidate:{candidate['candidate_id']}",
                    account_mode=mode, event_type="analysis",
                    payload={"instrument": instrument, "timeframe": timeframe,
                             "direction": consensus.get("direction", "WAIT"),
                             "decision": "SIGNAL_CANDIDATE",
                             "engine_count": int(engine_report.get("engines_succeeded", 0)),
                             "strategy_count": len(strategy_report.get("strategy_signals", [])),
                             "source": "eight_engine_strategy_consensus"}
                )
            except Exception as exc:
                logging.warning("AI supervisor candidate journal write failed: %s", type(exc).__name__)
            reason = "aligned_eight_engine_and_strategy_signal_candidate"
            if not research_only:
                try:
                    prepared = _auto_live_prepare_order(client, candidate, candles, st)
                except (ExnessConfigError, ExnessAPIError, ValueError, KeyError, TypeError) as exc:
                    if isinstance(exc, ExnessAPIError) and (
                        "HTTP 429" in str(exc) or "cooldown active" in str(exc).lower()
                    ):
                        retry_match = re.search(r"retry_after_seconds=(\d+)", str(exc))
                        retry_seconds = max(1, min(900, int(retry_match.group(1)))) if retry_match else 30
                        _note_rate_limit("auto_cycle", retry_seconds)
                        auto_live.set_state(market_data_cooldown_until=str(int(time.time()) + retry_seconds))
                        return done("WAIT", f"exness_rate_limited_retry_in_{retry_seconds}s",
                                    candle_ts, advance=False, worked=True)
                    return done("RISK_BLOCKED", "pretrade_gate:" + str(exc)[:160],
                                candle_ts, advance=bool(scan_context), worked=True)
                candidate.update({
                    "entry": prepared["entry"], "stop_loss": prepared["stop_loss"],
                    "take_profit": prepared["take_profit"], "volume": prepared["volume"],
                    "notional": prepared["notional"], "account_currency": prepared["account_currency"],
                    "requested_notional": prepared.get("requested_notional", ""),
                    "volume_clamped": prepared.get("volume_clamped", ""),
                    "volume_min": prepared.get("volume_min", ""), "volume_cap": prepared.get("volume_cap", ""),
                    "leverage": prepared.get("leverage", ""), "margin": prepared.get("margin", ""),
                    "risk_reward": prepared["risk_reward"],
                    "idempotency_key": "tsl-" + candidate["candidate_id"],
                    "risk_gate": prepared["status"],
                    "broker_execution": "awaiting_explicit_trade_approval",
                    "expires_at": int(time.time()) + interval * 2,
                })
                # What this trade costs, taken from the broker's own bid and ask at the
                # moment the candidate was built. A gross number can hide a spread that
                # eats the whole move, so the ledger records the cost with its basis and
                # leaves it unobserved rather than guessing when the quote is unavailable.
                # The spread at the moment the candidate is built, from the broker's own bid
                # and ask. The tick is the direct measurement; the candle form is a fallback.
                # An unobserved cost is logged at error level and counted, because a net
                # number computed from a missing cost is a gross number wearing a label.
                cost = {"spread_pct": None, "commission_pct": None,
                        "cost_pct": None, "basis": "unobserved"}
                try:
                    import trade_cost
                    spread_pct = None
                    try:
                        tick = client.read_tick(instrument)
                        bid, ask = float(tick["bid"]), float(tick["ask"])
                        if bid > 0 and ask >= bid:
                            spread_pct = (ask - bid) / bid * 100.0
                    except Exception:
                        spread_pct = None
                    if spread_pct is None:
                        quoted = client.read_candles(
                            instrument, EXNESS_CANDLE_TIMEFRAMES[timeframe],
                            (datetime.now(timezone.utc) - timedelta(seconds=interval * 3)).isoformat(),
                            1, "both")
                        spread_pct = trade_cost.spread_pct_from_candles(quoted, float(latest.close))
                    if spread_pct is not None:
                        cost = trade_cost.describe(spread_pct=spread_pct)
                except Exception as exc:
                    logging.error("Candidate cost observation failed for %s: %s: %s",
                                  instrument, type(exc).__name__, str(exc)[:160])
                if cost.get("spread_pct") is None:
                    auto_live.set_state(
                        candidates_without_cost=int(st.get("candidates_without_cost", "0")) + 1)
                    logging.error(
                        "Candidate written with an unobserved cost (%s %s): its net result is "
                        "unknown, not zero", instrument, timeframe)
                # Cost per R, from the row's own observed spread and its own stop distance:
                # the round-trip cost as a fraction of what the trade can lose. Above
                # MAX_COST_PER_R the candidate is not eligible to become a pending trade - a
                # fifth of the edge is gone before the market moves - but it is still
                # recorded, marked ineligible with its cost_per_r, so the flow this removes
                # stays visible instead of vanishing from the ledger.
                cost_per_r = trade_cost.cost_per_r(cost.get("spread_pct"), candidate.get("entry"),
                                                   candidate.get("stop_loss"))
                candidate["cost_per_r"] = cost_per_r
                # A spread that could not be observed is not a cheap one, it is an unmeasured
                # one, so it is left unknown rather than passed or failed: the counter above
                # and the error log already carry that state, and the ledger keeps eligible
                # NULL so it can never be mistaken for a candidate that cleared the rule.
                eligible = None if cost_per_r is None else cost_per_r <= trade_cost.MAX_COST_PER_R
                candidate["eligible"] = eligible
                candidate["exercise_mode"] = bool(exercise)
                candidate["ineligible_reason"] = (
                    "" if eligible in (None, True)
                    else "cost_per_r_%.2fR_above_%.2fR" % (cost_per_r, trade_cost.MAX_COST_PER_R))
                if eligible is False:
                    try:
                        import candidate_shadow
                        candidate_shadow.record(
                            candidate, created_at=int(time.time()),
                            market_regime=str(strategy_report.get("market_regime", "")),
                            cost=cost, conviction_score=None)
                    except Exception as exc:
                        logging.warning("Ineligible candidate record failed: %s", type(exc).__name__)
                    if not exercise:
                        return done("WAIT", "candidate_ineligible:" + candidate["ineligible_reason"],
                                    candle_ts, advance=bool(scan_context), worked=True)
                    logging.warning(
                        "EXERCISE MODE (demo only, no edge claim): cost gate bypassed for %s %s "
                        "(%s); the trade is not expected to be profitable",
                        instrument, timeframe, candidate["ineligible_reason"])
                if eligible is None and not exercise:
                    # An unobserved spread is not a cheap one. The screen refuses rather than
                    # passing an unknown cost down the path, and the submission stage asks the
                    # broker for a fresh quote before it sends anything, so a rate-limited read
                    # makes the trade wait instead of making the gate meaningless.
                    candidate["ineligible_reason"] = "cost_unavailable"
                    try:
                        import candidate_shadow
                        candidate_shadow.record(
                            candidate, created_at=int(time.time()),
                            market_regime=str(strategy_report.get("market_regime", "")),
                            cost=cost, conviction_score=None)
                    except Exception as exc:
                        logging.warning("Unmeasured candidate record failed: %s", type(exc).__name__)
                    auto_live.set_state(
                        candidates_without_cost_refused=int(st.get("candidates_without_cost_refused", "0")) + 1)
                    return done("WAIT", "candidate_ineligible:cost_unavailable",
                                candle_ts, advance=bool(scan_context), worked=True)
                # One provider opinion, and only as a veto: it can refuse this candidate
                # and cannot create one, redirect it or resize it. A provider that errors
                # or times out fails open with its state on the record.
                try:
                    import trade_veto
                    ai_veto = trade_veto.evaluate_candidate(candidate, engine_report, strategy_report)
                except Exception as exc:
                    # An unavailable veto abstains by default: see trade_veto.unavailable.
                    ai_veto = trade_veto.unavailable(error_type=type(exc).__name__)
                candidate["ai_veto"] = {
                    "verdict": str(ai_veto.get("verdict", "approve")),
                    "provider": str(ai_veto.get("provider", "")),
                    "reason": str(ai_veto.get("reason", ""))[:200],
                    "status": str(ai_veto.get("status", "")),
                    "local": dict(ai_veto.get("local") or {}),
                }
                import conviction
                # Net of what this instrument actually costs to trade: the spread observed
                # above, for this symbol, at this moment. Silver's observed spread runs about
                # four times a yen pair's on the same frame, so a shared constant would be
                # wrong for one of them.
                conviction_detail = conviction.describe(
                    forecast_pct=engine_report.get("median_return_pct"),
                    atr_pct=strategy_report.get("atr_pct"),
                    strategy_score=strategy_report.get("score"),
                    cost_pct=cost.get("cost_pct"))
                conviction_score = conviction_detail["score"]
                candidate["conviction_cost_pct"] = conviction_detail["cost_pct"]
                candidate["conviction_net_forecast_pct"] = conviction_detail["net_forecast_pct"]
                candidate["conviction_cost_applied"] = conviction_detail["cost_applied"]
                # The loss brakes, before anything is emitted: a run of stop-outs, a bad day
                # or a symbol that just closed blocks a new entry. Exits are never checked
                # here - the position supervisor owns those and cannot be blocked by this.
                try:
                    import account_closes
                    import loss_lockouts
                    _equity = {"day_open": None, "current": None}
                    try:
                        _acct = client.read_account()
                        _settings = _acct.get("settings") if isinstance(_acct.get("settings"), dict) else {}
                        _equity["current"] = _acct.get("equity", _settings.get("equity"))
                        _equity["day_open"] = (st.get("day_equity") or _settings.get("balance")
                                               or _acct.get("balance"))
                    except Exception:
                        pass
                    _account_book = account_closes.account_closes(mode, limit=50)
                    # The brake reads the account's own closed deals, never the paper ledger:
                    # a run of simulated stop-outs used to lock an account that had lost
                    # nothing, and a run of simulated wins would have unlocked one that had.
                    if _account_book.get("basis") == "no_account_closes":
                        auto_live.set_state(
                            loss_brake_basis="no_account_closes",
                            loss_brake_checked_at=datetime.now(timezone.utc).isoformat())
                    _lock = loss_lockouts.check(
                        symbol=instrument, timeframe=timeframe, now=time.time(),
                        closes=_account_book.get("closes") or [], equity=_equity,
                        interval_seconds=int(TIMEFRAME_SECONDS.get(timeframe, 300)))
                except Exception as exc:
                    # The brake fails open on a read error, which is invisible by design, so
                    # the failure is counted and surfaced: the morning report has to be able
                    # to say how often the brakes were not actually looking.
                    auto_live.set_state(
                        scan_lockout_check_failures=int(st.get("scan_lockout_check_failures", "0")) + 1)
                    logging.error("Loss lockout check unavailable (brake open): %s: %s",
                                  type(exc).__name__, str(exc)[:200])
                    _lock = {"allowed": True, "rule": "", "detail": ""}
                if not _lock.get("allowed"):
                    # Written to the ledger with the rule name: that record is how the
                    # thresholds get tuned later.
                    try:
                        import candidate_shadow as _shadow
                        _shadow.record(dict(candidate, candidate_id="blocked:" + str(candidate.get("candidate_id", ""))),
                                       created_at=int(time.time()),
                                       market_regime="blocked:" + str(_lock.get("rule", "")),
                                       veto={"verdict": "block", "provider": "loss_lockouts",
                                             "reason": str(_lock.get("detail", ""))[:200],
                                             "status": str(_lock.get("rule", ""))})
                        auto_live.set_state(scan_blocked_by_lockout=int(st.get("scan_blocked_by_lockout", "0")) + 1)
                    except Exception as exc:
                        logging.warning("Lockout block record failed: %s", type(exc).__name__)
                    if not exercise:
                        return done("WAIT", "entry_blocked_by_" + str(_lock.get("rule", "lockout")),
                                    advance=bool(scan_context))
                    logging.warning(
                        "EXERCISE MODE (demo only, no edge claim): loss brake bypassed (%s: %s); "
                        "it counts paper stop-outs, not the account's own losses",
                        _lock.get("rule", "lockout"), str(_lock.get("detail", ""))[:120])
                if not conviction.passes(conviction_score, float(st.get("conviction_threshold", "0") or 0)):
                    auto_live.set_state(
                        scan_below_conviction=int(st.get("scan_below_conviction", "0")) + 1)
                    return done("WAIT", "candidate_below_conviction_threshold", advance=bool(scan_context))
                try:
                    import candidate_shadow
                    # Which family actually fired: the strongest strategy voting the
                    # candidate's way. Recorded so the settled sample can be split by it.
                    dominant = ""
                    for signal in sorted(strategy_report.get("strategy_signals") or [],
                                         key=lambda row: int(row.get("strength") or 0), reverse=True):
                        if str(signal.get("direction", "")).upper() == str(candidate.get("direction", "")).upper():
                            dominant = str(signal.get("strategy", ""))
                            break
                    allowed, why = candidate_strategy_allowed(dominant)
                    if not allowed:
                        return done("WAIT", "candidate_ineligible:" + why,
                                    candle_ts, advance=bool(scan_context))
                    candidate_shadow.record(
                        candidate, created_at=int(time.time()),
                        market_regime=str(strategy_report.get("market_regime", "")),
                        veto=ai_veto, local_veto=ai_veto.get("local"),
                        cost=cost, dominant_strategy=dominant,
                        conviction_score=conviction_score,
                    )
                except Exception as exc:
                    logging.warning("Candidate shadow record failed: %s", type(exc).__name__)
                if candidate["ai_veto"]["verdict"] == "veto":
                    return done("VETOED",
                                "ai_veto:" + (candidate["ai_veto"]["reason"] or "provider veto")[:150],
                                candle_ts, advance=bool(scan_context))
                if pending_held:
                    # The queue already holds one candidate he has not answered. This one
                    # is recorded in the shadow ledger and the sweep moves on, rather than
                    # replacing what he is looking at or freezing the scan behind it.
                    return done("SIGNAL_CANDIDATE", "candidate_recorded_pending_one_exists",
                                candle_ts, advance=bool(scan_context))
                if not _may_execute_without_human(mode, st):
                    auto_live.set_state(
                        pending_candidate=json.dumps(candidate, separators=(",", ":"), ensure_ascii=False),
                        pending_expires_at=candidate["expires_at"],
                        pending_candidate_id=candidate["candidate_id"],
                    )
                else:
                    auto_live.set_state(
                        pending_candidate="", pending_expires_at="0", pending_candidate_id=""
                    )
            try:
                recent = json.loads(st.get("scan_recent_candidates", "[]"))
                if not isinstance(recent, list):
                    recent = []
            except (TypeError, ValueError):
                recent = []
            if not any(isinstance(row, dict) and row.get("candidate_id") == candidate["candidate_id"] for row in recent):
                recent.insert(0, candidate)
            auto_live.set_state(
                scan_recent_candidates=json.dumps(recent[:100], separators=(",", ":"), ensure_ascii=False),
                last_decision="SIGNAL_CANDIDATE", last_reason=reason, last_run_at=now,
            )
            try:
                import candidate_shadow
                candidate_shadow.record(
                    candidate, created_at=int(time.time()),
                    market_regime=str(strategy_report.get("market_regime", "")),
                )
            except Exception as exc:
                # A shadow record is evidence, never a gate: it can never stop a cycle.
                logging.warning("Candidate shadow record failed: %s", type(exc).__name__)
            if not research_only and _may_execute_without_human(mode, st):
                _execution_event("approved", mode, candidate,
                                 reason="all_gates_passed")
                try:
                    broker_result = _auto_live_execute_candidate(candidate)
                except Exception as exc:
                    _execution_event("rejected", mode, candidate, error=exc,
                                     reason="automatic_execution_failed")
                    auto_live.set_state(
                        last_decision="EXECUTION_BLOCKED",
                        last_reason=("automatic_execution:" + type(exc).__name__ + ":" + str(exc))[:200],
                        last_run_at=now,
                    )
                    return {
                        "decision": "EXECUTION_BLOCKED",
                        "reason": str(exc)[:200],
                        "candidate": candidate,
                        "consensus": consensus,
                        "execution": "automatic_submission_blocked_or_rejected",
                        "candidate_created": True,
                        "orders_sent": False,
                    }
                current = auto_live.get_state()
                _execution_event("accepted", mode, candidate,
                                 reason="broker_acknowledged_request",
                                 extra={"operation_id": str((broker_result or {}).get("operation_id", ""))})
                auto_live.set_state(
                    orders_sent=int(current.get("orders_sent", "0")) + 1,
                    failures=0, last_decision="ORDER_ACCEPTED",
                    last_reason="automatic_order_ack:" + candidate["candidate_id"],
                    last_run_at=now,
                )
                return {
                    "decision": "ORDER_ACCEPTED",
                    "reason": "automatic_candidate_passed_rechecks_and_exness_acknowledged_request",
                    "candidate": candidate,
                    "consensus": consensus,
                    "broker": broker_result,
                    "execution": "acknowledged_pending_final_transaction_reconciliation",
                    "candidate_created": True,
                    "orders_sent": True,
                }
            return {
                "decision": "AWAITING_APPROVAL" if not research_only else "SIGNAL_CANDIDATE",
                "reason": reason,
                "candidate": candidate,
                "consensus": consensus,
                "execution": "pretrade_checks_passed_waiting_for_explicit_approval" if not research_only else "research_only_no_order_submitted",
                "candidate_created": True,
                "orders_sent": False,
            }
        reason = "consensus_wait:" + ",".join(consensus.get("blockers", []))
        # The cycle took just as long to decide WAIT as it would to decide anything else, and
        # done() is the only other place that writes this. Without it here the sweep estimate
        # stays null forever on an account whose every cycle is a consensus wait.
        auto_live.set_state(last_decision="WAIT", last_reason=reason[:200], last_run_at=now,
                            **_cycle_seconds_field(cycle_started))
        return {"decision":"WAIT","reason":reason,"consensus":consensus,
                "execution":"no_order_submitted","candidate_created":False,
                "orders_sent":False}
    except ExnessAPIError as exc:
        message = str(exc)
        if "HTTP 429" in message or "cooldown active" in message.lower():
            match = re.search(r"retry_after_seconds=(\d+)", message)
            retry_seconds = int(match.group(1)) if match else 60
            retry_seconds = max(60, min(900, retry_seconds))
            auto_live.set_state(market_data_cooldown_until=str(int(time.time()) + retry_seconds))
            return done("WAIT", f"exness_market_data_rate_limited_retry_in_{retry_seconds}s")
        logging.warning("Exness read-only research request failed: %s", message[:160])
        return done("WAIT", "exness_read_only_request_failed:" + message[:140])
    except Exception as exc:
        logging.exception("Unified Exness research cycle failed closed")
        return done("WAIT", "research_pipeline_blocked:" + type(exc).__name__ + ":" + str(exc)[:140])

def _select_auto_live_account_for_start(mode: str) -> bool:
    """Select an account safely; a start request is the user's explicit re-arm."""
    if mode not in {"demo", "real"}:
        raise HTTPException(422, "Select Demo or Real")
    with auto_live.active_account_cycle() as previous_mode:
        switched = previous_mode != mode
        if switched:
            for account in (previous_mode, mode):
                with auto_live.account_scope(account):
                    auto_live.set_state(
                        armed="0", research_only="0",
                        halted_reason="account_switch_requires_manual_rearm",
                        pending_candidate="", pending_expires_at="0",
                        pending_candidate_id="",
                    )
            auto_live.select_account(mode)
    return switched


@app.post("/exness/live/auto/select")
def exness_live_auto_select(req: AutoLiveAccountSelectRequest):
    """Switch accounts only after disarming both profiles; never resume trading implicitly."""
    if req.account_mode not in {"demo", "real"}:
        raise HTTPException(422, "Select Demo or Real")
    if not exness_profile_status().get(req.account_mode, {}).get("configured"):
        raise HTTPException(422, f"{req.account_mode} Exness profile is not configured")

    # The phone process does not own the server scheduler. The shared helper
    # serializes against a broker cycle and disarms both sides before switching.
    switched = _select_auto_live_account_for_start(req.account_mode)

    result = exness_live_auto_status()
    result["account_switched"] = switched
    if switched:
        result["switch_notice"] = (
            "Account selected. Demo and Real auto sessions are disarmed; "
            "saved settings and learning data are preserved. Manually re-arm only after review. "
            "No order was sent and open broker positions were not closed."
        )
    else:
        result["switch_notice"] = (
            "This account was already selected. No switch was performed, so its current "
            "arming state is unchanged. No order was sent."
        )
    return result


def _scan_coverage_meta(account_mode: str) -> dict[str, Any]:
    """What the universe looked like the last time it was resolved for this account."""
    for key, meta in list(_AUTO_SCAN_UNIVERSE_META.items()):
        if key.startswith(f"{account_mode}:"):
            return dict(meta)
    return {}


def _scan_scope_payload(st: dict[str, Any]) -> dict[str, Any]:
    """What the scan walks, how many slots that is, and how long a sweep takes.

    The estimate uses the last measured cycle time and is None until one exists, so the
    number on screen is a reading rather than a guess.
    """
    from scan_universe import estimate_sweep_minutes, scan_mode
    import scan_scheduler
    slots = int(st.get("scan_total", "0") or 0)
    try:
        measured = float(st.get("scan_last_cycle_seconds", "") or 0)
    except (TypeError, ValueError):
        measured = 0.0
    # The loop spends one cycle on one slot, measured from the cursor it advances. The old
    # payload reported three slots per cycle and charged each of them the whole cycle time.
    per_cycle = 1
    poll_seconds = float(max(10, int(os.getenv("LIVE_AUTO_POLL_SECONDS", "30"))))
    coverage = _scan_coverage_meta(str(st.get("account_mode") or "demo"))
    sweep = estimate_sweep_minutes(slots, measured, per_cycle, poll_seconds)
    try:
        seen = json.loads(st.get("scan_candle_cursors", "{}"))
        if not isinstance(seen, dict):
            seen = {}
    except (TypeError, ValueError):
        seen = {}
    cached_universe: list[str] = []
    for key, (cached_at, symbols) in list(_AUTO_SCAN_UNIVERSE_CACHE.items()):
        if key.startswith(f"{st.get('account_mode') or 'demo'}:"):
            cached_universe = list(symbols or [])
            break
    pairs = _auto_scan_pairs(cached_universe)
    staleness = scan_scheduler.staleness_report(pairs, seen, time.time()) if pairs else {}
    return {
        "scan_universe_mode": scan_mode(),
        "scan_slots": slots,
        "scan_slots_per_cycle": per_cycle,
        "last_cycle_seconds": measured or None,
        "estimated_sweep_minutes": sweep,
        # The number that decides whether a 1m slot is worth having: how stale the oldest
        # look is in each frame, in seconds and in units of that frame's own interval.
        "staleness": staleness,
        "scan_no_signal": int(st.get("scan_no_signal", "0") or 0),
        "scan_lockout_check_failures": int(st.get("scan_lockout_check_failures", "0") or 0),
        "scan_blocked_by_lockout": int(st.get("scan_blocked_by_lockout", "0") or 0),
        "scan_closed_skipped": int(st.get("scan_closed_skipped", "0") or 0),
        # What is being scanned, what is out and why, and how stale a market gets. A
        # bigger universe is only honest if the refresh interval is visible with it.
        "account_instruments": coverage.get("account_instruments"),
        "scanned_instruments": coverage.get("scanned_instruments"),
        "excluded_instruments": coverage.get("excluded_instruments", {}),
        "excluded_sample": coverage.get("excluded_sample", {}),
        # How many bars the sweep asked the broker for, split by path: the number that
        # decides whether the 429s stop.
        "candle_fetch_stats": candle_fetch_stats(),
        # Slots the measured cost profile has cut, with the median that cut them.
        "cost_profile_pruned_slots": dict(_SCAN_SLOT_PRUNE_META),
        # How often the broker throttled us, per hour and by where it happened.
        "rate_limit_stats": rate_limit_stats(),
        "refresh_interval_minutes": (round(sweep / len(scan_timeframes()), 1)
                                     if sweep and len(scan_timeframes()) else None),
        "coverage_note": ("Every instrument the account offers that can be sized is in the "
                          "scan; the rest are listed with the reason they are out."),
    }


def _shadow_summary_payload() -> dict[str, Any]:
    """The ledger's tally, or an explicit empty block rather than a missing key."""
    try:
        import candidate_shadow
        return candidate_shadow.summary()
    except Exception as exc:
        logging.warning("Shadow summary unavailable: %s", type(exc).__name__)
        return {"candidates": 0, "settled": 0, "unavailable": True}


@app.get("/exness/live/auto/cost-profile")
def exness_live_auto_cost_profile():
    """The measured reason an instrument is in or out of the sweep, with its numbers."""
    import instrument_cost_profile
    import trade_cost
    return {"ceiling": trade_cost.MAX_COST_PER_R,
            "thresholds": {"feed_session_hours": instrument_cost_profile.MIN_SESSION_HOURS,
                           "ledger_scored_rows": instrument_cost_profile.MIN_SCORED_ROWS},
            "instruments": instrument_cost_profile.feed_and_ledger()}


# Research artifacts this deployment is allowed to hand out, by name. The allowlist is the point:
# the route exists so a specific set of files can go to the research agent, not so the container's
# filesystem can be browsed. Everything behind this route already sits behind the platform edge's
# authentication, so no second auth scheme is invented here.
_BENCH_SERVED = {
    "panel.csv": "/app/data/bench/deep/table/panel.csv",
    "panel_manifest.json": "/app/data/bench/deep/table/panel_manifest.json",
    "vix.csv": "/app/data/bench/deep/external/vix.csv",
    "us2y.csv": "/app/data/bench/deep/external/us2y.csv",
    "ea2y.csv": "/app/data/bench/deep/external/ea2y.csv",
    "events.csv": "/app/data/bench/deep/external/events.csv",
}


@app.get("/bench/files/{name}")
def bench_file(name: str):
    """One named research artifact, or 404. Never a path join from the request."""
    path = _BENCH_SERVED.get(str(name))
    if path is None:
        raise HTTPException(404, "unknown bench file")
    if not os.path.exists(path):
        raise HTTPException(404, "bench file not present")
    media = "text/csv" if path.endswith(".csv") else "application/json"
    return FileResponse(path, media_type=media, filename=name)


@app.get("/exness/live/auto/status")
def exness_live_auto_status(account_mode: str | None = None):
    if account_mode is not None and account_mode not in {"demo", "real"}:
        raise HTTPException(422, "account_mode must be demo or real")
    st = auto_live.get_state(account_mode) if account_mode is not None else auto_live.get_state()
    return {"armed": st["armed"] == "1", "research_only": st.get("research_only", "0") == "1",
            # Demo places its own candidates; the real book never does, whatever is set.
            "demo_auto_approval": _demo_auto_approval(st.get("account_mode", "")),
            "account_mode": st["account_mode"], "instrument": st["instrument"],
            "timeframe": st["timeframe"], "scan_all_assets": st.get("scan_all", "0") == "1",
            "scan_cursor": int(st.get("scan_cursor", "0")), "scan_total": int(st.get("scan_total", "0")),
            "scan_progress": {"processed": int(st.get("scan_processed", "0")),
                              "skipped": int(st.get("scan_skipped", "0")),
                              "last_instrument": st.get("scan_last_instrument", ""),
                              "last_timeframe": st.get("scan_last_timeframe", ""),
                              "recent_candidates": json.loads(st.get("scan_recent_candidates", "[]"))},
            "scan_scope": _scan_scope_payload(st),
            "min_score": int(st["min_score"]), "position_value": st.get("position_value", "100.00"),
            "ai_provider": st["ai_provider"], "require_trade_approval": st.get("require_trade_approval", "1") == "1",
            "last_decision": st["last_decision"], "last_reason": st["last_reason"], "last_run_at": st["last_run_at"],
            "orders_sent": int(st["orders_sent"]), "consecutive_failures": int(st["failures"]),
            "halted_reason": st["halted_reason"],
            "lifecycle": {"status": st.get("lifecycle_status", "not_checked"),
                          "last_check_at": st.get("lifecycle_last_check_at", ""),
                          "open_positions_observed": int(st.get("lifecycle_positions_count", "0")),
                          "last_error": st.get("lifecycle_last_error", ""),
                          "by_account": {
                              mode: {"status": auto_live.get_state(mode).get("lifecycle_status", "not_checked"),
                                     "last_check_at": auto_live.get_state(mode).get("lifecycle_last_check_at", ""),
                                     "open_positions_observed": int(auto_live.get_state(mode).get("lifecycle_positions_count", "0")),
                                     "last_error": auto_live.get_state(mode).get("lifecycle_last_error", "")}
                              for mode in ("demo", "real")},
                          "monitoring": "continuous_read_only_reconciliation_and_broker_sl_tp_verification"},
            "automatic_opposite_signal_exit_enabled": os.getenv("LIVE_AUTO_EXIT_ON_OPPOSITE_SIGNAL", "false").strip().lower() == "true",
            "pending_candidate": (json.loads(st["pending_candidate"]) if st.get("pending_candidate") else None),
            "limits": {"max_volume": str(_configured_live_volume_cap(st.get("account_mode") or "real")),
                       "max_volume_by_account": {mode: str(_configured_live_volume_cap(mode)) for mode in DEFAULT_VOLUME_CAP},
                       # The ceilings the execution path actually applies for this account, so the
                       # status cannot report the strict default while an exercise run uses more.
                       "max_open_positions": _open_position_ceiling(st.get("account_mode")),
                       "max_daily_orders": None,
                       "app_daily_analysis_request_cap": None,
                       "app_daily_order_request_cap": (_live_daily_open_limit(st.get("account_mode")) or None),
                       "max_daily_loss_pct": _live_daily_loss_limit(),
                       "max_net_usd_exposure_pct": __import__("dollar_exposure").cap_pct()},
            # The shadow ledger is the evidence behind the system's own claims, and the
            # sample block is what stops a six-trade tally from reading like a result.
            "shadow": _shadow_summary_payload(),
            "demo_auto_allowed": _auto_live_flags("demo") is None,
            "real_auto_allowed": _auto_live_flags("real") is None,
            # Exercise mode is visible in the status the app and the reports read, so an
            # exercise run can never be mistaken for the normal behaviour of the book.
            "exercise_mode": (st.get("account_mode") == "demo" and _exercise_env_requested()),
            "exercise_trades": _exercise_trade_summary(),
            "note": "Positions are protected by exchange-side SL/TP. Stopping auto-trading does not close open positions."}


def _auto_live_resume_fields(account_mode: str, instrument: str, timeframe: str,
                             scan_all_assets: bool, scan_total: int | None = None) -> dict[str, Any]:
    """Preserve account progress when re-arming; reset cursors only when scope changes."""
    previous = auto_live.get_state(account_mode)
    same_market = (previous.get("instrument") == instrument.upper()
                   and previous.get("timeframe") == timeframe)
    same_scan = previous.get("scan_all") == ("1" if scan_all_assets else "0")
    preserve_scan = same_scan and scan_all_assets and same_market
    return {
        "last_candle_ts": previous.get("last_candle_ts", "0") if same_market else "0",
        "day": previous.get("day", ""),
        "day_equity": previous.get("day_equity", ""),
        "orders_sent": previous.get("orders_sent", "0"),
        "market_data_cooldown_until": previous.get("market_data_cooldown_until", "0"),
        "scan_cursor": previous.get("scan_cursor", "0") if preserve_scan else "0",
        "scan_total": scan_total if scan_total is not None else (previous.get("scan_total", "0") if preserve_scan else "0"),
        "last_scan_key": previous.get("last_scan_key", "") if preserve_scan else "",
        "scan_processed": previous.get("scan_processed", "0") if preserve_scan else "0",
        "scan_skipped": previous.get("scan_skipped", "0") if preserve_scan else "0",
        "scan_last_instrument": previous.get("scan_last_instrument", "") if preserve_scan else "",
        "scan_last_timeframe": previous.get("scan_last_timeframe", "") if preserve_scan else "",
        "scan_candle_cursors": previous.get("scan_candle_cursors", "{}") if preserve_scan else "{}",
        "scan_recent_candidates": previous.get("scan_recent_candidates", "[]") if preserve_scan else "[]",
        # A new start/re-arm is a new execution session. Never carry an old
        # candidate across a changed instrument, timeframe or research mode.
        "pending_candidate": "",
        "pending_expires_at": "0",
        "pending_candidate_id": "",
        "last_decision": previous.get("last_decision", ""),
        "last_reason": previous.get("last_reason", ""),
    }


@app.post("/exness/live/auto/start")
def exness_live_auto_start(req: AutoLiveStartRequest,
                           x_live_trade_confirm: str = Header(default="", alias="X-Live-Trade-Confirm")):
    if req.account_mode not in {"demo", "real"}:
        raise HTTPException(422, "Select the saved Exness Demo or Real account profile")
    if req.timeframe not in auto_live.INTERVALS: raise HTTPException(422, f"Supported timeframes: {', '.join(TIMEFRAMES)}")
    if not _live_arming_authorized(
        req.account_mode, x_live_trade_confirm, req.confirm,
        explicit_mode="account_mode" in req.model_fields_set,
    ):
        raise HTTPException(403, f"Explicit live-trade confirmation is required for {req.account_mode}")
    if not exness_profile_status().get(req.account_mode, {}).get("configured"):
        raise HTTPException(422, f"{req.account_mode} Exness profile is not configured")
    blocked = _auto_live_flags(req.account_mode)
    if blocked:
        if req.account_mode == "demo":
            # Preserve the external start contract while safely degrading to read-only research.
            resume = _auto_live_resume_fields("demo", req.instrument, req.timeframe, req.scan_all_assets)
            resume["last_reason"] = "read_only_research_fallback:" + blocked[:160]
            with auto_live.active_account_cycle():
                _select_auto_live_account_for_start("demo")
                auto_live.set_state(
                    armed="1", research_only="1", account_mode="demo",
                    instrument=req.instrument.upper(), timeframe=req.timeframe,
                    failures=0, halted_reason="",
                    scan_all="1" if req.scan_all_assets else "0",
                    require_trade_approval="1", **resume,
                )
            status = exness_live_auto_status()
            status["start_notice"] = "Demo execution gates are not ready; started read-only research instead. No orders were sent."
            status["execution_blocker"] = blocked
            return status
        raise HTTPException(423, f"Auto-trading refused: {blocked}. Nothing was started.")
    try:
        from decimal import Decimal, InvalidOperation
        try:
            requested_value = Decimal(req.position_value)
        except InvalidOperation:
            raise HTTPException(422, "position_value must be a positive account-currency amount") from None
        if not requested_value.is_finite() or requested_value <= 0:
            raise HTTPException(422, "position_value must be a positive account-currency amount")
        profile_client = ExnessReadOnlyClient.from_profile(req.account_mode)
        try:
            account = profile_client.read_account()
            account_settings = account.get("settings", {}) if isinstance(account.get("settings"), dict) else {}
            if account_settings.get("trade_mode") != "enabled" or account_settings.get("account_status") != "active":
                raise HTTPException(423, "Selected Exness account is not enabled for opening positions; auto-trading was not armed.")
            snapshot = profile_client.read_snapshot()
            account_state = snapshot.get("account_state") if isinstance(snapshot, dict) else None
            currency = str(account_settings.get("currency", "")).upper()
            if not isinstance(account_state, dict) or not currency:
                raise ValueError("account_snapshot_or_currency_unavailable")
            from daily_loss_guard import verify as verify_daily_loss
            daily_risk = verify_daily_loss(
                profile_client,
                max_loss_pct=_live_daily_loss_limit(),
                balance=account_state.get("balance"),
                equity=account_state.get("equity"),
                account_currency=currency,
                account_mode=req.account_mode,
                ttl_seconds=0,
            )
            if daily_risk["breached"]:
                raise HTTPException(423, "Daily realized-loss limit is already reached; auto-trading was not armed.")
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(423, "Daily Exness PnL could not be verified; auto-trading was not armed.") from None
        scan_total = 0
        if req.scan_all_assets:
            universe = _auto_scan_universe(profile_client, req.account_mode)
            # The scan walks one slot per instrument per frame, so the slot count is the
            # pair count. Storing the instrument count here made the status report 11
            # slots and a five-minute sweep for a list that is really 44 slots.
            scan_total = len(_auto_scan_pairs(universe))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except (ExnessConfigError, ExnessAPIError) as exc:
        _raise_exness_api_http_error(exc)
    if req.ai_provider:
        from ai_advisors import PROVIDERS as _AI_PROVIDERS
        if req.ai_provider not in _AI_PROVIDERS:
            raise HTTPException(422, "Unsupported ai_provider")
        provider_configuration = ai_provider_status().get(req.ai_provider, {})
        if not provider_configuration.get("configured", False):
            raise HTTPException(422, f"{req.ai_provider} credentials or required account settings are not configured on the backend; AI review not started")
    resume = _auto_live_resume_fields(req.account_mode, req.instrument, req.timeframe,
                                       req.scan_all_assets, scan_total=scan_total)
    with auto_live.active_account_cycle():
        _select_auto_live_account_for_start(req.account_mode)
        _clear_user_stopped(req.account_mode)
        auto_live.set_state(armed="1", research_only="0", account_mode=req.account_mode,
                            instrument=req.instrument.upper(), timeframe=req.timeframe,
                            min_score=req.min_score, position_value=req.position_value,
                            ai_provider=req.ai_provider, failures=0, halted_reason="",
                            scan_all="1" if req.scan_all_assets else "0",
                            require_trade_approval="1" if req.require_trade_approval else "0",
                            **resume)
    status = exness_live_auto_status()
    status["daily_pnl_check"] = {"available": True, "result": daily_risk}
    return status


@app.post("/exness/live/auto/research/start")
def exness_live_auto_research_start(
    req: AutoLiveStartRequest,
    x_admin_token: str = Header(default="", alias="X-Admin-Token"),
):
    """Arm a read-only research cycle; this mode can never create or approve orders."""
    if not _admin_authorized(x_admin_token):
        raise HTTPException(403, "Valid X-Admin-Token is required")
    if req.account_mode not in {"demo", "real"}:
        raise HTTPException(422, "Select the saved Exness Demo or Real profile")
    if req.timeframe not in auto_live.INTERVALS:
        raise HTTPException(422, f"Supported timeframes: {', '.join(TIMEFRAMES)}")
    if not exness_profile_status().get(req.account_mode, {}).get("configured"):
        raise HTTPException(422, f"{req.account_mode} Exness profile is not configured")
    resume = _auto_live_resume_fields(req.account_mode, req.instrument, req.timeframe,
                                       req.scan_all_assets)
    resume["last_reason"] = "read_only_research_cycle_armed"
    with auto_live.active_account_cycle():
        _select_auto_live_account_for_start(req.account_mode)
        auto_live.set_state(
            armed="1", research_only="1", account_mode=req.account_mode,
            instrument=req.instrument.upper(), timeframe=req.timeframe,
            failures=0, halted_reason="", scan_all="1" if req.scan_all_assets else "0",
            **resume,
        )
    return exness_live_auto_status()


class AutoLiveCandidateDecision(BaseModel):
    candidate_id: str = Field(min_length=8, max_length=160)
    account_mode: str = Field(min_length=4, max_length=4)
    # Required, with no default: deciding a candidate never happens by omission. A demo
    # candidate may be approved with the app key alone when this is true; real still
    # needs the live-confirmation token.
    confirm: bool


class AutoLiveApprovalModeRequest(BaseModel):
    require_trade_approval: bool
    # Defaulted for the existing contract; the demo exemption needs it sent explicitly.
    account_mode: str = "demo"
    # Required with no default: the policy never changes by omission.
    confirm: bool


@app.post("/exness/live/auto/approval-mode")
def exness_live_auto_approval_mode(req: AutoLiveApprovalModeRequest,
                                  x_live_trade_confirm: str = Header(default="", alias="X-Live-Trade-Confirm")):
    """Change the selected account's approval policy without racing an account switch."""
    with auto_live.active_account_cycle():
        return _exness_live_auto_approval_mode_locked(req, x_live_trade_confirm)


def _exness_live_auto_approval_mode_locked(req: AutoLiveApprovalModeRequest,
                                           x_live_trade_confirm: str) -> dict[str, Any]:
    """Change per-trade confirmation policy without starting or placing an order."""
    if not _live_arming_authorized(
        req.account_mode, x_live_trade_confirm, req.confirm,
        explicit_mode="account_mode" in req.model_fields_set,
    ):
        raise HTTPException(403, "Explicit settings confirmation is required")
    st = auto_live.get_state()
    if st.get("armed") != "1":
        raise HTTPException(423, "Start the selected account auto-trading engine before changing its trade confirmation policy")
    if not req.require_trade_approval:
        mode = st.get("account_mode")
        if mode not in {"demo", "real"}:
            raise HTTPException(423, "Select a saved Exness Demo or Real profile before enabling automatic execution")
        blocked = _auto_live_flags(mode)
        if blocked:
            raise HTTPException(423, f"Automatic execution is not ready for {mode}: {blocked}")
        if st.get("lifecycle_status") != "healthy" or not st.get("lifecycle_last_check_at"):
            raise HTTPException(423, "Automatic execution requires a healthy account lifecycle reconciliation first")
        try:
            checked_at = datetime.fromisoformat(st["lifecycle_last_check_at"].replace("Z", "+00:00"))
            if checked_at.tzinfo is None:
                checked_at = checked_at.replace(tzinfo=timezone.utc)
            max_age = max(120, int(os.getenv("LIVE_AUTO_POLL_SECONDS", "30")) * 3)
            if (datetime.now(timezone.utc) - checked_at).total_seconds() > max_age:
                raise ValueError("stale")
        except (TypeError, ValueError):
            raise HTTPException(423, "Automatic execution requires a fresh lifecycle reconciliation") from None
        if os.getenv("LIVE_AUTO_UNATTENDED_ORDERS_ENABLED", "false").strip().lower() != "true":
            raise HTTPException(423, "Unattended automatic orders are disabled by the backend; explicit per-trade approval remains required")
    auto_live.set_state(
        require_trade_approval="1" if req.require_trade_approval else "0",
        pending_candidate="", pending_expires_at="", pending_candidate_id=""
    )
    return {"updated": True, "require_trade_approval": req.require_trade_approval,
            "next_opportunity_policy": "approval_required" if req.require_trade_approval else "automatic_execution",
            "pending_candidate_cleared": True}


@app.get("/exness/live/auto/pending")
def exness_live_auto_pending():
    """Return the current unexpired trade candidate, if any; never sends an order."""
    st = auto_live.get_state()
    if st.get("research_only", "0") == "1":
        return {"pending": False, "research_only": True, "orders_sent": False}
    if not st.get("pending_candidate"):
        return {"pending": False}
    try:
        candidate = json.loads(st["pending_candidate"])
    except (TypeError, ValueError):
        auto_live.set_state(pending_candidate="", pending_expires_at="0", pending_candidate_id="")
        return {"pending": False}
    if int(time.time()) > int(candidate.get("expires_at", 0)):
        auto_live.set_state(pending_candidate="", pending_expires_at="0", pending_candidate_id="")
        return {"pending": False, "expired": True}
    return {"pending": True, "candidate": candidate}


@app.post("/exness/live/auto/approve")
def exness_live_auto_approve(req: AutoLiveCandidateDecision,
                             x_live_trade_confirm: str = Header(default="", alias="X-Live-Trade-Confirm")):
    """Execute the selected account's candidate without racing an account switch."""
    with auto_live.active_account_cycle():
        return _exness_live_auto_approve_locked(req, x_live_trade_confirm)


def _exness_live_auto_approve_locked(req: AutoLiveCandidateDecision,
                                     x_live_trade_confirm: str) -> dict[str, Any]:
    """Execute only the exact, unexpired candidate explicitly approved by the user."""
    st = auto_live.get_state()
    if st.get("armed") != "1":
        raise HTTPException(423, "Auto-trading is stopped; no order was sent")
    if st.get("research_only", "0") == "1":
        raise HTTPException(423, "Research-only Demo session: candidate approval is disabled and no order was sent")
    try:
        candidate = json.loads(st.get("pending_candidate", ""))
    except (TypeError, ValueError):
        raise HTTPException(404, "No pending candidate") from None
    if candidate.get("candidate_id") != req.candidate_id:
        raise HTTPException(409, "Candidate changed; refresh the opportunity")
    if int(time.time()) > int(candidate.get("expires_at", 0)):
        auto_live.set_state(pending_candidate="", pending_expires_at="0", pending_candidate_id="")
        raise HTTPException(410, "Opportunity expired; no order was sent")
    mode = candidate.get("account_mode")
    if req.account_mode not in {"demo", "real"} or req.account_mode != mode:
        raise HTTPException(409, "Requested account does not match the candidate account; no order was sent")
    if not _live_arming_authorized(mode, x_live_trade_confirm, req.confirm):
        raise HTTPException(403, "Explicit trade approval is required")
    # A demo approval authorized by the explicit confirm is executed with the server's own
    # confirmation token, so the order route stays unchanged and real is untouched.
    effective_confirm = x_live_trade_confirm if _live_confirmation_matches(x_live_trade_confirm) else _live_confirmation_value()
    if mode not in {"demo", "real"} or mode != st.get("account_mode") or mode != auto_live.active_account():
        raise HTTPException(
            409,
            "Candidate account does not match the selected account; no order was sent",
        )
    blocked = _auto_live_flags(mode)
    if blocked:
        raise HTTPException(423, f"Trading blocked: {blocked}")
    # Confirm that the candle is still the latest closed candle before executing.
    try:
        client = ExnessReadOnlyClient.from_profile(mode)
        candles = _auto_live_candles(client, candidate["instrument"], candidate["timeframe"])
        latest = candles[-1]
        age = int(time.time()) - int(latest.timestamp)
        if age < auto_live.INTERVALS[candidate["timeframe"]] or age > auto_live.INTERVALS[candidate["timeframe"]] * 2:
            raise HTTPException(409, "Market data is no longer fresh; no order was sent")
        if int(latest.timestamp) != int(candidate["candle_timestamp"]):
            raise HTTPException(409, "The signal candle is no longer the latest closed candle; no order was sent")
        prepared = _auto_live_prepare_order(client, candidate, candles, auto_live.get_state())
    except HTTPException:
        raise
    except (ExnessConfigError, ExnessAPIError, ValueError, KeyError, TypeError) as exc:
        _raise_exness_api_http_error(exc, "Pre-trade recheck failed; no order was sent: ")
    order = ExnessLiveOrderRequest(
        instrument=candidate["instrument"], side=str(candidate["direction"]).lower(),
        volume=prepared["volume"], stop_loss_price=prepared["stop_loss"],
        take_profit_price=prepared["take_profit"],
        idempotency_key=candidate["idempotency_key"])
    try:
        result = exness_live_open_position(order, mode, effective_confirm)
    except HTTPException:
        raise
    auto_live.set_state(pending_candidate="", pending_expires_at="0", pending_candidate_id="",
                        orders_sent=int(st["orders_sent"]) + 1, failures=0,
                        last_decision="ORDER_SENT", last_reason=f"user_approved:{candidate['candidate_id']}")
    return {"decision": "ORDER_SENT", "candidate_id": req.candidate_id, "broker": result}


@app.post("/exness/live/auto/reject")
def exness_live_auto_reject(req: AutoLiveCandidateDecision):
    with auto_live.active_account_cycle():
        return _exness_live_auto_reject_locked(req)


def _exness_live_auto_reject_locked(req: AutoLiveCandidateDecision):
    st = auto_live.get_state()
    try:
        candidate = json.loads(st.get("pending_candidate", ""))
    except (TypeError, ValueError):
        return {"decision": "NO_PENDING_CANDIDATE"}
    if candidate.get("candidate_id") != req.candidate_id:
        raise HTTPException(409, "Candidate changed")
    mode = candidate.get("account_mode")
    if req.account_mode not in {"demo", "real"} or req.account_mode != mode or mode != auto_live.active_account() or mode != st.get("account_mode"):
        raise HTTPException(409, "Requested account does not match the selected candidate account")
    auto_live.set_state(pending_candidate="", pending_expires_at="0", pending_candidate_id="",
                        last_decision="USER_REJECTED", last_reason="user_rejected_candidate")
    return {"decision": "REJECTED", "candidate_id": req.candidate_id}


@app.post("/exness/live/auto/stop")
def exness_live_auto_stop():
    """Kill switch for the selected account; serialized against account switching."""
    with auto_live.active_account_cycle() as mode:
        auto_live.halt("stopped_by_user")
        _mark_user_stopped(mode)
    return exness_live_auto_status()


@app.post("/exness/live/auto/step")
def exness_live_auto_step():
    """Manual single cycle (the background loop calls the same function)."""
    return _auto_live_cycle()



def _reconcile_live_lifecycle(account_mode: Optional[str] = None, force: bool = False,
                              count_failure: bool = True) -> dict:
    selected = account_mode or auto_live.active_account()
    if selected not in {"demo", "real"}:
        return {"status": "idle", "unresolved": 0, "positions": None}
    with auto_live.account_scope(selected):
        return _reconcile_live_lifecycle_for_account(selected, force, count_failure)


def _reconcile_live_lifecycle_for_account(account_mode: str, force: bool = False,
                                          count_failure: bool = True) -> dict:
    """Recover unresolved Exness operations and verify protected positions after restarts.

    This routine is read-only. A separate, opt-in close-only policy may request
    an opposite-signal exit after this reconciliation reports a healthy lifecycle.
    Exchange-side SL/TP remains responsible for protective exits in all cases.
    """
    st = auto_live.get_state()
    if account_mode is None:
        account_mode = st.get("account_mode") if st.get("account_mode") in {"demo", "real"} else None
    if account_mode not in {"demo", "real"}:
        return {"status": "idle", "unresolved": 0, "positions": None}
    rows = unresolved_requests(200)
    account_rows = [row for row in rows if str(row.get("idempotency_key", "")).startswith(account_mode + ":")]
    account_armed = st.get("armed") == "1" and st.get("account_mode") == account_mode
    if not force and not account_rows and not account_armed and not (st.get("account_mode") == account_mode and int(st.get("lifecycle_positions_count", "0")) > 0):
        return {"status": "idle", "unresolved": 0, "positions": None, "account_mode": account_mode}

    profile_state = exness_profile_status().get(account_mode, {})
    if not profile_state.get("configured", False):
        if account_armed:
            auto_live.halt(account_mode + "_profile_not_configured")
        checked_at = datetime.now(timezone.utc).isoformat()
        auto_live.set_state(
            lifecycle_last_check_at=checked_at, lifecycle_status="not_configured",
            lifecycle_positions_count="0", lifecycle_last_error="")
        return {"status": "not_configured", "unresolved": len(account_rows),
                "positions": None, "account_mode": account_mode,
                "execution": "no_orders_sent"}

    try:
        client = ExnessReadOnlyClient.from_profile(account_mode)
        reconciled = 0
        pending_operations = 0
        for row in account_rows:
            operation_id = str(row.get("operation_id") or "")
            if not re.fullmatch(r"[0-9]{1,20}", operation_id):
                update_request(row["idempotency_key"], "unknown", detail="restart_recovery_missing_operation_id_manual_reconciliation_required")
                if account_armed:
                    auto_live.halt("unresolved_live_request_missing_operation_id")
                raise ValueError("unresolved_live_request_missing_operation_id")
            result = client.read_operation_status(operation_id)
            if str(result.get("operation_id", "")) != operation_id:
                update_request(row["idempotency_key"], "unknown", operation_id,
                               "broker_operation_id_correlation_mismatch")
                if account_armed:
                    auto_live.halt("broker_operation_id_correlation_mismatch")
                raise ValueError("broker_operation_id_correlation_mismatch")
            # The journal key is namespaced locally as real:<client key>;
            # Exness receives and echoes only the original client key.
            expected_request_id = str(row["idempotency_key"]).removeprefix(account_mode + ":")
            returned_request_id = result.get("client_request_id")
            if not expected_request_id or returned_request_id != expected_request_id:
                update_request(row["idempotency_key"], "unknown", operation_id,
                               "broker_client_request_id_correlation_mismatch")
                if account_armed:
                    auto_live.halt("broker_client_request_id_correlation_mismatch")
                raise ValueError("broker_client_request_id_correlation_mismatch")
            status = str(result.get("status", "")).strip().lower()
            if status in {"confirmed", "rejected", "failed", "pending"}:
                update_request(row["idempotency_key"], status, operation_id,
                               str(result.get("error_message", "")))
                if status == "pending":
                    pending_operations += 1
                else:
                    reconciled += 1
            else:
                update_request(row["idempotency_key"], "unknown", operation_id,
                               "broker_returned_unrecognized_operation_status")
                if account_armed:
                    auto_live.halt("broker_operation_status_unrecognized")
                raise ValueError("broker_operation_status_unrecognized")

        snapshot = client.read_snapshot()
        positions = snapshot.get("positions")
        orders = snapshot.get("orders")
        if not isinstance(positions, list):
            raise ValueError("exness_position_snapshot_unavailable")
        if not isinstance(orders, list):
            raise ValueError("exness_order_snapshot_unavailable")
        # Exness exposes position SL/TP through linked active SLTP orders in the
        # trading snapshot; they are not guaranteed to be fields on Position.
        protection_orders: dict[str, dict[str, list[Any]]] = {}
        for order in orders:
            if not isinstance(order, dict) or str(order.get("order_type", "")).lower() != "sltp":
                continue
            if str(order.get("state", "")).lower() != "placed":
                continue
            position_id = str(order.get("position_id", "")).strip()
            if not position_id:
                continue
            levels = protection_orders.setdefault(position_id, {"sl": [], "tp": []})
            if order.get("stop_loss_price") not in (None, ""):
                levels["sl"].append(order.get("stop_loss_price"))
            if order.get("take_profit_price") not in (None, ""):
                levels["tp"].append(order.get("take_profit_price"))
        unprotected = []
        for position in positions:
            if not isinstance(position, dict):
                unprotected.append("invalid_position_record")
                continue
            position_id = str(position.get("position_id", "unknown"))
            levels = protection_orders.get(position_id, {"sl": [], "tp": []})
            # Direct fields are accepted only as a compatibility fallback; the
            # documented snapshot normally carries protection in linked SLTP orders.
            sl_raw = levels["sl"] or [position.get("stop_loss_price", position.get("stop_loss"))]
            tp_raw = levels["tp"] or [position.get("take_profit_price", position.get("take_profit"))]
            try:
                sl_values = {float(value) for value in sl_raw if value not in (None, "")}
                tp_values = {float(value) for value in tp_raw if value not in (None, "")}
                entry = float(position.get("open_price"))
                if (len(sl_values) != 1 or len(tp_values) != 1
                        or not all(math.isfinite(value) and value > 0 for value in sl_values | tp_values)
                        or not math.isfinite(entry) or entry <= 0):
                    unprotected.append(position_id)
                    continue
                sl_value = next(iter(sl_values))
                tp_value = next(iter(tp_values))
                direction = str(position.get("direction", position.get("side", ""))).lower()
                correctly_placed = (
                    direction == "buy" and sl_value < entry < tp_value
                ) or (
                    direction == "sell" and tp_value < entry < sl_value
                )
                if not correctly_placed:
                    unprotected.append(position_id)
            except (TypeError, ValueError, OverflowError):
                unprotected.append(position_id)
        if unprotected:
            if account_armed:
                auto_live.halt("open_position_missing_broker_side_sl_tp")
            raise ValueError("open_position_missing_broker_side_sl_tp:" + ",".join(unprotected[:5]))
        lifecycle_status = "pending" if pending_operations else "healthy"
        _LIFECYCLE_FAILURES[account_mode] = 0
        checked_at = datetime.now(timezone.utc).isoformat()
        auto_live.set_state(
            lifecycle_last_check_at=checked_at, lifecycle_status=lifecycle_status,
            lifecycle_positions_count=len(positions), lifecycle_last_error="")
        return {"status": lifecycle_status, "unresolved": len(account_rows),
                "account_mode": account_mode,
                "operations_reconciled": reconciled,
                "pending_operations": pending_operations,
                "positions": len(positions),
                "execution": "read_only_reconciliation_no_orders_sent"}
    except Exception as exc:
        checked_at = datetime.now(timezone.utc).isoformat()
        error_text = type(exc).__name__ + ":" + str(exc)[:180]
        auto_live.set_state(
            lifecycle_last_check_at=checked_at, lifecycle_status="degraded",
            lifecycle_last_error=error_text)
        # Counted once per poll, not once per attempt inside the poll: three attempts in
        # one tick are one failed check, so a short retry cannot reach the halt by itself.
        if count_failure:
            _LIFECYCLE_FAILURES[account_mode] = _LIFECYCLE_FAILURES.get(account_mode, 0) + 1
        failures = _LIFECYCLE_FAILURES.get(account_mode, 0)
        if account_armed and failures >= LIFECYCLE_HALT_AFTER:
            logging.warning("%s lifecycle reconciliation failed %s checks in a row; halting the book",
                            account_mode, failures)
            auto_live.halt(account_mode + "_lifecycle_reconciliation_failed")
        raise


_auto_live_task = None

# The lifecycle reconciliation is a live broker read every poll, and the broker blinks:
# 503 SYSTEM_TEMPORARY_UNAVAILABLE, 429, ReadTimeout. One failed read used to halt an armed
# book permanently, which turned a broker blink into a human. The entry gate already refuses
# every order while the lifecycle is unhealthy, so the halt protects nothing that the gate
# does not; it is kept for a run of failures, which is what a real outage looks like.
_LIFECYCLE_FAILURES: dict[str, int] = {}
LIFECYCLE_HALT_AFTER = 3
_last_lifecycle_heal_attempt = 0.0


def _fail_closed_after_backend_restart() -> None:
    """Require a fresh manual arm for each account after every backend restart."""
    for mode in ("demo", "real"):
        with auto_live.account_scope(mode):
            auto_live.halt("backend_restart_requires_manual_rearm")
            auto_live.set_state(pending_candidate="", pending_expires_at="0", pending_candidate_id="")


def _user_stop_marker_path(mode: str) -> str:
    """Where a deliberate stop is remembered across restarts.

    The restart handler rewrites halted_reason for every account, so the reason alone
    cannot tell "the host slept and restarted" from "he pressed stop and then it
    restarted". This file is the difference, and only an explicit start clears it.
    """
    data_dir = os.getenv("TSL_DATA_DIR", "/app/data").strip() or "/app/data"
    safe = "demo" if mode == "demo" else "real"
    return os.path.join(data_dir, f"auto_live_{safe}_stopped_by_user")


def _mark_user_stopped(mode: str) -> None:
    if mode not in {"demo", "real"}:
        return
    try:
        path = _user_stop_marker_path(mode)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(datetime.now(timezone.utc).isoformat())
    except OSError:
        logging.warning("Could not record the user stop marker for %s", mode)


def _clear_user_stopped(mode: str) -> None:
    if mode not in {"demo", "real"}:
        return
    try:
        os.remove(_user_stop_marker_path(mode))
    except FileNotFoundError:
        pass
    except OSError:
        logging.warning("Could not clear the user stop marker for %s", mode)


def _user_stopped(mode: str) -> bool:
    return os.path.exists(_user_stop_marker_path(mode))


def _demo_autoresume_after_restart() -> dict:
    """Re-arm the demo book after a restart, and only ever the demo book.

    There is no account parameter here on purpose: this function cannot be asked to
    arm real, because it never reads a mode from a request, a setting or a caller.
    It re-arms the demo namespace or it returns without doing anything.

    Four independent conditions must hold, and the last two are facts rather than
    configuration:
      1. the stored state says the last session was the demo book;
      2. the restart handler is the reason it is disarmed, and he did not stop it;
      3. every demo execution gate is open (the same gates the start route checks);
      4. the broker itself says the demo profile is a trial account (is_demo true).

    Condition 4 is what makes a real account unreachable from here: a real profile
    returns is_demo false, so the only way this could arm a real account is if the
    broker called a funded account a demo one.
    """
    outcome = {"resumed": False, "reason": ""}
    if os.getenv("LIVE_AUTO_DEMO_AUTORESUME", "true").strip().lower() != "true":
        outcome["reason"] = "autoresume_disabled"
        return outcome
    if auto_live.active_account() != "demo":
        outcome["reason"] = "active_account_not_demo"
        return outcome
    state = auto_live.get_state("demo")
    if state.get("account_mode") != "demo":
        outcome["reason"] = "stored_mode_not_demo"
        return outcome
    if state.get("armed") == "1":
        outcome["reason"] = "already_armed"
        return outcome
    halt_reason = str(state.get("halted_reason", ""))
    # Two halts are ours to clear, and only these two: the restart that always disarms, and
    # a run of failed lifecycle reads. A stop he asked for, or any other halt, is not.
    if halt_reason not in {"backend_restart_requires_manual_rearm",
                           "demo_lifecycle_reconciliation_failed"}:
        outcome["reason"] = "halted_by_something_else:" + halt_reason[:80]
        return outcome
    if _user_stopped("demo"):
        outcome["reason"] = "stopped_by_user"
        return outcome
    if not exness_profile_status().get("demo", {}).get("configured", False):
        outcome["reason"] = "demo_profile_not_configured"
        return outcome
    blocked = _auto_live_flags("demo")
    if blocked:
        outcome["reason"] = "demo_gates_closed:" + str(blocked)[:120]
        return outcome
    if halt_reason == "demo_lifecycle_reconciliation_failed":
        # Clearing a lifecycle halt needs the lifecycle itself to come back healthy, read
        # fresh right now; a reachable account alone is not enough.
        try:
            check = _reconcile_live_lifecycle("demo", True, False)
        except Exception as exc:
            outcome["reason"] = "lifecycle_check_failed:" + type(exc).__name__
            return outcome
        if check.get("status") != "healthy":
            outcome["reason"] = "lifecycle_not_healthy:" + str(check.get("status"))
            return outcome
    try:
        client = ExnessReadOnlyClient.from_profile("demo")
        account = client.read_account()
    except Exception as exc:
        outcome["reason"] = "broker_read_failed:" + type(exc).__name__
        return outcome
    if not isinstance(account, dict) or account.get("is_demo") is not True:
        outcome["reason"] = "broker_says_not_demo"
        return outcome
    instrument = str(state.get("instrument", "EURUSD") or "EURUSD").upper()
    timeframe = str(state.get("timeframe", "5m") or "5m")
    scan_all = state.get("scan_all", "0") == "1"
    try:
        scan_total = int(state.get("scan_total", "0") or 0)
    except (TypeError, ValueError):
        scan_total = 0
    resume = _auto_live_resume_fields("demo", instrument, timeframe, scan_all,
                                      scan_total=scan_total or None)
    with auto_live.active_account_cycle():
        _select_auto_live_account_for_start("demo")
        auto_live.set_state(armed="1", research_only="0", account_mode="demo",
                            instrument=instrument, timeframe=timeframe,
                            min_score=int(state.get("min_score", "90") or 90),
                            position_value=str(state.get("position_value", "5000.00")),
                            ai_provider=str(state.get("ai_provider", "")),
                            failures=0, halted_reason="",
                            scan_all="1" if scan_all else "0",
                            require_trade_approval=state.get("require_trade_approval", "1"),
                            **resume)
    outcome["resumed"] = True
    outcome["reason"] = "armed_demo_after_restart"
    logging.warning("Demo auto-resume armed the demo book after a restart (broker is_demo verified)")
    return outcome


_demo_autoresume_task: "asyncio.Task | None" = None


async def _demo_autoresume_with_retry(attempts: int = 15, delay: float = 60.0) -> None:
    """Keep trying to re-arm the demo for a while after a restart.

    The broker check inside the resume is a live read, and the broker throttles this
    account: one HTTP 429 at boot used to leave the demo disarmed until a person
    noticed. Retrying delays the arming instead of cancelling it. Retries stop the
    moment the answer cannot change - armed, a user stop, closed gates, or a mode that
    is not the demo book - and they never widen what the resume is allowed to arm.
    """
    terminal = {"already_armed", "stopped_by_user", "autoresume_disabled",
                "active_account_not_demo", "stored_mode_not_demo",
                "demo_profile_not_configured"}
    for attempt in range(max(1, attempts)):
        try:
            outcome = await asyncio.to_thread(_demo_autoresume_after_restart)
        except Exception:
            logging.exception("Demo auto-resume attempt failed; will retry")
            outcome = {"resumed": False, "reason": "exception"}
        reason = str(outcome.get("reason", ""))
        if outcome.get("resumed"):
            logging.warning("Demo auto-resume armed on attempt %s of %s", attempt + 1, attempts)
            return
        if reason.split(":", 1)[0] in terminal or reason in terminal:
            logging.warning("Demo auto-resume stopped on attempt %s: %s", attempt + 1, reason)
            return
        # Every failed attempt is logged with its number, so a restart that needed nine
        # tries reads differently from one that armed immediately.
        logging.warning("Demo auto-resume attempt %s of %s not armed: %s",
                        attempt + 1, attempts, reason)
        if attempt + 1 < attempts:
            await asyncio.sleep(delay)
    logging.warning("Demo auto-resume gave up after %s attempts", attempts)



# How old a lifecycle check may be before the book counts as unknown rather than flat. A
# snapshot that failed leaves the last good count in place, so age is what tells a confirmed
# empty book apart from a stale zero.
LIFECYCLE_FRESH_SECONDS = 900


def _profile_configured(mode: str, state: dict) -> bool:
    """Whether this book exists at all - the profile is the source of truth for that.

    `lifecycle_status` cannot answer it. A profile that was never configured has no
    reconciliation to write `not_configured`, so its state sits at the default `not_checked`;
    read as unknown that keeps the review running on a book that provably does not exist.
    The profile's own configuration is the only thing that says whether there is an account
    behind the name.

    The state is accepted for signature symmetry and to keep the caller's intent obvious.
    """
    del state
    try:
        return bool(exness_profile_status().get(mode, {}).get("configured", False))
    except Exception:
        # If the profile status cannot be read, assume the book exists. Guessing "absent"
        # would turn a broken status call into a permanently skipped review.
        return True


def _book_state() -> tuple[str, str]:
    """open, flat or unknown across the books that exist - never a bare boolean.

    Per book: not_configured is absent and contributes nothing; a configured book with a
    fresh check contributes its count; anything else is unknown. Overall: any open book is
    open, any unknown book is unknown, and flat means every existing book was confirmed
    empty. Unknown is supervised, because "we could not look" is not "there is nothing
    there" - and an absent book is not unknown, because there is nothing there to look at.
    """
    try:
        import position_manager
        if position_manager.open_positions():
            return "open", "position_manager"
    except Exception:
        return "unknown", "position_manager_unavailable"
    now = int(time.time())
    unknown_reason = ""
    configured_books = 0
    for mode in ("demo", "real"):
        try:
            state = auto_live.get_state(mode)
        except Exception:
            return "unknown", f"{mode}_state_unavailable"
        if not _profile_configured(mode, state):
            continue
        configured_books += 1
        try:
            count = int(state.get("lifecycle_positions_count", "0") or 0)
        except (TypeError, ValueError):
            unknown_reason = unknown_reason or f"{mode}_count_unreadable"
            continue
        if count > 0:
            return "open", f"{mode}_lifecycle_count"
        status = str(state.get("lifecycle_status", "") or "")
        if status not in {"healthy", "pending"}:
            unknown_reason = unknown_reason or f"{mode}_lifecycle_{status or 'not_checked'}"
            continue
        checked = str(state.get("lifecycle_last_check_at", "") or "")
        try:
            age = now - int(datetime.fromisoformat(checked).timestamp())
        except (TypeError, ValueError):
            unknown_reason = unknown_reason or f"{mode}_lifecycle_check_time_unreadable"
            continue
        if age > LIFECYCLE_FRESH_SECONDS:
            unknown_reason = unknown_reason or f"{mode}_lifecycle_check_stale_{age}s"
    if unknown_reason:
        return "unknown", unknown_reason
    if not configured_books:
        return "flat", "no_configured_book"
    return "flat", "snapshot_confirmed_empty"


def _book_has_open_position() -> bool:
    return _book_state()[0] == "open"


def _supervisor_review_allowed(provider_names: list[str]) -> tuple[bool, str]:
    """Whether this tick should spend provider quota on a supervision review.

    Flat is the only state that skips: an empty book has nothing to supervise, and the quota
    is better spent on the veto. An unknown book is supervised, because "we could not look"
    is not "there is nothing there".
    """
    if not provider_names:
        return False, "no_provider_configured"
    state, why = _book_state()
    if state == "flat":
        return False, "flat_book_nothing_to_supervise"
    return True, f"{state}_book:{why}"

@app.on_event("startup")


async def _ai_supervisor_start_loop():
    """Run periodic read-only operations reviews through the quota-aware provider router."""
    global _ai_supervisor_task
    if _ai_supervisor_task is not None and not _ai_supervisor_task.done():
        return
    interval = _ai_supervisor_interval_seconds()

    async def loop():
        await asyncio.sleep(60)
        while True:
            try:
                sync_result = await asyncio.to_thread(_sync_demo_learning_history)
                ai_supervisor.record_event(
                    event_id=f"demo-history-sync:{time.time_ns()}",
                    account_mode="demo", event_type="execution_status",
                    payload={"component": "demo_history_sync",
                             "status": sync_result.get("status", "unknown"),
                             "reason": "broker_read_only_history_poll",
                             "details": {"pages_read": int(sync_result.get("pages_read", 0)),
                                         "items_scanned": int(sync_result.get("items_scanned", 0)),
                                         "outcomes_imported": int(sync_result.get("outcomes_imported", 0)),
                                         "outcomes_skipped": int(sync_result.get("outcomes_skipped", 0))}}
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logging.warning("AI supervisor Demo history sync failed: %s", type(exc).__name__)
                try:
                    ai_supervisor.record_event(
                        event_id=f"demo-history-sync-error:{time.time_ns()}",
                        account_mode="demo", event_type="exception",
                        payload={"component": "demo_history_sync",
                                 "error_type": type(exc).__name__, "status": "sync_failed"}
                    )
                except Exception:
                    pass

            try:
                real_sync_result = await asyncio.to_thread(_sync_real_learning_history)
                _record_real_history_poll_event(real_sync_result)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logging.warning("AI supervisor Real history sync failed: %s", type(exc).__name__)
                try:
                    ai_supervisor.record_event(
                        event_id=f"real-history-sync-error:{time.time_ns()}",
                        account_mode="real", event_type="exception",
                        payload={"component": "real_history_sync",
                                 "error_type": type(exc).__name__, "status": "sync_failed"}
                    )
                except Exception:
                    pass

            configured_providers = ai_provider_status()
            provider_names = ai_provider_router.available_providers(configured_providers)
            allowed, why = _supervisor_review_allowed(provider_names)
            if not allowed:
                # Recorded so a quiet provider stays visible rather than looking broken:
                # a flat book skips the review on purpose and keeps the quota for the veto.
                try:
                    ai_supervisor.record_event(
                        event_id=f"ai-supervisor-skip:{time.time_ns()}",
                        account_mode="system", event_type="ai_review",
                        payload={"status": "skipped", "component": "ai_supervisor_review",
                                 "reason": why,
                                 "details": {"providers_available": list(provider_names)}})
                except Exception:
                    pass
            if allowed:
                try:
                    snapshot = {
                        "journal": ai_supervisor.status(),
                        "strategies": ai_supervisor.list_strategies(),
                        "recent_system_events": ai_supervisor.recent_events("system", 12),
                        "recent_demo_events": ai_supervisor.recent_events("demo", 12),
                        # Real-account event details are intentionally excluded from
                        # third-party AI review; Real monitoring remains isolated.
                        "real_account_event_details_shared": False,
                        "providers": configured_providers,
                        "readiness_policy": {
                            "active_account_mode": "demo",
                            "real_profile_optional_for_demo_readiness": True,
                            "missing_real_profile_is_informational": True,
                            "strategy_definitions_are_distinct_from_closed_trade_evidence": True,
                            "broker_http_5xx_is_an_upstream_request_failure_not_proof_of_global_outage": True,
                        }
                    }
                    routed = await _run_routed_ai_review(snapshot, operational=True, preferred_provider="zai")
                    for provider, result in routed["attempts"].items():
                        review = result.get("review", {}) if isinstance(result, dict) else {}
                        review_severity = str(review.get("severity", review.get("risk_level", ""))).lower()
                        provider_status = str(result.get("status", "unknown"))
                        review_event_status = (
                            "alert" if review_severity in {"high", "critical"}
                            else "ok" if provider_status == "ok"
                            else provider_status
                        )
                        ai_supervisor.record_event(
                            event_id=f"ai-supervisor-auto:{provider}:{time.time_ns()}",
                            account_mode="system", event_type="ai_review",
                            payload={
                                "status": review_event_status,
                                "provider_status": provider_status,
                                "component": f"{provider}_supervisor",
                                "reason": review_severity or provider_status,
                                "details": {
                                    "summary": str(review.get("summary", result.get("message", "")))[:240],
                                    "findings": " | ".join(review.get("findings", review.get("red_flags", []))[:5])[:220],
                                    "recommended_checks": " | ".join(review.get("recommended_checks", review.get("missing_data", []))[:5])[:220],
                                    "error_type": str(result.get("error_type", ""))[:80],
                                    "stack_signature": str(result.get("stack_signature", ""))[:500],
                                    "http_status": result.get("http_status"),
                                    "retry_after_seconds": result.get("retry_after_seconds")
                                }
                            }
                        )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logging.warning("AI supervisor scheduled provider review failed: %s", type(exc).__name__)
                    try:
                        ai_supervisor.record_event(
                            event_id=f"ai-supervisor-error:{time.time_ns()}",
                            account_mode="system", event_type="exception",
                            payload={"component": "quota_aware_ai_supervisor",
                                     "error_type": type(exc).__name__,
                                     "stack_signature": _exception_stack_signature(exc),
                                     "status": "review_failed"}
                        )
                    except Exception:
                        pass
            # The server-local model is the primary continuous operations analyst.
            # It can inspect only the explicit read-only tools exposed by local_ai_runtime.
            try:
                local_state = await local_ai_runtime.readiness()
                if local_state.get("ready"):
                    local_result = await local_ai_runtime.chat(
                        [{"role": "user", "content": (
                            "نفّذ مراجعة تشغيلية مختصرة للنظام الآن باستخدام أدوات القراءة المتاحة. "
                            "راجع صحة المحركات الثمانية، بيانات التوقعات المستقبلية، نتائج Demo المغلقة "
                            "والتكاليف، صحة مزودي الذكاء الاصطناعي، وأحداث النظام الحديثة. "
                            "استخدم get_recent_errors وget_system_overview وget_ai_provider_health لجمع الأدلة الفعلية. استخدم search_web فقط إذا أظهرت حالة الإنترنت أنه متاح؛ إذا كان البحث غير متاح أو فشل، اذكر ذلك صراحة ولا تدّع أنك بحثت. لا تقل إن أداة غير موجودة إذا كانت متاحة في قائمة الأدوات، ولا تخمّن طريقة استخدامها. ابحث بنوع الخطأ واسم المكوّن فقط دون بيانات حساب أو أسرار. "
                            "ميّز بوضوح بين السبب المؤكد والفرضية، ولا تقل إن الخطأ أُصلح إلا إذا وُجد اختبار يثبت ذلك. إذا لم توجد أخطاء حديثة، اذكر ذلك. "
                            "لا تستخدم نشاط Real للتعلم. اذكر فقط مشكلة مثبتة أو نقص دليل واضح، "
                            "وحدد شدتها وما يحتاج انتباه المستخدم. لا تقترح تنفيذ صفقة أو تغيير إعدادات. "
                            "إذا لم توجد مشكلة مهمة، قل: لا توجد مشكلة حرجة مرصودة. "
                            "أعد النتيجة بالعربية في نقاط قصيرة."
                        )}],
                        max_tokens=220
                    )
                    local_reply = str(local_result.get("reply", "")).strip()[:900]
                    if local_reply:
                        ai_supervisor.record_event(
                            event_id=f"local-ai-supervisor:{time.time_ns()}",
                            account_mode="system", event_type="ai_review",
                            payload={
                                "status": "reviewed",
                                "component": "local_ai_primary_supervisor",
                                "reason": "scheduled_local_review",
                                "details": {"summary": local_reply}
                            }
                        )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # The type alone is not a reason: RuntimeError covers a disabled runtime, a
                # missing model file, a memory-guard refusal and a busy engine batch. Log the
                # message the runtime raised and the numbers the guard compared.
                detail = local_ai_runtime.failure_detail(exc)
                # A guard refusal repeats every cycle by design, so it is reported on a slow
                # beat with its numbers instead of once per cycle as if it were a fault.
                if local_ai_runtime.refusal_log_due("supervisor_review"):
                    logging.warning(
                        "Local AI supervisor review skipped (%s): %s | guard_passed=%s "
                        "reason=%s available=%sMB required=%sMB footprint=%sMB ceiling=%sMB busy=%s",
                        "expected" if detail.get("expected") else "fault",
                        detail.get("error_message"), detail.get("memory_guard_passed"),
                        detail.get("guard_reason"),
                        detail.get("available_mb"), detail.get("minimum_headroom_mb"),
                        detail.get("footprint_mb"), detail.get("ceiling_mb"), detail.get("busy"),
                    )
                    try:
                        ai_supervisor.record_event(
                            event_id=f"local-ai-supervisor-error:{time.time_ns()}",
                            account_mode="system", event_type="ai_review",
                            payload={
                                "status": "unavailable",
                                "component": "local_ai_primary_supervisor",
                                "reason": "local_review_failed",
                                "details": {
                                    **detail,
                                    "summary": ("المراجعة التشغيلية للعقل المحلي متوقفة مؤقتًا بسبب حد الذاكرة؛ "
                                                "هذا سلوك متوقع وليس عطلًا."
                                                if detail.get("expected") else
                                                "تعذرت المراجعة التشغيلية للعقل المحلي؛ راجع جاهزية llama.cpp وسجل الأخطاء المرتبط.")
                                }
                            }
                        )
                    except Exception as event_exc:
                        logging.warning("Local AI supervisor failure event write failed: %s", type(event_exc).__name__)
                else:
                    logging.debug("Local AI supervisor review skipped: %s", detail.get("error_message"))

            # Autonomous Demo-only strategy learning cycle: analyze closed Demo evidence
            # and publish a review event. It never writes strategy/engine/risk settings.
            try:
                local_state = await local_ai_runtime.readiness()
                demo_evidence = ai_supervisor.strategy_family_metrics()
                demo_rows = demo_evidence.get("results", [])
                demo_trade_count = sum(
                    int(row.get("closed_demo_trades", 0) or 0)
                    for row in demo_rows if isinstance(row, dict)
                )
                import forecast_monitor
                try:
                    forward_report = forecast_monitor.performance_report(
                        limit=5000, minimum_samples=30, account_mode="demo")
                    forward_forecast_samples = int(
                        (forward_report.get("metrics") or {}).get("samples", 0) or 0)
                except Exception as forecast_exc:
                    forward_report = {"metrics": {"samples": 0}, "records": []}
                    forward_forecast_samples = 0
                    logging.warning("Demo forward-forecast evidence unavailable: %s",
                                    type(forecast_exc).__name__)
                research_optimizer_packet = _research_optimizer_review_packet()
                research_candidates = int(research_optimizer_packet.get("holdout_passed_research_candidates", 0) or 0)
                if local_state.get("ready") and (
                    demo_trade_count > 0 or forward_forecast_samples > 0 or research_candidates > 0
                ):
                    strategy_cfg = strategy_config_store.get_config()
                    engine_cfg = engine_config_store.get_config()
                    compact_rows = [{
                        "strategy_key": row.get("strategy_key"),
                        "closed_demo_trades": row.get("closed_demo_trades", 0),
                        "observed_days": row.get("observed_days", 0),
                        "expectancy_per_trade": row.get("expectancy_per_trade"),
                        "profit_factor": row.get("profit_factor"),
                        "win_rate": row.get("win_rate"),
                        "eligible_for_adjustment": row.get("eligible_for_adjustment", False),
                        "by_instrument_timeframe": [
                            {
                                "instrument_timeframe": segment.get("instrument_timeframe"),
                                "closed_demo_trades": segment.get("closed_demo_trades", 0),
                                "observed_days": segment.get("observed_days", 0),
                                "expectancy_per_trade": segment.get("expectancy_per_trade"),
                                "profit_factor": segment.get("profit_factor"),
                                "win_rate": segment.get("win_rate"),
                                "eligible_for_adjustment": segment.get("eligible_for_adjustment", False),
                            }
                            for segment in row.get("by_instrument_timeframe", [])[:12]
                        ],
                    } for row in demo_rows]
                    research_optimizer_packet = _research_optimizer_review_packet()
                    learning_packet = {
                        "account_mode": "demo",
                        "closed_demo_trades": demo_trade_count,
                        "forward_forecast_samples": forward_forecast_samples,
                        "research_optimizer": research_optimizer_packet,
                        "attribution_basis": demo_evidence.get("attribution_basis"),
                        "strategies": compact_rows,
                        "strategy_config_revision": strategy_cfg.get("revision"),
                        "engine_config_revision": engine_cfg.get("revision"),
                        "engine_ids": list(engine_cfg.get("engines", {}).keys()),
                        "policy": {
                            "minimum_closed_trades": 30,
                            "minimum_observed_days": 7,
                            "minimum_expectancy": "positive after verified costs",
                            "minimum_profit_factor": 1.2,
                            "minimum_win_rate": 0.52,
                            "real_outcomes_excluded": True,
                            "no_automatic_settings_changes": True,
                            "no_order_execution": True,
                        },
                    }
                    learning_prompt = (
                        "أنت العقل المحلي المسؤول عن تنسيق المحركات والاستراتيجيات ومحرك البحث في Trade Signal Lab. " +
                        "راجع أيضًا research_optimizer وengine_weight_research المرفقين كدليل بحثي فقط؛ لا تعتبر مرشحيهما إعدادات قابلة للاعتماد، ولا تخلط نتائج البحث ببيانات Demo الموثقة. " +
                        "حلل نتائج صفقات Demo المغلقة والتوقعات الأمامية المحسومة للمحركات الثمانية، "
                        "واستخدم تقرير strategy_parameter_optimizer المرفق كدليل بحثي مساعد فقط. "
                        "افصل بين أدلة Demo الموثقة وتقارير البحث غير الموثقة، ولا تعتبر تقرير البحث تصريحًا لتغيير الإعدادات. "
                        "لكل استراتيجية ومحرك حدد: زيادة صغيرة أو خفض صغير أو تثبيت أو بيانات غير كافية، "
                        "مع ذكر الأرقام والسوق والإطار الزمني. لا تعتبر الارتباط سببية. "
                        "لا تقدم اقتراح تعديل إلا بعد تحقق 30 صفقة مغلقة و7 أيام وExpectancy موجب بعد التكاليف "
                        "وProfit Factor >= 1.2 وWin Rate >= 52%. "
                        "اكتب بوضوح أن أي تغيير يحتاج موافقة المستخدم. لا تغير أي ملف أو إعداد، ولا تنفذ صفقات، "
                        "ولا تستخدم نتائج Real. إذا كانت العينة غير كافية فاطلب استمرار جمع Demo. "
                        "أعد ملخصًا عربيًا عمليًا قصيرًا. بيانات التحليل: "
                        + json.dumps(learning_packet, ensure_ascii=False, separators=(",", ":"), allow_nan=False)[:9000]
                    )
                    learning_result = await local_ai_runtime.chat(
                        [{"role": "user", "content": learning_prompt}], max_tokens=360
                    )
                    learning_summary = str(learning_result.get("reply", "")).strip()[:1100]
                    if learning_summary:
                        ai_supervisor.record_event(
                            event_id=f"local-ai-demo-learning:{time.time_ns()}",
                            account_mode="system", event_type="ai_review",
                            payload={
                                "status": "demo_evidence_reviewed",
                                "component": "local_ai_demo_strategy_optimizer",
                                "reason": "scheduled_demo_only_strategy_learning",
                                "details": {
                                    "summary": learning_summary,
                                    "closed_demo_trades": demo_trade_count,
                                    "strategies_reviewed": len(compact_rows),
                                    "strategy_config_revision": strategy_cfg.get("revision"),
                                    "engine_config_revision": engine_cfg.get("revision"),
                                    "approval_required": True,
                                    "automatic_changes_applied": False,
                                    "real_outcomes_used": False,
                                    "orders_sent": False,
                                },
                            },
                        )

                    # Turn the deterministic Demo-only learning result into a durable
                    # approval item automatically. The AI review remains advisory;
                    # only the deterministic evidence gates build the exact snapshot.
                    try:
                        admin_token = _admin_token_value()
                        if len(admin_token) >= 32 and not await asyncio.to_thread(
                                learning_approval_store.has_recent_proposal,
                                int(strategy_cfg["revision"]), int(engine_cfg["revision"]), 24):
                            proposal_result = await asyncio.to_thread(
                                create_ai_learning_proposal, x_admin_token=admin_token)
                            if proposal_result.get("status") == "pending":
                                logging.info("Demo learning proposal queued for user approval")
                    except asyncio.CancelledError:
                        raise
                    except Exception as proposal_exc:
                        logging.warning("Scheduled Demo learning proposal was not created: %s",
                                        type(proposal_exc).__name__)
                        try:
                            ai_supervisor.record_event(
                                event_id=f"scheduled-learning-proposal-error:{time.time_ns()}",
                                account_mode="system", event_type="exception",
                                payload={"component": "scheduled_demo_learning_approval",
                                         "error_type": type(proposal_exc).__name__,
                                         "status": "proposal_creation_failed"})
                        except Exception:
                            pass
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                learning_detail = local_ai_runtime.failure_detail(exc)
                if local_ai_runtime.refusal_log_due("demo_learning_review"):
                    logging.warning(
                        "Local AI Demo learning review skipped (%s): %s | guard_passed=%s "
                        "reason=%s available=%sMB required=%sMB footprint=%sMB busy=%s",
                        "expected" if learning_detail.get("expected") else "fault",
                        learning_detail.get("error_message"),
                        learning_detail.get("memory_guard_passed"),
                        learning_detail.get("guard_reason"),
                        learning_detail.get("available_mb"), learning_detail.get("minimum_headroom_mb"),
                        learning_detail.get("footprint_mb"), learning_detail.get("busy"),
                    )
                else:
                    logging.debug("Local AI Demo learning review skipped: %s",
                                  learning_detail.get("error_message"))
                try:
                    ai_supervisor.record_event(
                        event_id=f"local-ai-demo-learning-error:{time.time_ns()}",
                        account_mode="system", event_type="exception",
                        payload={"component": "local_ai_demo_strategy_optimizer",
                                 "error_type": type(exc).__name__,
                                 "stack_signature": _exception_stack_signature(exc),
                                 "status": "review_failed"}
                    )
                except Exception:
                    pass
            # Real forward-evidence tuning is scheduled independently from Demo.
            # It creates account-scoped approval proposals only; it never applies
            # settings or submits broker orders. Real trade P&L remains excluded.
            try:
                admin_token = _admin_token_value()
                real_profile = exness_profile_status().get("real", {})
                if len(admin_token) >= 32 and real_profile.get("configured"):
                    with engine_config_store.account_scope("real"), strategy_config_store.account_scope("real"):
                        real_engine_cfg = engine_config_store.get_config()
                        real_strategy_cfg = strategy_config_store.get_config()
                    recent_real_proposal = await asyncio.to_thread(
                        learning_approval_store.has_recent_proposal,
                        real_strategy_cfg["revision"], real_engine_cfg["revision"], 24, "real"
                    )
                    if not recent_real_proposal:
                        real_proposal = await asyncio.to_thread(
                            create_ai_learning_proposal, account_mode="real", x_admin_token=admin_token
                        )
                        if real_proposal.get("status") == "pending":
                            logging.info("Real forward-evidence learning proposal queued for user approval")
            except asyncio.CancelledError:
                raise
            except Exception as real_proposal_exc:
                logging.warning("Scheduled Real forward-learning proposal was not created: %s",
                                type(real_proposal_exc).__name__)
                try:
                    ai_supervisor.record_event(
                        event_id=f"scheduled-real-learning-proposal-error:{time.time_ns()}",
                        account_mode="real", event_type="exception",
                        payload={"component": "scheduled_real_learning_approval",
                                 "error_type": type(real_proposal_exc).__name__,
                                 "status": "proposal_creation_failed"}
                    )
                except Exception:
                    pass

            await asyncio.sleep(interval)

    _ai_supervisor_task = asyncio.create_task(loop())


@app.on_event("shutdown")
async def _ai_supervisor_stop_loop():
    global _ai_supervisor_task
    if _ai_supervisor_task is not None:
        _ai_supervisor_task.cancel()
        try:
            await _ai_supervisor_task
        except asyncio.CancelledError:
            pass
        _ai_supervisor_task = None


@app.on_event("startup")
async def _auto_live_start_loop():
    # Persisted armed state must never silently resume broker execution, except for the
    # demo book, which re-arms itself after a host restart once the broker confirms it is
    # a trial account. See _demo_autoresume_after_restart: it has no way to name real.
    _fail_closed_after_backend_restart()
    global _demo_autoresume_task
    _demo_autoresume_task = asyncio.create_task(_demo_autoresume_with_retry())
    # Apply additive forecast-journal migrations before any read-only learning
    # status tool can inspect the store. Failure remains fail-closed for learning.
    try:
        import forecast_monitor
        await asyncio.to_thread(forecast_monitor.initialize_store)
    except Exception as exc:
        logging.warning("Forward forecast journal initialization failed: %s", type(exc).__name__)
    global _auto_live_task
    async def _reconcile_lifecycle_with_retry(account_mode: str) -> None:
        delays = (0, 2, 5)
        for index, delay in enumerate(delays):
            if delay:
                await asyncio.sleep(delay)
            last = index == len(delays) - 1
            try:
                await asyncio.to_thread(_reconcile_live_lifecycle, account_mode, True, last)
                if index:
                    logging.warning("Exness %s lifecycle reconciliation recovered on attempt %s of %s",
                                    account_mode, index + 1, len(delays))
                return
            except ExnessAPIError as exc:
                logging.warning(
                    "Exness %s lifecycle reconciliation attempt %s of %s deferred: %s",
                    account_mode, index + 1, len(delays), str(exc)[:180]
                )
            except Exception:
                logging.exception("Exness %s lifecycle reconciliation attempt %s of %s failed",
                                  account_mode, index + 1, len(delays))
        logging.warning("Exness %s lifecycle reconciliation gave up for this poll; continuing other account checks",
                        account_mode)

    poll = max(10, int(os.getenv("LIVE_AUTO_POLL_SECONDS", "30")))
    async def loop():
        failure_count = 0
        retry_delay = 10
        while True:
            await asyncio.sleep(poll if failure_count == 0 else retry_delay)
            try:
                profiles = exness_profile_status()
                for account_mode in ("demo", "real"):
                    # Always reconcile configured accounts: manual positions may remain
                    # open after their ACK is finalized and no request remains unresolved.
                    profile_state = profiles.get(account_mode, {})
                    if profile_state.get("configured") and profile_state.get("gateway_valid", True):
                        # Three attempts a few seconds apart, and only the last one counts as
                        # this poll's failed check. The book is already barred from entering
                        # while the lifecycle is not healthy, so retrying here delays the halt
                        # without ever letting an order through.
                        await _reconcile_lifecycle_with_retry(account_mode)
                # A lifecycle halt heals itself once the broker answers again: the same
                # demo-only, broker-verified resume that runs after a restart, at most once
                # every five minutes, and never against a stop he asked for.
                global _last_lifecycle_heal_attempt
                if time.time() - _last_lifecycle_heal_attempt >= 300:
                    _last_lifecycle_heal_attempt = time.time()
                    try:
                        outcome = await asyncio.to_thread(_demo_autoresume_after_restart)
                        # A heal that cannot arm is the interesting one: say why, once every
                        # five minutes, so a book waiting on the broker reads differently
                        # from a book nobody is trying to bring back.
                        reason = str(outcome.get("reason", "")) if isinstance(outcome, dict) else ""
                        if reason and reason != "already_armed":
                            logging.warning("Demo lifecycle heal attempt: %s", reason)
                    except Exception:
                        logging.exception("Demo lifecycle heal attempt failed")
                from scan_universe import scan_batch_per_cycle
                batch = scan_batch_per_cycle()
                for slot in range(batch):
                    outcome = await asyncio.to_thread(_auto_live_cycle)
                    # Only a plain scan step may be followed by another slot in the same
                    # tick: a candidate awaiting approval, a halt, or broker throttling
                    # ends the tick so the next one starts clean.
                    if not _scan_slot_can_continue(outcome):
                        break
                # A completed cycle means the worker recovered.
                failure_count = 0
                retry_delay = 10
            except Exception as exc:
                failure_count += 1
                retry_delay = min(10 * (2 ** min(failure_count - 1, 5)), 300)
                logging.exception(
                    "Automatic Exness engine cycle failed; retrying in %s seconds",
                    retry_delay
                )
                try:
                    auto_live.set_state(
                        last_decision="ERROR",
                        last_reason=f"automatic_retry_{failure_count}:{type(exc).__name__}",
                        last_run_at=datetime.now(timezone.utc).isoformat(),
                    )
                except Exception:
                    logging.exception("Could not publish automatic engine recovery status")
    _auto_live_task = asyncio.create_task(loop())


@app.websocket("/exness/api/stream/ticks/{instrument}")
async def exness_api_ticks(websocket: WebSocket, instrument: str, account_mode: str = "demo"):
    """Authenticated read-only proxy for the selected Exness profile's live ticks."""
    import json as _json
    import websockets
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,11}", instrument) or account_mode not in {"demo", "real"}:
        await websocket.close(code=1008, reason="Invalid instrument or account_mode")
        return
    # Starlette HTTP middleware does not protect WebSocket handshakes. Enforce
    # the same bearer-token perimeter explicitly before opening the upstream feed.
    require_auth = (os.getenv("TSL_ALLOW_INSECURE_LOCAL_DEV", "false").strip().lower() not in {"1", "true", "yes", "on"} or os.getenv("TSL_REQUIRE_AUTH", "false").strip().lower() in {"1", "true", "yes", "on"})
    if require_auth:
        expected = os.getenv("TSL_API_TOKEN", "").strip()
        authorization = websocket.headers.get("authorization", "")
        supplied = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
        await websocket.accept()
        if len(expected) < 32:
            await websocket.close(code=1011, reason="Backend authentication is misconfigured")
            return
        if not supplied or not hmac.compare_digest(supplied, expected):
            await websocket.close(code=4401, reason="Authentication required")
            return
    else:
        await websocket.accept()
    try:
        client = ExnessReadOnlyClient.from_profile(account_mode)
        access_point = client.access_point or client.discover_access_point()
        path = f"/v1/server-events/accounts/{client.account_id}/ws/ticks"
        headers = client.signed_websocket_headers(path)
        ws_url = "wss://" + access_point.removeprefix("https://") + path
        async with websockets.connect(ws_url, additional_headers=headers, subprotocols=["exness-ws-protocol"], open_timeout=12,
                                       close_timeout=3, ping_interval=20, proxy=None) as upstream:
            await upstream.send(_json.dumps({"id": "tsl-ticks-1", "subscribe": {
                "event": "ticks", "instruments": [instrument]}}, separators=(",", ":")))
            async for message in upstream:
                await websocket.send_text(message if isinstance(message, str) else message.decode("utf-8"))
    except WebSocketDisconnect:
        return
    except Exception as exc:
        try:
            await websocket.close(code=1011, reason="Exness tick stream unavailable; check backend logs")
        except Exception as exc:
            pass


@app.websocket("/exness/api/stream/events")
async def exness_api_transaction_events(websocket: WebSocket, account_mode: str = "demo"):
    """Read-only proxy for the selected profile's Exness transaction/account events."""
    import json as _json
    import websockets
    if account_mode not in {"demo", "real"}:
        await websocket.close(code=1008, reason="account_mode must be demo or real")
        return
    require_auth = (os.getenv("TSL_ALLOW_INSECURE_LOCAL_DEV", "false").strip().lower() not in {"1", "true", "yes", "on"} or os.getenv("TSL_REQUIRE_AUTH", "false").strip().lower() in {"1", "true", "yes", "on"})
    await websocket.accept()
    if require_auth:
        expected = os.getenv("TSL_API_TOKEN", "").strip()
        authorization = websocket.headers.get("authorization", "")
        supplied = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
        if len(expected) < 32 or not supplied or not hmac.compare_digest(supplied, expected):
            await websocket.close(code=4401, reason="Authentication required")
            return
    try:
        client = ExnessReadOnlyClient.from_profile(account_mode)
        access_point = client.access_point or client.discover_access_point()
        path = f"/v1/server-events/accounts/{client.account_id}/ws/events"
        headers = client.signed_websocket_headers(path)
        ws_url = "wss://" + access_point.removeprefix("https://") + path
        async with websockets.connect(ws_url, additional_headers=headers, subprotocols=["exness-ws-protocol"], open_timeout=12,
                                       close_timeout=3, ping_interval=20, proxy=None) as upstream:
            await upstream.send(_json.dumps({"id": f"tsl-{account_mode}-transactions", "subscribe": {
                "event": "transactions"}}, separators=(",", ":")))
            # The transactions subscription supplies the initial trading snapshot and
            # finalized deltas. Account-state events add the periodic equity/margin
            # updates needed by the live account dashboard.
            await upstream.send(_json.dumps({"id": f"tsl-{account_mode}-account-state", "subscribe": {
                "event": "account_state"}}, separators=(",", ":")))
            async for message in upstream:
                raw_message = message if isinstance(message, str) else message.decode("utf-8")
                # A transaction_event is a finalized delta, not a full account snapshot.
                # Reconcile only correlated requests; snapshots remain the recovery source.
                try:
                    event = _json.loads(raw_message)
                    _reconcile_exness_transaction_event(account_mode, event)
                except (ValueError, TypeError, AttributeError):
                    pass
                await websocket.send_text(raw_message)
        await websocket.close(code=1000, reason="Exness transaction stream ended")
    except WebSocketDisconnect:
        return
    except Exception as exc:
        try:
            await websocket.close(code=1011, reason=f"Exness transaction stream unavailable ({type(exc).__name__}); reconnect and reconcile snapshot")
        except Exception as exc:
            pass


@app.get("/engine/info")
def engine_info():
    return {"version":API_VERSION,"timeframes":list(TIMEFRAMES),
      # What the sweep actually walks, which is narrower than what the app can analyse.
      "scan_timeframes":list(scan_timeframes()),
      "modes":["forex"],"risk_profile":"low",
            "strategies":["EMA trend","MACD momentum","RSI filter","Bollinger mean context","Stochastic filter","Pin Bar","Engulfing","Breakout/Retest context","Liquidity sweep heuristic","ADX regime filter","Supertrend","Ichimoku context","CCI momentum","Williams %R filter","Aroon trend","Donchian breakout","Keltner breakout","DeMarker pressure","Bulls/Bears Power","ROC momentum","Awesome Oscillator"],
      "indicator_calculation_endpoint":"indicator_values is included in POST /analyze responses",
      "vision_endpoint":"POST /vision/reconstruct (calibrated candidate OHLC); POST /analyze-screen (explicit user-confirmed, unverified screenshot OHLC; analysis-only)",
      "safety_endpoints":["POST /safety/evaluate-signal"],
      "research_endpoints":["GET /research/methods","POST /research/eight-engine-ensemble","POST /research/eight-engine-strategy-consensus","POST /research/forecast-observations","PUT /research/forecast-observations/{forecast_id}/actual","GET /research/forecast-performance","GET /exness/research/execution-costs","GET /exness/accounts/{account_mode}/deals","GET /research/model-runtime/status","GET /research/model-runtime/preflight","POST /research/chronos2-forecast","POST /research/ttm-forecast","POST /research/foundation-forecast","POST /research/foundation-compare","POST /research/holt-forecast","POST /analysis/payout-economics","POST /analysis/market-regime","POST /analysis/signal-intelligence","POST /analysis/multi-timeframe","POST /risk/check","GET /ai/providers","GET /models/registry","GET /research/ai-integration-audit","POST /research/ai-runtime-validation","POST /ai/configure","POST /ai/test","POST /ai/review"],
      "data_policy":"Exness account verification, instrument conditions and signed live tick/transaction WebSocket proxies are implemented; live feed availability requires credentialed verification; trading execution remains gated",
      "execution":"analysis_only"}



@app.post("/vision/reconstruct")
def vision_reconstruct_endpoint(payload: VisionReconstructionRequest):
    """Reconstruct candidate OHLC from an explicitly consented and calibrated image.

    The result is an observation only. It never auto-submits to /analyze or emits
    a trade signal because pixel extraction requires validation against the source.
    """
    if payload.capture_confirmed is not True:
        raise HTTPException(403, "User screen-capture consent is required")
    try:
        from candle_vision import reconstruct_candles
        result = reconstruct_candles(
            image_base64=payload.image_base64, roi=payload.roi,
            price_at_top=payload.price_at_top, price_at_bottom=payload.price_at_bottom,
            timeframe_seconds=TIMEFRAME_SECONDS[payload.timeframe],
            rightmost_timestamp=payload.rightmost_timestamp,
            bullish_color=payload.bullish_color, bearish_color=payload.bearish_color,
            max_candles=payload.max_candles, color_tolerance=payload.color_tolerance)
    except ImportError:
        raise HTTPException(503, "Install backend/requirements-vision.txt to enable image reconstruction")
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    result.update({"symbol": "user_must_confirm_symbol", "timeframe": payload.timeframe,
                   "analysis_ready": False, "entry_signal": None,
                   "required_next_step": "Review reconstructed candles, verify symbol and market class, then explicitly submit validated OHLC to /analyze-screen."})
    return result


@app.post("/analyze-screen")
def analyze_screen(payload: Dict[str, Any]):
    """Analyze only explicitly user-reviewed screen-derived OHLC, then apply a one-way safety gate.

    The gate can preserve a base candidate or downgrade it to WAIT; it cannot create or
    strengthen a direction. Screenshot-derived prices remain unverified observations.
    """
    required={"symbol","timeframe","mode","candles","capture_confirmed"}
    if not required.issubset(payload): raise HTTPException(400,"Missing screen-analysis fields")
    if payload.get("capture_confirmed") is not True: raise HTTPException(400,"User screen-capture consent is required")
    if payload.get("timeframe") not in INTERVALS: raise HTTPException(400,"Unsupported timeframe")
    if not isinstance(payload.get("candles"),list) or len(payload["candles"])<60:
        raise HTTPException(422,"At least 60 manually reviewed OHLC candles are required; OCR text alone is insufficient")
    req=AnalyzeRequest(symbol=str(payload["symbol"]),timeframe=payload["timeframe"],mode=payload["mode"],candles=payload["candles"])
    base=analyze(req,source="User-calibrated screenshot OHLC (unverified)",live=False)
    regime_info=classify_regime(req.candles)
    from signal_intelligence import evaluate_signal_intelligence
    gate=evaluate_signal_intelligence(base,regime_info)
    result=base.model_dump()
    result["base_direction"]=base.direction
    result["direction"]=gate["direction"]
    result["quality"]="rejected" if gate["decision"]=="WAIT" else base.quality
    if gate["decision"]=="WAIT":
        result["reasons"]=[*base.reasons,*gate["gate_reasons"]]
    result["signal_intelligence"]=gate
    result["data_quality"]={"source":"screen_reconstructed_user_reviewed_unverified","minimum_candles":60,
        "received_candles":len(req.candles),"timestamps_monotonic":True,
        "broker_quote_verified":False,"source_is_screenshot":True}
    result["execution"]="analysis_only"
    return result

@app.post("/analyze", response_model=AnalysisResponse)
def analyze_endpoint(req: AnalyzeRequest):
    result = analyze(req)
    try:
        ai_supervisor.record_event(
            event_id=f"analysis:{time.time_ns()}", account_mode="system", event_type="analysis",
            payload={"symbol": result.symbol, "timeframe": result.timeframe,
                     "direction": result.direction, "score": result.score,
                     "quality": result.quality, "regime": result.regime,
                     "source": result.data_source, "data_is_live": result.is_live_data}
        )
    except Exception as exc:
        logging.warning("AI supervisor analysis journal write failed: %s", type(exc).__name__)
    return result

def _ai_review_blocks_direction(direction: str, review: dict) -> bool:
    """Conservative advisory gate: neutral/opposing bias, high risk or red flags block."""
    expected_bias = "bullish" if direction in {"CALL", "BUY"} else "bearish"
    return (review.get("bias") != expected_bias or review.get("risk_level") == "high"
            or bool(review.get("red_flags")))


@app.post("/analysis/market-regime")
def market_regime_endpoint(req: AnalyzeRequest):
    return {"symbol":req.symbol,"timeframe":req.timeframe,**classify_regime(req.candles)}

@app.post("/analysis/multi-timeframe")
def multi_timeframe_endpoint(req: MultiTimeframeRequest):
    results={}
    for tf, candles in req.candles_by_timeframe.items():
        results[tf]=analyze(AnalyzeRequest(symbol=req.symbol,timeframe=tf,mode=req.mode,candles=candles),source="user_supplied_multi_timeframe",live=False).model_dump()
    from timeframe_confluence import resolve_multi_timeframe
    decision = resolve_multi_timeframe(req.primary_timeframe, results)
    return {"symbol": req.symbol, "primary_timeframe": req.primary_timeframe,
            **decision, "timeframe_results": results}

@app.post("/risk/check")
def risk_check_endpoint(req: RiskCheckRequest):
    try:return risk_decision(req.day_pnl,req.loss_streak,req.trades_today,req.daily_loss_limit,req.max_loss_streak,req.max_trades)
    except ValueError as exc:raise HTTPException(422,str(exc))

@app.post("/research/monte-carlo-risk")
def monte_carlo_risk_endpoint(
    req: MonteCarloRiskRequest,
    x_admin_token: str = Header(default="", alias="X-Admin-Token"),
):
    _require_supervisor_admin(x_admin_token)
    try:
        result = monte_carlo_risk(
            req.trade_returns, req.starting_balance, req.simulations,
            req.trades_per_path, req.seed,
        )
        return {
            **result,
            "account_mode": "demo",
            "seed": req.seed,
            "data_provenance": "caller_supplied_demo_returns_not_broker_verified",
            "costs_verified": False,
            "promotion_eligible": False,
            "execution": "research_only_no_orders_sent",
            "live_eligible": False,
        }
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None

@app.post("/research/ai-runtime-validation")
def ai_runtime_validation_endpoint():
    """Run local smoke tests using synthetic candles and cached weights only; no downloads."""
    from ai_runtime_validation import run_ai_runtime_validation
    return run_ai_runtime_validation()


def _maybe_record_forecast(req, report: dict, horizon: int):
    """Persist a forecast only when the request explicitly opts in."""
    if not getattr(req, "record_observation", False):
        return None
    rows = report.get("forecast") or []
    if not rows:
        raise ValueError("Cannot record an empty forecast")
    final = rows[-1]
    predicted = final.get("median", final.get("forecast_close"))
    if predicted is None or not math.isfinite(float(predicted)) or float(predicted) <= 0:
        raise ValueError("Cannot record an invalid forecast price")
    step_seconds = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}[req.timeframe]
    last_timestamp = req.candles[-1].timestamp if req.candles else None
    target_timestamp = (int(last_timestamp) + step_seconds * horizon) if last_timestamp else None
    from forecast_monitor import record_forecast
    try:
        regime = classify_regime(req.candles).get("regime", "unknown")
    except Exception as exc:
        regime = "unknown"
    return record_forecast(
        symbol=req.symbol, timeframe=req.timeframe,
        model=str(report.get("model") or "unknown_model")[:64],
        horizon_candles=horizon, origin_close=float(req.candles[-1].close),
        forecast_close=float(predicted), target_timestamp=target_timestamp,
        market_regime=regime,
        account_mode=getattr(req, "account_mode", "unknown"))


class FoundationForecastRequest(AnalyzeRequest):
    model_id: str
    prediction_length: int = Field(default=3, ge=1, le=12)
    record_observation: bool = False
    account_mode: str = Field(default="unknown", pattern="^(demo|real|unknown)$")

    @model_validator(mode="after")
    def validate_foundation_model(self):
        from model_runtime_diagnostics import MODELS
        if self.model_id not in MODELS:
            raise ValueError(f"model_id must be one of: {', '.join(MODELS)}")
        minimum = MODELS[self.model_id]["minimum_candles"]
        if len(self.candles) < minimum:
            raise ValueError(f"{self.model_id} requires at least {minimum} chronological candles")
        return self


@app.post("/research/foundation-forecast")
def foundation_forecast_endpoint(req: FoundationForecastRequest):
    """Explicit optional open-weight model inference; research only, never a trade signal."""
    try:
        from foundation_models_research import run_foundation_forecast
        report = run_foundation_forecast(req.model_id, req.candles, req.timeframe, req.prediction_length)
        observation = _maybe_record_forecast(req, report, req.prediction_length) if req.record_observation else None
        return {"symbol":req.symbol,"timeframe":req.timeframe,"mode":req.mode,
                "execution":"analysis_only","research":report,"observation":observation}
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


class FoundationCompareRequest(AnalyzeRequest):
    model_ids: List[str] = Field(min_length=1, max_length=6)
    prediction_length: int = Field(default=3, ge=1, le=12)
    record_observation: bool = False

    @model_validator(mode="after")
    def validate_foundation_models(self):
        from foundation_models_research import MODEL_SPECS
        if len(set(self.model_ids)) != len(self.model_ids):
            raise ValueError("model_ids must not contain duplicates")
        unknown = [item for item in self.model_ids if item not in MODEL_SPECS]
        if unknown:
            raise ValueError(f"Unsupported model_ids: {', '.join(unknown)}")
        return self


@app.post("/research/foundation-compare")
def foundation_compare_endpoint(req: FoundationCompareRequest):
    """Run explicitly selected optional models side by side; no live signal is emitted."""
    from foundation_models_research import run_foundation_forecast
    from forecast_monitor import performance_report
    results = []
    for model_id in req.model_ids:
        try:
            report = run_foundation_forecast(model_id, req.candles, req.timeframe, req.prediction_length)
            observation = _maybe_record_forecast(req, report, req.prediction_length) if req.record_observation else None
            results.append({"model_id":model_id,"status":"completed","research":report,"observation":observation})
        except (RuntimeError, ValueError) as exc:
            results.append({"model_id":model_id,"status":"unavailable_or_failed","error":str(exc)[:500]})
    successful = [item["research"] for item in results if item["status"] == "completed"]
    biases = [item["forecast_bias"] for item in successful]
    consensus = (biases[0] if len(biases) >= 2 and all(value == biases[0] for value in biases)
                 else "mixed" if len(biases) >= 2 else "insufficient_models" if biases else "unavailable")
    history = performance_report(symbol=req.symbol, timeframe=req.timeframe,
                                  horizon_candles=req.prediction_length, minimum_samples=30)
    selected = set(req.model_ids)
    eligible = [item for item in history["model_diagnostics"]["leaderboard"]
                if item["eligible"] and item["model"] in selected]
    eligible.sort(key=lambda item: (item["metrics"]["smape_pct"],
                                    -item["metrics"]["directional_accuracy_pct"], item["model"]))
    winner = eligible[0] if eligible else None
    return {"symbol":req.symbol,"timeframe":req.timeframe,"prediction_length":req.prediction_length,
            "results":results,"successful_models":len(successful),"requested_models":len(req.model_ids),
            "directional_consensus":consensus,
            "historical_best_model":winner,
            "selection_policy":"Historical winner is reported only with at least 30 resolved observations per model for the same symbol, timeframe, and horizon; otherwise no winner is selected.",
            "execution":"analysis_only","signal_generation":False,
            "warning":"Agreement is not a calibrated probability or trade signal. A historical ranking does not guarantee future performance."}


class Chronos2ForecastRequest(AnalyzeRequest):
    prediction_length: int = Field(default=3, ge=1, le=12)
    record_observation: bool = False


@app.post("/research/chronos2-forecast")
def chronos2_forecast_endpoint(req: Chronos2ForecastRequest):
    """Explicitly invoked zero-shot foundation-model forecast; never a trade signal."""
    try:
        from chronos2_research import run_chronos2_forecast
        report = run_chronos2_forecast(req.candles, req.timeframe, req.prediction_length)
        observation = _maybe_record_forecast(req, report, req.prediction_length)
        return {"symbol":req.symbol,"timeframe":req.timeframe,"mode":req.mode,
                "execution":"analysis_only","research":report,"observation":observation}
    except RuntimeError as exc:
        raise HTTPException(503,str(exc))
    except ValueError as exc:
        raise HTTPException(422,str(exc))

class TTMForecastRequest(AnalyzeRequest):
    prediction_length: int = Field(default=3, ge=1, le=12)
    record_observation: bool = False

    @model_validator(mode="after")
    def validate_ttm_history(self):
        if len(self.candles) < 512:
            raise ValueError("TTM requires at least 512 chronological candles")
        return self


@app.post("/research/ttm-forecast")
def ttm_forecast_endpoint(req: TTMForecastRequest):
    """Explicitly invoked IBM Granite TTM forecast; never a trade signal."""
    try:
        from ttm_research import run_ttm_forecast
        report = run_ttm_forecast(req.candles, req.timeframe, req.prediction_length)
        observation = _maybe_record_forecast(req, report, req.prediction_length)
        return {"symbol":req.symbol,"timeframe":req.timeframe,"mode":req.mode,
                "execution":"analysis_only","research":report,"observation":observation}
    except RuntimeError as exc:
        raise HTTPException(503,str(exc))
    except ValueError as exc:
        raise HTTPException(422,str(exc))


class HoltForecastRequest(AnalyzeRequest):
    prediction_length: int = Field(default=3, ge=1, le=12)
    record_observation: bool = False


@app.post("/research/holt-forecast")
def holt_forecast_endpoint(req: HoltForecastRequest):
    """Run a dependency-free damped Holt statistical forecast; research only."""
    try:
        from holt_forecast import run_holt_forecast
        report = run_holt_forecast(req.candles, req.timeframe, req.prediction_length)
        observation = _maybe_record_forecast(req, report, req.prediction_length)
        return {"symbol": req.symbol, "timeframe": req.timeframe, "mode": req.mode,
                "execution": "analysis_only", "research": report, "observation": observation}
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


class ScreenshotCandleRequest(BaseModel):
    """User-consented chart screenshot with explicit manual calibration."""
    image_base64: str = Field(min_length=100, max_length=12_000_000)
    roi: Dict[str, float]
    price_at_top: float
    price_at_bottom: float
    timeframe_seconds: int = Field(ge=60, le=3600)
    rightmost_timestamp: int = Field(gt=0)
    bullish_color: str = Field(pattern=r"^#[0-9A-Fa-f]{6}$")
    bearish_color: str = Field(pattern=r"^#[0-9A-Fa-f]{6}$")
    max_candles: int = Field(default=120, ge=60, le=300)
    color_tolerance: float = Field(default=65.0, ge=20, le=130)


@app.post("/vision/reconstruct-candles")
def reconstruct_screen_candles(req: ScreenshotCandleRequest):
    """Reconstruct candidate OHLC from a user-calibrated screenshot for research only; no broker orders."""
    try:
        from candle_vision import reconstruct_candles
        return reconstruct_candles(**req.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except ImportError as exc:
        raise HTTPException(503, "Screenshot vision dependencies are unavailable") from exc


@app.get("/research/strategy-config")
def get_strategy_config(account_mode: str = "demo",
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Read versioned account-scoped strategy controls; research-only."""
    _require_supervisor_admin(x_admin_token)
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, "account_mode must be demo or real")
    with strategy_config_store.account_scope(account_mode):
        return strategy_config_store.get_config()


@app.get("/research/strategy-config/history")
def get_strategy_config_history(limit: int = 30, account_mode: str = "demo",
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token)
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, "account_mode must be demo or real")
    try:
        with strategy_config_store.account_scope(account_mode):
            return {"items": strategy_config_store.history(limit)}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.put("/research/strategy-config")
async def update_strategy_config(request: Request, account_mode: str = "demo",
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Save an explicit, authenticated user edit to research-only strategy controls."""
    _require_supervisor_admin(x_admin_token, allow_delegation=False)
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, "account_mode must be demo or real")
    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError("strategy_config_payload_must_be_object")
        allowed = {"global", "strategies", "expected_revision", "reason"}
        if set(payload) - allowed or not {"global", "strategies", "expected_revision"}.issubset(payload):
            raise ValueError("strategy_config_requires_global_strategies_and_expected_revision")
        expected_revision = payload["expected_revision"]
        reason = payload.get("reason", "android_strategy_center")
        config = {"global": payload["global"], "strategies": payload["strategies"]}
        with strategy_config_store.account_scope(account_mode):
            return strategy_config_store.save_config(config, expected_revision=expected_revision, reason=reason)
    except ValueError as exc:
        status = 409 if "revision_conflict" in str(exc) else 422
        raise HTTPException(status, str(exc)) from None


@app.post("/research/strategy-config/rollback")
async def rollback_strategy_config(request: Request, account_mode: str = "demo",
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token, allow_delegation=False)
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, "account_mode must be demo or real")
    try:
        payload = await request.json()
        if not isinstance(payload, dict) or set(payload) != {"revision", "expected_revision"}:
            raise ValueError("rollback_requires_revision_and_expected_revision")
        with strategy_config_store.account_scope(account_mode):
            return strategy_config_store.rollback(payload["revision"], expected_revision=payload["expected_revision"])
    except ValueError as exc:
        raise HTTPException(409 if "revision_conflict" in str(exc) else 422, str(exc)) from None


@app.post("/research/walk-forward")
def historical_walk_forward_endpoint(
    req: HistoricalValidationRequest,
    x_admin_token: str = Header(default="", alias="X-Admin-Token"),
):
    """Evaluate supplied timestamped OHLC data chronologically with explicit costs; never trades."""
    _require_supervisor_admin(x_admin_token)
    try:
        from historical_validation import walk_forward_evaluate
        with strategy_config_store.account_scope(req.account_mode):
            saved = strategy_config_store.get_config()
            report = walk_forward_evaluate(
                req.candles, req.symbol, req.timeframe, market=req.market,
                split_ratio=req.split_ratio, round_trip_cost_bps=req.round_trip_cost_bps,
                strategy_config={"global": saved["global"], "strategies": saved["strategies"]},
            )
        report["account_mode"] = req.account_mode
        return report
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.post("/research/strategy-ensemble")
def strategy_ensemble_endpoint(req: AnalyzeRequest):
    """Run the independent six-family strategy research layer; never executes trades."""
    try:
        from strategy_engine import evaluate_strategies
        from exness_universe import infer_category
        category, category_source = infer_category(req.symbol.upper().removesuffix("M").removesuffix("C"))
        market = {
            "forex_candidate": "forex", "commodities_candidate": "metals",
            "indices_candidate": "indices", "crypto_candidate": "crypto",
        }.get(category, "unknown")
        if market == "metals" and req.symbol.upper().startswith(("USOIL", "UKOIL", "XNG", "NGAS")):
            market = "energies"
        with strategy_config_store.account_scope(req.account_mode):
            saved_config = strategy_config_store.get_config()
            report = evaluate_strategies(req.candles, req.timeframe,
                config={"global": saved_config["global"], "strategies": saved_config["strategies"]},
                market=market)
        from strategy_forward_monitor import record_and_resolve as record_strategy_forward
        report["forward_learning_journal"] = record_strategy_forward(
            account_mode=req.account_mode, symbol=req.symbol, timeframe=req.timeframe,
            candles=req.candles, strategy_report=report)
        return {"symbol": req.symbol, "timeframe": req.timeframe, "account_mode": req.account_mode, "market": market,
                "market_classification_source": category_source,
                "strategy_config_revision": saved_config["revision"],
                "execution": "analysis_only", "research": report}
    except ValueError as exc:
        raise HTTPException(422, str(exc))


class ForecastObservationRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    timeframe: str
    model: str = Field(min_length=1, max_length=64)
    horizon_candles: int = Field(ge=1, le=12)
    origin_close: float = Field(gt=0)
    forecast_close: float = Field(gt=0)
    target_timestamp: Optional[int] = Field(default=None, gt=0)
    market_regime: str = Field(default="unknown", max_length=32)
    account_mode: str = Field(default="unknown", pattern="^(demo|real|unknown)$")

    @model_validator(mode="after")
    def validate_observation(self):
        if self.timeframe not in INTERVALS:
            raise ValueError("Unsupported timeframe")
        if not self.symbol.strip() or not self.model.strip():
            raise ValueError("symbol and model must not be blank")
        if not math.isfinite(self.origin_close) or not math.isfinite(self.forecast_close):
            raise ValueError("Forecast prices must be finite")
        return self


class ForecastActualRequest(BaseModel):
    actual_close: float = Field(gt=0)

    @model_validator(mode="after")
    def validate_actual(self):
        if not math.isfinite(self.actual_close):
            raise ValueError("Actual close must be finite")
        return self


@app.post("/research/forecast-observations")
def create_forecast_observation(req: ForecastObservationRequest):
    """Persist a forward forecast for later scoring against its observed close."""
    try:
        from forecast_monitor import record_forecast
        row = record_forecast(**req.model_dump())
        return {"observation": row, "execution": "analysis_only"}
    except (ValueError, OSError) as exc:
        raise HTTPException(422, str(exc))


@app.put("/research/forecast-observations/{forecast_id}/actual")
def resolve_forecast_observation(forecast_id: int, req: ForecastActualRequest,
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Attach a caller-observed close to a forecast that carries no verified ensemble provenance.

    A row journaled from a complete eight-engine batch is scored only by the market
    candles that arrive for its own symbol and timeframe. Accepting a manual value for
    one would turn an unverified number into engine-weight evidence, and a resolved row
    can never be corrected afterwards.
    """
    _require_supervisor_admin(x_admin_token)
    try:
        import forecast_monitor
        stored = forecast_monitor.observation(forecast_id)
        if int(stored.get("ensemble_complete") or 0) == 1:
            raise HTTPException(
                status_code=409,
                detail="verified_ensemble_forecast_resolves_only_from_market_candles")
        return {"observation": forecast_monitor.resolve_forecast(forecast_id, req.actual_close),
                "execution": "analysis_only"}
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    except OSError as exc:
        raise HTTPException(503, str(exc))


@app.get("/research/forecast-performance")
def forecast_performance(symbol: Optional[str] = None, timeframe: Optional[str] = None,
                         model: Optional[str] = None, market_regime: Optional[str] = None,
                         horizon_candles: Optional[int] = None, limit: int = 500, minimum_samples: int = 30,
                         recent_window: int = 20, account_mode: str = "demo"):
    """Return forecast accuracy, regime breakdowns, and UTC daily/weekly reports."""
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, "account_mode must be demo or real")
    if timeframe is not None and timeframe not in TIMEFRAMES:
        raise HTTPException(422, "Unsupported forecast timeframe")
    if market_regime is not None and market_regime.lower() not in {"trend", "range", "high_volatility", "unstable", "unknown"}:
        raise HTTPException(422, "Unsupported market_regime")
    if horizon_candles is not None and not 1 <= horizon_candles <= 12:
        raise HTTPException(422, "horizon_candles must be between 1 and 12")
    if not 1 <= limit <= 5000:
        raise HTTPException(422, "limit must be between 1 and 5000")
    if not 10 <= minimum_samples <= 500:
        raise HTTPException(422, "minimum_samples must be between 10 and 500")
    if not 5 <= recent_window <= 100:
        raise HTTPException(422, "recent_window must be between 5 and 100")
    try:
        from forecast_monitor import performance_report
        return performance_report(symbol=symbol, timeframe=timeframe, model=model,
                                  market_regime=market_regime, horizon_candles=horizon_candles,
                                  limit=limit, account_mode=account_mode,
                                  minimum_samples=minimum_samples, recent_window=recent_window)
    except (ValueError, OSError) as exc:
        raise HTTPException(503, str(exc))


def _persist_provider_key(provider: str, api_key: str, model: str | None = None) -> None:
    """Persist a provider key/model in backend/.env without returning or logging secrets."""
    env_path = Path(__file__).with_name(".env")
    env_path.parent.mkdir(parents=True, exist_ok=True)
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    provider_settings = {
        "gemini": ("GEMINI_API_KEY", "GEMINI_MODEL", "gemini-3.8-flash"),
        "zai": ("ZAI_API_KEY", "ZAI_MODEL", "glm-4.7-flash"),
    }
    if provider not in provider_settings:
        raise ValueError("Unsupported provider")
    variable, model_variable, default_model = provider_settings[provider]
    replacements = {variable: f"{variable}={api_key}", model_variable: f"{model_variable}={model or default_model}"}
    updated = []
    written = set()
    for line in lines:
        key_name = line.split("=", 1)[0] if "=" in line else None
        if key_name in replacements:
            if key_name not in written:
                updated.append(replacements[key_name])
                written.add(key_name)
        else:
            updated.append(line)
    for key_name, replacement in replacements.items():
        if key_name not in written:
            updated.append(replacement)
    content = "\n".join(updated).rstrip() + "\n"
    fd, temp_name = tempfile.mkstemp(prefix=".env.", dir=str(env_path.parent), text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, env_path)
        os.chmod(env_path, 0o600)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    os.environ[variable] = api_key
    os.environ[model_variable] = model or default_model



def _ai_supervisor_interval_seconds() -> int:
    try:
        configured = int(os.getenv("TSL_AI_SUPERVISOR_INTERVAL_SECONDS", "900"))
    except (TypeError, ValueError):
        configured = 900
    return min(3600, max(300, configured))


def _require_supervisor_admin(token: str, allow_delegation: bool = True) -> None:
    if not _admin_authorized(token, allow_delegation=allow_delegation):
        raise HTTPException(status_code=403, detail="Valid X-Admin-Token is required")


def _require_research_worker_token(token: str) -> None:
    """Authorize only the isolated worker's read-snapshot / sanitized-evidence routes."""
    expected = os.getenv("TSL_RESEARCH_WORKER_TOKEN", "").strip()
    forbidden = {
        _admin_token_value(),
        _live_confirmation_value(),
        os.getenv("TSL_API_TOKEN", "").strip(),
    }
    if (len(expected) < 32 or len(expected) > 128
            or expected.lower().startswith("replace_with_")
            or expected in forbidden):
        raise HTTPException(status_code=503, detail="Research worker authentication is not configured")
    if not token or not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Research worker authentication required")


@app.get("/ai/supervisor/central-controller")
def ai_central_controller_status(account_mode: str = "demo",
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token)
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, "account_mode must be demo or real")
    import central_ai_controller
    return central_ai_controller.status(account_mode)


@app.get("/ai/supervisor/workflows")
def ai_workflow_list(x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token)
    return agent_orchestrator.list_recent_runs()


@app.post("/ai/supervisor/workflows")
async def ai_workflow_start(request: Request,
                            x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token)
    try:
        payload = await request.json()
        if not isinstance(payload, dict) or set(payload) != {"account_mode", "instrument", "timeframe"}:
            raise ValueError("workflow_requires_account_mode_instrument_timeframe")
        return agent_orchestrator.start_run(**payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@app.get("/ai/supervisor/workflows/{run_id}")
def ai_workflow_get(run_id: str,
                    x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token)
    try:
        result = agent_orchestrator.get_run(run_id)
        if result is None:
            raise HTTPException(status_code=404, detail="workflow_run_not_found")
        return result
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@app.post("/ai/supervisor/workflows/{run_id}/step")
async def ai_workflow_advance(run_id: str, request: Request,
                              x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token)
    try:
        payload = await request.json()
        if not isinstance(payload, dict) or set(payload) - {"outcome"}:
            raise ValueError("workflow_step_arguments_invalid")
        return agent_orchestrator.advance_run(run_id, outcome=payload.get("outcome", "completed"))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip("'")) from None
    except ValueError as exc:
        raise HTTPException(status_code=409 if "approval" in str(exc) or "terminal" in str(exc) else 422,
                            detail=str(exc)) from None


@app.post("/ai/supervisor/workflows/{run_id}/approval")
async def ai_workflow_approval(run_id: str, request: Request,
                               x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token, allow_delegation=False)
    try:
        payload = await request.json()
        if not isinstance(payload, dict) or set(payload) != {"decision"}:
            raise ValueError("workflow_approval_requires_decision")
        return agent_orchestrator.decide_approval(run_id, payload["decision"])
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip("'")) from None
    except ValueError as exc:
        raise HTTPException(status_code=409 if "approval" in str(exc) or "disabled" in str(exc) else 422,
                            detail=str(exc)) from None


def _estimate_ai_tokens(value: Any, output_reserve: int = 500) -> int:
    try:
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        encoded = str(value)
    return max(1, (len(encoded) + 3) // 4 + max(0, int(output_reserve)))


async def _run_routed_ai_review(snapshot: dict, requested: Optional[List[str]] = None,
                              operational: bool = False, exclude: Optional[List[str]] = None,
                              preferred_provider: Optional[str] = None) -> dict:
    """Route independent operational reviews to every eligible provider; market routing remains fallback-based."""
    configured = ai_provider_status()
    candidates = ai_provider_router.available_providers(configured)
    if operational:
        # Never send operational journals, account history or system internals to newly added providers.
        candidates = [name for name in candidates if name in ai_provider_router.PROVIDER_ORDER]
    if requested:
        requested_set = set(requested)
        candidates = [name for name in candidates if name in requested_set]
    excluded = set(exclude or [])
    candidates = [name for name in candidates if name not in excluded]
    attempts = {}
    remaining = list(candidates)
    estimated_tokens = _estimate_ai_tokens(snapshot, 500)
    while remaining:
        preferred = preferred_provider or ("zai" if operational else "gemini")
        provider = (preferred if preferred in remaining
                    and ai_provider_router.select_provider([preferred]) == preferred
                    else ai_provider_router.select_provider(remaining))
        if provider is None:
            break
        remaining.remove(provider)
        if not ai_provider_router.reserve_request(provider, estimated_tokens):
            attempts[provider] = {"provider": provider, "status": "quota_exhausted",
                                  "message": "Configured daily request/token budget is exhausted."}
            continue
        started = time.monotonic()
        try:
            result = await review_with_provider(
                provider, snapshot,
                system_prompt=provider_system_prompt(provider, operational=operational)
            )
        except Exception as exc:
            result = {"provider": provider, "configured": True, "status": "review_failed",
                      "error_type": type(exc).__name__,
                      "stack_signature": _exception_stack_signature(exc),
                      "execution": "advisory_only"}
        elapsed_ms = int((time.monotonic() - started) * 1000)
        status = result.get("status", "unknown") if isinstance(result, dict) else "invalid_response"
        http_status = result.get("http_status") if isinstance(result, dict) else None
        ai_provider_router.record_result(
            provider, status, http_status=http_status, latency_ms=elapsed_ms,
            usage=result.get("usage") if isinstance(result, dict) else None,
            estimated_tokens=estimated_tokens, reserved=True,
            retry_after_seconds=result.get("retry_after_seconds") if isinstance(result, dict) else None
        )
        attempts[provider] = result
        if status in {"ok", "reviewed"} and not operational:
            break
    return {"attempts": attempts, "selected_provider": next(
                (name for name, value in attempts.items()
                 if isinstance(value, dict) and value.get("status") in {"ok", "reviewed"}), None),
            "provider_router": ai_provider_router.status(),
            "fallback_exhausted": bool(candidates) and not any(
                isinstance(value, dict) and value.get("status") in {"ok", "reviewed"}
                for value in attempts.values())}


@app.get("/ai/supervisor/status")
def ai_supervisor_status(x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token)
    providers = ai_provider_status()
    local_state = local_ai_runtime.readiness_sync()
    providers["local"] = {"configured": bool(local_state.get("ready")),
                          "enabled": bool(local_state.get("enabled")),
                          "ready": bool(local_state.get("ready")),
                          "reason": local_state.get("reason"),
                          "model_configured": bool(local_state.get("model_configured", False)),
                          "memory_guard_passed": bool(local_state.get("memory_guard_passed", False)),
                          "internet_search_enabled": bool(local_state.get("internet_search_enabled")),
                           "internet_search_status": local_state.get("internet_search_status", "not_checked"),
                          "internet_search_provider": "DuckDuckGo",
                          "runtime": "llama.cpp", "location": "backend_server_only",
                          "probe_type": "health_only",
                          "inference_verified": False,
                          "model_weights_in_android_app": False}
    active_review_providers = {name: providers.get(name, {}) for name in ai_provider_router.available_providers(providers)
                               if name in ai_provider_router.PROVIDER_ORDER}
    return {"supervisor": ai_supervisor.status(),
            "gemini": providers.get("gemini", {}), "zai": providers.get("zai", {}),
            "providers": providers,
            "provider_roles": PROVIDER_ROLES,
            "provider_router": ai_provider_router.status(),
            "chat_providers": ({name: providers.get(name, {}) for name in ai_provider_router.available_providers(providers)
                                if name in ai_provider_router.PROVIDER_ORDER}
                               | ({"local": providers["local"]} if local_state.get("ready") else {})),
            "automatic_review": {
                "enabled": bool(local_state.get("ready")) or any(
                    item.get("configured", False) for item in active_review_providers.values()),
                "providers": active_review_providers,
                "interval_seconds": _ai_supervisor_interval_seconds(),
                "mode": "independent_all_eligible_providers_quota_aware",
                "coordination_mode": "local_primary_coordinator_with_quota_aware_external_advisory_fallback",
                "primary_provider": "local",
                "fallback_providers": ["gemini", "groq", "cloudflare", "zai", "freellmapi"],
                "coordination_scope": "backend_server_only",
                "settings_and_trade_changes_require_user_approval": True
            },
            "demo_history_sync": {
                "enabled": os.getenv("TSL_AI_DEMO_HISTORY_SYNC_ENABLED", "true").strip().lower() not in {"0", "false", "no", "off"},
                "demo_profile_configured": exness_profile_status().get("demo", {}).get("configured", False),
                "mode": "read_only_broker_history"
            },
            "role": "local_ai_primary_system_coordinator_with_approval_gates",
            "real_trading_enabled_by_ai": False}


@app.get("/ai/supervisor/strategy-family-performance")
def ai_supervisor_strategy_family_performance(
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token)
    return ai_supervisor.strategy_family_metrics()


def _demo_strategy_learning_status(evidence: dict[str, Any] | None = None) -> dict[str, Any]:
    """State plainly that Demo strategy weights have no closed-trade input yet.

    Closed Demo deals are retained as deferred evidence while broker cost semantics
    stay unverified, so the closed-trade table the strategy learner reads stays empty.
    Forward signal accuracy is used for Real only; reporting that changes no setting.
    """
    if evidence is None:
        evidence = ai_supervisor.strategy_family_metrics()
    rows = evidence.get("results", []) if isinstance(evidence, dict) else []
    closed_trades = sum(int(row.get("closed_demo_trades", 0) or 0)
                        for row in rows if isinstance(row, dict))
    try:
        import strategy_forward_monitor
        forward_samples = int(strategy_forward_monitor.performance_report(
            account_mode="demo").get("resolved_samples", 0) or 0)
    except Exception:
        forward_samples = 0
    blocked = closed_trades == 0
    return {
        "basis": "closed_cost_inclusive_demo_trades",
        "status": "blocked" if blocked else "collecting",
        "blocker": "broker_cost_sign_and_currency_semantics_unverified" if blocked else None,
        "closed_demo_trades": closed_trades,
        "minimum_closed_trades_per_strategy": 30,
        "minimum_observed_days": 7,
        "forward_signal_samples_available": forward_samples,
        "forward_signals_used_for_demo_strategy_weights": False,
        "note": ("Demo strategy weights need closed Demo deals with verified costs. Every closed "
                 "deal is currently kept as deferred evidence, so no closed-trade outcome has "
                 "reached the learner and no strategy weight can move until that is resolved."),
    }


def _research_optimizer_review_packet() -> dict[str, Any]:
    """Expose isolated optimizer findings to AI and approval review without trusting them as broker evidence."""
    bundle = research_evidence_store.latest_bundle(account_mode="demo")
    reports = bundle.get("reports", {}) if isinstance(bundle, dict) else {}
    envelope = reports.get("strategy_parameter_optimizer", {}) if isinstance(reports, dict) else {}
    optimizer_available = isinstance(envelope, dict) and envelope.get("status") == "available"
    if not isinstance(envelope, dict):
        envelope = {}
    summary = envelope.get("summary", {}) if optimizer_available else {}
    if not isinstance(summary, dict):
        summary = {}
    changes = summary.get("changes", [])
    if not isinstance(changes, list):
        changes = []
    strategy_candidates = []
    for row in changes[:6]:
        if not isinstance(row, dict):
            continue
        strategy_candidates.append({
            "strategy_key": str(row.get("strategy_key", ""))[:64],
            "status": str(row.get("status", "unknown"))[:64],
            "current_minimum_strength": row.get("current_minimum_strength"),
            "candidate_minimum_strength": row.get("candidate_minimum_strength"),
            "validation_samples": row.get("validation_samples"),
            "holdout_samples": row.get("holdout_samples"),
            "baseline_holdout_expectancy_bps": row.get("baseline_holdout_expectancy_bps"),
            "candidate_holdout_expectancy_bps": row.get("candidate_holdout_expectancy_bps"),
        })
    qualified = sum(1 for row in changes if isinstance(row, dict)
                    and row.get("status") == "candidate_passed_holdout_research_only")
    engine_envelope = reports.get("engine_weight_proposals", {}) if isinstance(reports, dict) else {}
    if not isinstance(engine_envelope, dict):
        engine_envelope = {}
    engine_summary = engine_envelope.get("summary", {})
    if not isinstance(engine_summary, dict):
        engine_summary = {}
    engine_groups = engine_summary.get("proposals", [])
    if not isinstance(engine_groups, list):
        engine_groups = []
    # Defense in depth: Demo history review must never receive Real cohorts,
    # even if an older or malformed stored bundle bypasses the store filter.
    engine_groups = [
        group for group in engine_groups if isinstance(group, dict)
        and isinstance(group.get("cohort"), dict)
        and group["cohort"].get("account_mode") == "demo"
    ]
    engine_cohort_count = len(engine_groups)
    compact_engine_groups = []
    for group in engine_groups[:4]:
        if not isinstance(group, dict):
            continue
        cohort = group.get("cohort", {}) if isinstance(group.get("cohort"), dict) else {}
        engine_candidates = group.get("candidates", [])
        compact_engine_groups.append({
            "account_mode": str(cohort.get("account_mode", "demo"))[:8],
            "symbol": str(cohort.get("symbol", ""))[:24],
            "timeframe": str(cohort.get("timeframe", ""))[:12],
            "horizon_candles": cohort.get("horizon_candles"),
            "candidates": [{
                "engine": str(row.get("engine", ""))[:48],
                "validation_samples": row.get("validation_samples"),
                "proposed_weight_multiplier": row.get("proposed_weight_multiplier"),
                "validation_directional_accuracy_pct": row.get("validation_directional_accuracy_pct"),
            } for row in engine_candidates[:8] if isinstance(row, dict)] if isinstance(engine_candidates, list) else [],
        })
    # The isolated research worker exports summaries, not a broker-verifiable attestation.
    # Therefore its output can inform AI review but can never independently authorize a setting change.
    return {
        "status": str(summary.get("status", "available" if optimizer_available else "not_provided"))[:64],
        "engine_weight_research": {
            "status": str(engine_summary.get("status", engine_envelope.get("status", "not_provided")))[:64],
            "cohort_count": engine_cohort_count,
            "groups": compact_engine_groups,
            "approval_eligible": False,
        },
        "generated_at_utc": str(bundle.get("generated_at_utc", ""))[:40],
        "candidate_count": len(changes),
        "holdout_passed_research_candidates": qualified,
        "account_mode": str(summary.get("account_mode", "unknown"))[:32],
        "data_provenance": str(summary.get("data_provenance", "unknown"))[:80],
        "cost_source": str(summary.get("cost_source", "unknown"))[:80],
        "round_trip_cost_bps": summary.get("round_trip_cost_bps"),
        "candidates": strategy_candidates,
        "approval_eligible": False,
        "block_reason": ("research_worker_summary_is_not_server_verified_exness_demo_cost_evidence"
                         if optimizer_available else "research_optimizer_report_not_available"),
        "production_settings_changed": False,
        "real_data_used": False,
        "orders_sent": False,
    }


@app.get("/ai/supervisor/optimization/proposals")
def ai_supervisor_demo_optimization_proposals(account_mode: str = "demo",
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Return account-scoped research proposals; Real trade outcomes remain blocked pending cost attribution."""
    _require_supervisor_admin(x_admin_token)
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, "account_mode must be demo or real")
    if account_mode == "real":
        import forecast_monitor
        from engine_weight_learning import suggest_engine_weights
        import strategy_forward_monitor
        with engine_config_store.account_scope("real"), strategy_config_store.account_scope("real"):
            strategy = strategy_config_store.get_config()
            engines = engine_config_store.get_config()
            forward = forecast_monitor.performance_report(limit=5000, minimum_samples=30, account_mode="real")
            proposed_engines, engine_suggestions = suggest_engine_weights(
                forward.get("records", []), engines, minimum_samples=30, account_mode="real")
            proposed_strategy, strategy_suggestions = strategy_forward_monitor.suggest_weights(
                account_mode="real", current_config=strategy, minimum_samples=30)
            strategy_forward_evidence = strategy_forward_monitor.performance_report(account_mode="real")
        return {"account_mode": "real", "current_config_revision": strategy["revision"],
                "current_engine_config_revision": engines["revision"],
                "suggestions": strategy_suggestions, "strategy_suggestions": strategy_suggestions,
                "engine_suggestions": engine_suggestions,
                "proposed_config": proposed_strategy,
                "proposed_engine_config": proposed_engines,
                "forward_forecast_samples": forward.get("metrics", {}).get("samples", 0),
                "forward_strategy_samples": strategy_forward_evidence.get("resolved_samples", 0),
                "qualified_comparable_engine_groups": sum(
                    1 for row in engine_suggestions if int(row.get("comparable_groups", 0) or 0) > 0),
                "forward_strategy_evidence": strategy_forward_evidence,
                "automatic_changes_applied": False, "user_approval_required": True,
                "real_trade_outcome_learning": False,
                "real_learning_blocker": "verified_net_pnl_and_strategy_attribution_required",
                "attribution_basis": "account_tagged_forward_forecast_and_strategy_signal_directional_accuracy_only"}
    evidence = ai_supervisor.strategy_family_metrics()
    current = strategy_config_store.get_config()
    proposed = {"global": current["global"], "strategies": current["strategies"]}
    suggestions = []
    for row in evidence["results"]:
        key = row["strategy_key"]
        current_weight = float(current["strategies"][key]["weight"])
        segments = row.get("by_instrument_timeframe", [])
        strong_segments = [item for item in segments if item.get("eligible_for_adjustment")]
        if row.get("eligible_for_adjustment") and strong_segments and row.get("expectancy_per_trade", 0) > 0:
            suggested_weight = min(2.0, round(current_weight + 0.1, 2))
            action = "suggest_small_weight_increase" if suggested_weight > current_weight else "hold_at_cap"
            reason = "cost-inclusive Demo evidence met minimum trade/day, expectancy, PF and win-rate gates"
        elif (row.get("closed_demo_trades", 0) >= 30 and row.get("observed_days", 0) >= 7
              and row.get("expectancy_per_trade", 0) < 0
              and (row.get("profit_factor") or 0) < 1.0):
            suggested_weight = max(0.5, round(current_weight - 0.1, 2))
            action = "suggest_small_weight_decrease" if suggested_weight < current_weight else "hold_at_floor"
            reason = "negative cost-inclusive Demo expectancy and profit factor below one"
        else:
            suggested_weight = current_weight
            action = "hold_insufficient_or_mixed_segment_evidence"
            reason = "no sufficiently strong per-instrument/timeframe evidence for a safe adjustment"
        proposed["strategies"][key]["weight"] = suggested_weight
        suggestions.append({"strategy_key": key, "current_weight": current_weight,
                            "suggested_weight": suggested_weight, "action": action,
                            "reason": reason, "qualified_segments": len(strong_segments),
                            "by_instrument_timeframe": segments})
    return {"account_mode": "demo", "current_config_revision": current["revision"],
            "suggestions": suggestions, "proposed_config": proposed,
            "strategy_learning": _demo_strategy_learning_status(evidence),
            "automatic_changes_applied": False, "user_approval_required": True,
            "real_trading_enabled": False,
            "attribution_basis": evidence["attribution_basis"]}


@app.post("/ai/supervisor/optimization/proposals")
def create_ai_learning_proposal(account_mode: str = "demo",
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Persist an account-scoped proposal; Real tuning uses isolated forward engine and strategy-signal evidence."""
    _require_supervisor_admin(x_admin_token)
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, "account_mode must be demo or real")
    if account_mode == "real":
        import forecast_monitor
        from engine_weight_learning import suggest_engine_weights
        import strategy_forward_monitor
        with engine_config_store.account_scope("real"), strategy_config_store.account_scope("real"):
            strategy = strategy_config_store.get_config()
            engines = engine_config_store.get_config()
            forward = forecast_monitor.performance_report(limit=5000, minimum_samples=30, account_mode="real")
            proposed_engines, engine_suggestions = suggest_engine_weights(
                forward.get("records", []), engines, minimum_samples=30, account_mode="real")
            proposed_strategy, strategy_suggestions = strategy_forward_monitor.suggest_weights(
                account_mode="real", current_config=strategy, minimum_samples=30)
            strategy_evidence = strategy_forward_monitor.performance_report(account_mode="real")
            evidence = {
                "account_mode": "real",
                "source": "real_account_tagged_forward_forecast_and_strategy_signal_accuracy",
                "strategy_learning_basis": "account_tagged_forward_signal_directional_accuracy",
                "strategy_suggestions": strategy_suggestions,
                "strategy_parameter_suggestions": [],
                "engine_suggestions": engine_suggestions,
                "forward_forecast_samples": forward.get("metrics", {}).get("samples", 0),
                "forward_strategy_samples": strategy_evidence.get("resolved_samples", 0),
                "forward_strategy_pending": strategy_evidence.get("pending_samples", 0),
                "qualified_comparable_engine_groups": sum(
                    1 for row in engine_suggestions if int(row.get("comparable_groups", 0) or 0) > 0),
                "real_data_used": True,
                "real_trade_outcomes_used": False,
                "real_learning_blocker": "verified_net_pnl_and_trade_strategy_attribution_required_for_trade_outcome_learning",
                "orders_sent": False,
            }
            qualified_engine = any(isinstance(row, dict) and str(row.get("action", "")).startswith("suggest_")
                                   for row in engine_suggestions)
            qualified_strategy = any(isinstance(row, dict) and str(row.get("action", "")).startswith("suggest_")
                                     for row in strategy_suggestions)
            if not (qualified_engine or qualified_strategy):
                return {"status": "not_eligible", "proposal_id": None, "account_mode": "real",
                        "reason": "insufficient_real_forward_forecast_or_strategy_signal_evidence",
                        "forward_forecast_samples": evidence["forward_forecast_samples"],
                        "forward_strategy_samples": evidence["forward_strategy_samples"],
                        "approval_available": False, "proposal_saved": False,
                        "automatic_changes_applied": False, "orders_sent": False}
            proposal = learning_approval_store.create_proposal(
                strategy_revision=strategy["revision"], engine_revision=engines["revision"],
                strategy_config=proposed_strategy, engine_config=proposed_engines,
                evidence=evidence, account_mode="real")
        ai_supervisor.record_event(
            event_id=f"learning-proposal-pending:{proposal['proposal_id']}",
            account_mode="real", event_type="ai_review",
            payload={"status": "pending", "component": "real_learning_approval",
                     "reason": "account_scoped_forward_forecast_and_strategy_signal_evidence",
                     "details": {"proposal_id": proposal["proposal_id"],
                                 "summary": "مقترح تحسين لحساب Real مبني على توقعاته وإشارات استراتيجياته المستقبلية فقط؛ لم تُستخدم أرباح أو خسائر صفقات غير متحققة."}})
        return {"proposal_id": proposal["proposal_id"], "status": "pending",
                "account_mode": "real", "evidence": evidence,
                "base_strategy_revision": strategy["revision"], "base_engine_revision": engines["revision"],
                "user_approval_required": True, "automatic_changes_applied": False,
                "orders_sent": False, "real_trading_enabled": False}
    strategy = strategy_config_store.get_config()
    engines = engine_config_store.get_config()
    review = ai_supervisor_demo_optimization_proposals(x_admin_token=x_admin_token)
    proposed_strategy = review["proposed_config"]
    strategy_parameter_suggestions = ai_supervisor.strategy_strength_parameter_suggestions(strategy)
    for suggestion in strategy_parameter_suggestions:
        if suggestion.get("action") == "suggest_minimum_strength_increase":
            proposed_strategy["strategies"][suggestion["strategy_key"]]["minimum_strength"] = suggestion["suggested_minimum_strength"]
    # Strategy weights use closed, cost-inclusive Demo deals. Engine weights use
    # only resolved forward forecasts, compared within identical symbol/timeframe/horizon.
    import forecast_monitor
    from engine_weight_learning import suggest_engine_weights
    forward_report = forecast_monitor.performance_report(limit=5000, minimum_samples=30, account_mode="demo")
    proposed_engines, engine_suggestions = suggest_engine_weights(
        forward_report.get("records", []), engines, minimum_samples=30, account_mode="demo")
    research_optimizer_packet = _research_optimizer_review_packet()
    strategy_learning = _demo_strategy_learning_status()
    evidence = {
        "account_mode": "demo",
        "research_optimizer": research_optimizer_packet,
        "strategy_learning": strategy_learning,
        "source": "closed_demo_cost_inclusive_outcomes_and_forward_forecasts",
        "strategy_suggestions": review["suggestions"],
        "strategy_parameter_suggestions": strategy_parameter_suggestions,
        "engine_suggestions": engine_suggestions,
        "forward_forecast_samples": forward_report.get("metrics", {}).get("samples", 0),
        "qualified_comparable_engine_groups": sum(
            1 for row in engine_suggestions if row.get("comparable_groups", 0) > 0),
        "real_data_used": False,
        "orders_sent": False,
    }
    # Do not create an approval button for a no-evidence/no-op proposal.
    # A user click is not a substitute for the minimum Demo evidence gates.
    qualified_strategy = any(
        isinstance(row, dict) and str(row.get("action", "")).startswith("suggest_")
        for row in evidence["strategy_suggestions"]
    )
    qualified_parameter = any(
        isinstance(row, dict) and row.get("action") == "suggest_minimum_strength_increase"
        for row in evidence["strategy_parameter_suggestions"]
    )
    qualified_engine = any(
        isinstance(row, dict) and str(row.get("action", "")).startswith("suggest_")
        for row in evidence["engine_suggestions"]
    )
    if not (qualified_strategy or qualified_parameter or qualified_engine):
        return {
            "status": "not_eligible", "proposal_id": None, "account_mode": "demo",
            "reason": "insufficient_demo_evidence",
            "closed_demo_samples": sum(
                int(row.get("closed_demo_trades", 0) or 0)
                for row in review["suggestions"] if isinstance(row, dict)
            ),
            "forward_forecast_samples": evidence["forward_forecast_samples"],
            "qualified_comparable_engine_groups": evidence["qualified_comparable_engine_groups"],
            "strategy_learning": strategy_learning,
            "approval_available": False, "proposal_saved": False,
            "automatic_changes_applied": False, "orders_sent": False,
            "real_trading_enabled": False,
        }
    proposal = learning_approval_store.create_proposal(
        strategy_revision=strategy["revision"], engine_revision=engines["revision"],
        strategy_config=proposed_strategy, engine_config=proposed_engines, evidence=evidence,
        account_mode="demo")
    ai_supervisor.record_event(
        event_id=f"learning-proposal-pending:{proposal['proposal_id']}",
        account_mode="demo", event_type="ai_review",
        payload={"status": "pending", "component": "demo_learning_approval",
                 "reason": "demo_evidence_proposal_created",
                 "details": {"proposal_id": proposal["proposal_id"],
                             "summary": "اقتراح تحسين جديد مبني على أدلة Demo؛ يحتاج موافقتك قبل حفظ أي إعدادات."}})
    return {
        "proposal_id": proposal["proposal_id"], "status": "pending",
        "account_mode": "demo", "evidence": evidence,
        "base_strategy_revision": strategy["revision"],
        "base_engine_revision": engines["revision"],
        "user_approval_required": True, "automatic_changes_applied": False,
        "orders_sent": False, "real_trading_enabled": False,
    }


@app.get("/ai/supervisor/optimization/proposals/pending")
def list_ai_learning_proposals(limit: int = 20, account_mode: str | None = None,
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token)
    return {"items": learning_approval_store.list_proposals(limit, account_mode),
            "execution": "approval_workflow_only", "real_trading_enabled": False}


class LearningProposalDecisionRequest(BaseModel):
    proposal_id: str = Field(min_length=32, max_length=32)
    confirm: bool
    note: str = Field(default="", max_length=240)


@app.post("/ai/supervisor/optimization/decision")
def decide_ai_learning_proposal(req: LearningProposalDecisionRequest,
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Apply only an explicitly approved, still-current Demo proposal; never sends orders."""
    _require_supervisor_admin(x_admin_token, allow_delegation=False)
    try:
        proposal = learning_approval_store.get_proposal(req.proposal_id)
        account_mode = proposal.get("account_mode", "demo")
        if account_mode not in {"demo", "real"}:
            raise HTTPException(status_code=409, detail="proposal_account_mode_invalid")
        if not req.confirm:
            rejected = learning_approval_store.decide(req.proposal_id, "rejected", req.note or "user_rejected")
            ai_supervisor.record_event(
                event_id=f"learning-proposal-rejected:{req.proposal_id}",
                account_mode=account_mode, event_type="ai_review",
                payload={"status": "rejected", "component": "demo_learning_approval",
                         "reason": "explicit_user_rejection",
                         "details": {"proposal_id": req.proposal_id,
                                     "summary": "تم رفض اقتراح التعلم؛ لم تتغير إعدادات المحركات أو الاستراتيجيات."}})
            return {"status": rejected["status"], "settings_changed": False,
                    "orders_sent": False, "real_trading_enabled": False}
        evidence = proposal.get("evidence", {})
        strategy_suggestions = evidence.get("strategy_suggestions", [])
        engine_suggestions = evidence.get("engine_suggestions", [])
        qualified_strategy = any(
            isinstance(row, dict) and str(row.get("action", "")).startswith("suggest_")
            for row in strategy_suggestions if isinstance(strategy_suggestions, list)
        )
        parameter_suggestions = evidence.get("strategy_parameter_suggestions", [])
        qualified_parameter = any(
            isinstance(row, dict) and row.get("action") == "suggest_minimum_strength_increase"
            for row in parameter_suggestions if isinstance(parameter_suggestions, list)
        )
        qualified_engine = any(
            isinstance(row, dict) and str(row.get("action", "")).startswith("suggest_")
            for row in engine_suggestions if isinstance(engine_suggestions, list)
        )
        if evidence.get("account_mode") != account_mode or evidence.get("real_data_used") is not (account_mode == "real"):
            raise HTTPException(status_code=409, detail="proposal_account_evidence_invalid")
        if account_mode == "real" and (qualified_strategy or qualified_parameter) and evidence.get("strategy_learning_basis") != "account_tagged_forward_signal_directional_accuracy":
            raise HTTPException(status_code=409, detail="real_strategy_learning_requires_account_tagged_forward_signal_evidence")
        if not (qualified_strategy or qualified_parameter or qualified_engine):
            raise HTTPException(status_code=409, detail="insufficient_account_evidence_approval_blocked")
        from contextlib import ExitStack
        with ExitStack() as stack:
            stack.enter_context(engine_config_store.account_scope(account_mode))
            stack.enter_context(strategy_config_store.account_scope(account_mode))
            strategy_now = strategy_config_store.get_config()
            engines_now = engine_config_store.get_config()
            if (strategy_now["revision"] != proposal["base_strategy_revision"]
                    or engines_now["revision"] != proposal["base_engine_revision"]):
                learning_approval_store.decide(req.proposal_id, "stale", "configuration_revision_changed")
                raise HTTPException(status_code=409, detail="proposal_stale_refresh_required")
            strategy_saved = False
            engine_saved = False
            try:
                if proposal["engine_config"] != {"global": engines_now["global"], "engines": engines_now["engines"]}:
                    engine_config_store.save_config(proposal["engine_config"],
                        expected_revision=engines_now["revision"], reason=f"approved_{account_mode}_learning_proposal")
                    engine_saved = True
                if proposal["strategy_config"] != {"global": strategy_now["global"], "strategies": strategy_now["strategies"]}:
                    strategy_config_store.save_config(proposal["strategy_config"],
                        expected_revision=strategy_now["revision"], reason=f"approved_{account_mode}_learning_proposal")
                    strategy_saved = True
            except Exception:
                if engine_saved:
                    latest = engine_config_store.get_config()
                    engine_config_store.rollback(engines_now["revision"], expected_revision=latest["revision"])
                if strategy_saved:
                    latest = strategy_config_store.get_config()
                    strategy_config_store.rollback(strategy_now["revision"], expected_revision=latest["revision"])
                raise
            strategy_revision = strategy_config_store.get_config()["revision"]
            engine_revision = engine_config_store.get_config()["revision"]
        approved = learning_approval_store.decide(req.proposal_id, "approved", req.note or "user_approved")
        ai_supervisor.record_event(
            event_id=f"learning-proposal-approved:{req.proposal_id}",
            account_mode=account_mode, event_type="ai_review",
            payload={"status": "approved", "component": f"{account_mode}_learning_approval",
                     "reason": "explicit_user_approval",
                     "details": {"proposal_id": req.proposal_id,
                                 "strategy_changed": strategy_saved,
                                 "engine_changed": engine_saved}})
        return {"status": approved["status"], "account_mode": account_mode,
                "settings_changed": strategy_saved or engine_saved,
                "strategy_revision": strategy_revision,
                "engine_revision": engine_revision,
                "orders_sent": False, "real_trading_enabled": False}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@app.post("/ai/supervisor/local-real-review")
async def ai_supervisor_local_real_review(
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Review Real reconciliation evidence separately; never use it for Demo learning."""
    _require_supervisor_admin(x_admin_token)
    if not exness_profile_status().get("real", {}).get("configured"):
        raise HTTPException(status_code=409, detail="real_profile_not_configured")
    try:
        client = ExnessReadOnlyClient.from_profile("real")
        account = client.read_account()
        if str(account.get("account_id", "")) != str(client.account_id):
            raise ValueError("Exness Real account identity did not match the saved profile")
        report = real_history_sync.evidence_report(client.account_id)
    except (ExnessConfigError, ExnessAPIError, ValueError) as exc:
        _raise_exness_api_http_error(exc)
    state = await local_ai_runtime.readiness()
    if not state.get("ready"):
        raise HTTPException(status_code=503, detail={
            "code": "local_ai_not_ready",
            "reason": state.get("reason", "local_ai_unavailable"),
            "settings_changed": False, "orders_sent": False,
        })
    packet = {
        "account_mode": "real",
        "deal_type_counts": report.get("deal_type_counts", {}),
        "position_lifecycle_summary": report.get("position_lifecycle_summary", {}),
        "close_cost_completeness_gaps": report.get("close_cost_completeness_gaps", {}),
        "order_deal_linkage": report.get("order_deal_linkage", {}),
        "gross_profit_is_not_net_pnl": True,
        "net_pnl_learning_enabled": False,
        "real_data_used_for_demo_learning": False,
        "raw_identifiers_or_credentials_included": False,
    }
    result = await local_ai_runtime.chat([{"role": "user", "content": (
        "راجع أدلة حساب Real وحده مراجعة مصالحة وتشغيل منفصلة عن Demo. "
        "حدد المراكز المغلقة المطابقة، فجوات الربط والتكاليف، وما يمنع حساب صافي الربح أو التعلم. "
        "يمكنك البحث بالإنترنت عن تعريفات أخطاء Exness العامة باستخدام المصطلحات التقنية فقط. "
        "لا تعتبر الربح الإجمالي صافيًا، ولا تنشئ أوزانًا أو تغييرات إعدادات، ولا تنفذ أوامر. "
        "بيانات Real المجمعة والمنزوعة للمعرّفات: "
        + json.dumps(packet, ensure_ascii=False, separators=(",", ":"), allow_nan=False)[:5000]
    )}], max_tokens=320)
    summary = str(result.get("reply", "")).strip()[:1100]
    event_id = f"local-ai-real-review:{time.time_ns()}"
    if summary:
        ai_supervisor.record_event(
            event_id=event_id, account_mode="real", event_type="ai_review",
            payload={"status": "reviewed", "component": "local_ai_real_reconciliation_review",
                     "reason": "separate_real_account_evidence_review",
                     "details": {"summary": summary, "net_pnl_learning_enabled": False,
                                 "demo_data_used": False, "orders_sent": False,
                                 "settings_changed": False}},
        )
    return {"status": "reviewed" if summary else "empty_review", "event_id": event_id if summary else None,
            "account_mode": "real", "reply": summary, "provider": "local",
            "net_pnl_learning_enabled": False, "demo_data_used": False,
            "orders_sent": False, "settings_changed": False}


@app.post("/ai/supervisor/project-review")
async def ai_supervisor_project_review(
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Run a local-AI, read-only review of the backend-observable project control plane."""
    _require_supervisor_admin(x_admin_token)
    state = await local_ai_runtime.readiness()
    if not state.get("ready"):
        raise HTTPException(status_code=503, detail={
            "code": "local_ai_not_ready",
            "reason": state.get("reason", "local_ai_unavailable"),
            "source_code_changed": False, "settings_changed": False, "orders_sent": False,
        })
    result = await local_ai_runtime.chat([{"role": "user", "content": (
        "نفّذ مراجعة شاملة للمشروع باستخدام get_project_control_plane أولًا. "
        "راجع حالة Backend وLocal AI والاتصال الخارجي والمحركات والاستراتيجيات ومؤشرات Demo ونشاط Real ومزودي AI والأخطاء. "
        "افصل ما تم رصده فعليًا عما لا يمكن للخادم رؤيته: لا تدّع فحص شاشة Android أو APK أو حساب Exness إذا لم يظهر دليل. "
        "رتّب أهم المخاطر والعوائق والإجراءات التالية، واذكر لكل نقطة الدليل ودرجة اليقين. "
        "لا تعدّل كودًا أو إعدادات أو أوزانًا أو حسابات، ولا تنفذ أوامر أو صفقات. أجب بالعربية وباختصار منظم."
    )}], max_tokens=420)
    summary = str(result.get("reply", "")).strip()[:1800]
    event_id = f"local-ai-project-review:{time.time_ns()}"
    if summary:
        ai_supervisor.record_event(
            event_id=event_id, account_mode="system", event_type="ai_review",
            payload={"status": "reviewed", "component": "local_ai_project_control_plane_review",
                     "reason": "user_requested_project_wide_review",
                     "details": {"summary": summary, "source_code_changed": False,
                                 "settings_changed": False, "orders_sent": False,
                                 "android_runtime_observed": False}},
        )
    return {"status": "reviewed" if summary else "empty_review",
            "event_id": event_id if summary else None, "reply": summary,
            "provider": "local", "read_only": True,
            "source_code_changed": False, "settings_changed": False,
            "orders_sent": False, "android_runtime_observed": False}


@app.post("/ai/supervisor/diagnose-errors")
async def ai_supervisor_diagnose_errors(
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Build deterministic diagnostics from sanitized server events; no model guesses."""
    _require_supervisor_admin(x_admin_token)

    # Use only recorded facts. This endpoint remains available if the local model
    # is offline and cannot invent causes or claim that a repair was completed.
    journal = ai_supervisor.recent_events(limit=100)
    source_events = []
    for event in journal:
        event_type = str(event.get("event_type", event.get("type", "")))
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        # Skip prior diagnostic summaries; include normalized 5xx events as first-class sources.
        if payload.get("component") == "local_ai_error_diagnostics":
            continue
        if event_type not in {"exception", "risk_gate", "ai_review", "server_5xx", "http_error", "http-error", "server_error"}:
            continue
        source_events.append({
            "event_id": event.get("event_id"),
            "account_mode": event.get("account_mode"),
            "event_type": event.get("event_type"),
            "occurred_at": event.get("occurred_at"),
            "payload": payload,
        })
        if len(source_events) >= 12:
            break

    if not source_events:
        return {"status": "no_recent_errors", "event_id": None,
                "reply": "لا توجد أخطاء أو بوابات مخاطر حديثة مسجلة في سجل الخادم.",
                "source_events": [], "provider": "local",
                "orders_sent": False, "settings_changed": False,
                "can_execute_orders": False, "can_change_settings": False}

    # Produce deterministic, evidence-bound diagnostics. The local LLM previously
    # returned generic or contradictory claims despite the explicit evidence prompt.
    diagnoses = []
    for event in source_events:
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        details = payload.get("details") if isinstance(payload.get("details"), dict) else {}
        reason = str(payload.get("reason", ""))
        evidence = payload.get("evidence") if isinstance(payload.get("evidence"), dict) else {}
        status = payload.get("http_status", details.get("http_status", evidence.get("http_status")))
        event_kind = str(event.get("event_type", event.get("type", "")))
        if (event_kind == "server_5xx" or reason == "server_returned_http_5xx"
                or (isinstance(status, int) and status >= 500)):
            diagnoses.append({
                "event_id": event.get("event_id"),
                "type": "server_5xx",
                "message": "الخادم أعاد خطأ HTTP 5xx. السبب الجذري غير محسوم من سجل التنبيه وحده.",
                "evidence": {
                    "method": payload.get("request_method", evidence.get("method")),
                    "path": payload.get("request_path", evidence.get("path")),
                    "http_status": status,
                    "error_type": payload.get("error_type", evidence.get("error_type")),
                    "stack_signature": payload.get("stack_signature", evidence.get("stack_signature")),
                },
                "next_step": "مطابقة المسار وبصمة الاستدعاء مع سجل تشغيل Blitz في نفس وقت الحدث؛ لا يمكن الجزم بالإصلاح قبل ذلك.",
            })
        elif "rate_limited" in reason or "HTTP 429" in reason:
            match = re.search(r"(?:retry_in_|retry_after_seconds=)(\d+)", reason)
            retry = int(match.group(1)) if match else details.get("retry_after_seconds")
            diagnoses.append({
                "event_id": event.get("event_id"),
                "type": "exness_rate_limit",
                "message": "Exness فرضت حدًا مؤقتًا على طلبات بيانات السوق؛ هذا ليس إشارة تداول ولا خطأ محرك.",
                "evidence": {"instrument": payload.get("instrument"),
                             "timeframe": payload.get("timeframe"),
                             "retry_after_seconds": retry},
                "next_step": "احترام مهلة الانتظار ثم استئناف طلبات السوق تدريجيًا.",
            })
        elif event.get("event_type") == "ai_review" and (
                payload.get("status") == "unavailable" or details.get("status") == "unavailable"):
            diagnoses.append({
                "event_id": event.get("event_id"),
                "type": "ai_provider_unavailable",
                "message": "مراجعة مزود الذكاء الاصطناعي لم تكتمل؛ لا توجد نتيجة تحليل صالحة لهذا الحدث.",
                "evidence": {"component": payload.get("component"),
                             "error_type": details.get("error_type", payload.get("error_type")),
                             "http_status": details.get("http_status", payload.get("http_status")),
                             "retry_after_seconds": details.get("retry_after_seconds")},
                "next_step": "فحص حالة المزود والحصة والمهلة؛ لا تُعرض مراجعة غير مكتملة كتشخيص.",
            })
        else:
            diagnoses.append({
                "event_id": event.get("event_id"),
                "type": str(event.get("event_type", "unknown")),
                "message": "الحدث مسجل، لكن البيانات المتاحة لا تثبت سببًا جذريًا.",
                "evidence": {"component": payload.get("component"),
                             "reason": reason, "status": payload.get("status"),
                             "error_type": payload.get("error_type")},
                "next_step": "جمع سجل الخادم المرتبط بالحدث قبل اقتراح إصلاح.",
            })
    if source_events and not diagnoses:
        diagnoses.append({
            "event_id": source_events[0].get("event_id"),
            "type": "unclassified_source_event",
            "message": "تم العثور على أحداث مصدرية، لكن بنيتها لا تحتوي حقول تشخيص قابلة للتصنيف.",
            "evidence": {"source_event_count": len(source_events)},
            "next_step": "فحص مخطط الحدث المسجل وتوحيد حقول payload قبل تحديد السبب الجذري.",
        })
    summary = json.dumps(diagnoses[:12], ensure_ascii=False, separators=(",", ":"))[:1400]
    diagnosis_event_id = f"local-ai-error-diagnosis:{time.time_ns()}"
    ai_supervisor.record_event(
        event_id=diagnosis_event_id,
        account_mode="system", event_type="ai_review",
        payload={
            "status": "evidence_diagnosis",
            "component": "local_ai_error_diagnostics",
            "reason": "deterministic_source_event_diagnosis",
            "details": {
                "summary": summary,
                "diagnoses": diagnoses[:12],
                "source_event_ids": [item["event_id"] for item in source_events],
                "orders_sent": False, "settings_changed": False,
                "internet_search_status": "not_used",
            },
        },
    )
    return {"status": "diagnosed", "event_id": diagnosis_event_id,
            "reply": summary, "diagnoses": diagnoses[:12],
            "source_events": source_events, "provider": "server_rules",
            "orders_sent": False, "settings_changed": False,
            "can_execute_orders": False, "can_change_settings": False}


@app.post("/ai/supervisor/local-demo-review")
async def ai_supervisor_local_demo_review(
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Use the server-local model to review Demo-only strategy evidence; never mutate config."""
    _require_supervisor_admin(x_admin_token)
    state = await local_ai_runtime.readiness()
    if not state.get("ready"):
        raise HTTPException(status_code=503, detail={
            "code": "local_ai_not_ready",
            "reason": state.get("reason", "local_ai_unavailable"),
            "settings_changed": False, "orders_sent": False,
        })
    evidence = ai_supervisor.strategy_family_metrics()
    current = strategy_config_store.get_config()
    deterministic_review = ai_supervisor_demo_optimization_proposals(x_admin_token=x_admin_token)
    deterministic_suggestions = [
        {key: item.get(key) for key in (
            "strategy_key", "current_weight", "suggested_weight", "action",
            "reason", "qualified_segments"
        )}
        for item in deterministic_review.get("suggestions", [])
    ]
    engines = engine_config_store.get_config()
    provider_snapshot = ai_provider_status()
    provider_snapshot["local"] = {
        "configured": bool(state.get("enabled")),
        "ready": bool(state.get("ready")),
        "runtime": "llama.cpp",
        "location": "backend_server_only",
    }
    # Build a compact, sanitized evidence packet; no broker IDs, credentials, or Real outcomes.
    packet = {
        "account_mode": "demo",
        "strategy_performance": evidence,
        "deterministic_demo_suggestions": deterministic_suggestions,
        "engine_configuration": {
            "revision": engines["revision"],
            "global": engines["global"],
            "engines": {
                key: {"enabled": value.get("enabled"), "weight": value.get("weight"),
                      "timeframes": value.get("timeframes", [])}
                for key, value in engines["engines"].items()
            },
        },
        "ai_provider_health": {
            key: {"configured": value.get("configured", False),
                  "ready": value.get("ready", value.get("configured", False)),
                  "model": value.get("model"),
                  "metrics": value.get("metrics", {})}
            for key, value in provider_snapshot.items() if isinstance(value, dict)
        },
        "current_strategy_config": {
            "revision": current["revision"],
            "global": current["global"],
            "strategies": {
                key: {"enabled": value.get("enabled"), "weight": value.get("weight"),
                      "minimum_strength": value.get("minimum_strength")}
                for key, value in current["strategies"].items()
            },
        },
        "policy": {
            "only_closed_demo_trades_with_verified_execution_costs": True,
            "real_data_excluded": True,
            "strategy_attribution_is_not_causal_proof": True,
            "minimum_evidence_gate": "30 closed trades over at least 7 days, positive expectancy, PF >= 1.2 and win rate >= 52%",
            "no_automatic_config_changes": True,
            "no_orders_or_real_trading_permissions": True,
        },
    }
    prompt = (
        "أنت العقل المحلي المشرف على Trade Signal Lab. حلل بيانات Demo المرفقة فقط، "
        "واستخدم أدوات القراءة المتاحة للتحقق من إعدادات الاستراتيجيات وملخص Demo والمحركات ومزودي AI. "
        "راجع الاستراتيجيات الست والمحركات الثمانية وحالة مزودي AI كلًّا على حدة، واذكر لكل استراتيجية: الحالة (زيادة وزن صغيرة/خفض وزن صغير/تثبيت/بيانات غير كافية)، "
        "الدليل الرقمي، الأسواق والأطر التي يظهر فيها الدليل، والمخاطر أو فجوات العينة. "
        "لا تستنتج السببية من مطابقة الإشارة، ولا تخترع نتائج أو تكاليف. "
        "لا تقترح تغييرًا إذا لم تجتز العينة بوابة 30 صفقة و7 أيام وExpectancy موجب وPF لا يقل عن 1.2 وWin rate لا يقل عن 52%. "
        "قارن اقتراحات القواعد الحسابية مع رأيك، وبيّن أي اختلاف دون تجاوزها. "
        "أخرج ملخصًا عربيًا موجزًا بعناوين واضحة. "
        "هذه مراجعة استشارية فقط: ممنوع تعديل أي إعداد أو وزن، ممنوع تنفيذ أوامر، وممنوع تفعيل Real. "
        "بيانات Demo المجمعة: " + json.dumps(packet, ensure_ascii=False, separators=(",", ":"), allow_nan=False)[:10000]
    )
    try:
        result = await local_ai_runtime.chat([{"role": "user", "content": prompt}], max_tokens=420)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=503, detail={"code": str(exc)[:100], "settings_changed": False}) from None
    except httpx.HTTPError:
        raise HTTPException(status_code=503, detail={"code": "local_ai_server_unavailable", "settings_changed": False}) from None
    summary = str(result.get("reply", "")).strip()[:2400]
    if summary:
        ai_supervisor.record_event(
            event_id=f"local-demo-strategy-review:{time.time_ns()}",
            account_mode="system", event_type="ai_review",
            payload={"status": "reviewed", "component": "local_ai_demo_strategy_advisor",
                     "reason": "demo_only_strategy_evidence_review",
                     "details": {"summary": summary[:900], "strategy_revision": current["revision"]}}
        )
    return {
        "status": "reviewed", "provider": "local", "model": result.get("model"),
        "summary": summary, "account_mode": "demo",
        "strategy_performance": evidence,
        "current_config_revision": current["revision"],
        "automatic_changes_applied": False, "user_approval_required": True,
        "orders_sent": False, "real_trading_enabled": False,
        "advisory_only": True, "tool_permissions": "read_only",
    }


@app.get("/ai/supervisor/events")
def ai_supervisor_events(account_mode: Optional[str] = None, limit: int = 50,
                         x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token)
    try:
        items = ai_supervisor.recent_events(account_mode, limit)
        return {"items": items, "count": len(items)}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@app.post("/ai/supervisor/events")
def ai_supervisor_record_event(req: SupervisorEventRequest,
                               x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token)
    try:
        inserted = ai_supervisor.record_event(
            req.event_id, req.account_mode, req.event_type, req.payload, req.occurred_at
        )
        return {"recorded": inserted, "duplicate": not inserted,
                "account_mode": req.account_mode, "event_type": req.event_type}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@app.get("/ai/supervisor/strategies")
def ai_supervisor_strategies(x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token)
    return {"items": ai_supervisor.list_strategies(),
            "learning_policy": "Demo-only, closed outcomes with execution costs included",
            "automatic_promotion": False}


@app.post("/ai/supervisor/review")
async def ai_supervisor_review(x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token)
    configured = ai_provider_status()
    provider_names = [name for name in ai_provider_router.available_providers(configured)
                      if name in ai_provider_router.PROVIDER_ORDER]
    if not provider_names:
        return {"status": "skipped_no_eligible_provider", "execution": "advisory_only",
                "provider_router": ai_provider_router.status(),
                "can_execute_orders": False, "can_change_settings": False,
                "can_enable_real_trading": False}
    snapshot = {
        "journal": ai_supervisor.status(),
        "strategies": ai_supervisor.list_strategies(),
        "recent_system_events": ai_supervisor.recent_events("system", 30),
        "recent_demo_events": ai_supervisor.recent_events("demo", 30),
        # Real-account event details remain visible only in the authenticated app
        # and are never forwarded to external AI review providers.
        "real_account_event_details_shared": False,
        "providers": configured
    }
    routed = await _run_routed_ai_review(snapshot, operational=True, preferred_provider="zai")
    results = dict(routed["attempts"])
    for provider, result in results.items():
        try:
            review = result.get("review", {}) if isinstance(result, dict) else {}
            ai_supervisor.record_event(
                event_id=f"ai-supervisor-review:{provider}:{time.time_ns()}",
                account_mode="system", event_type="ai_review",
                payload={"status": result.get("status", "unknown"),
                         "component": f"{provider}_supervisor",
                         "reason": review.get("severity", review.get("risk_level", "unavailable"))}
            )
        except Exception as exc:
            logging.warning("AI supervisor %s review journal write failed: %s", provider, type(exc).__name__)
    results.update({"selected_provider": routed["selected_provider"],
                    "provider_router": routed["provider_router"],
                    "fallback_exhausted": routed["fallback_exhausted"],
                    "execution": "advisory_only", "can_execute_orders": False,
                    "can_change_settings": False, "can_enable_real_trading": False})
    return results


async def _run_routed_ai_chat(messages: list[dict[str, str]],
                              requested_provider: str = "auto") -> dict:
    """Route chat through configured primary providers with atomic quota reservations and fallback."""
    configured = ai_provider_status()
    candidates = [name for name in ai_provider_router.available_providers(configured)
                  if name in ai_provider_router.PROVIDER_ORDER]
    if requested_provider != "auto":
        candidates = [name for name in candidates if name == requested_provider]
    remaining = list(candidates)
    estimated_tokens = _estimate_ai_tokens(messages, 1100)
    attempts = {}
    while remaining:
        provider = ai_provider_router.select_provider(remaining)
        if provider is None:
            break
        remaining.remove(provider)
        if not ai_provider_router.reserve_request(provider, estimated_tokens):
            attempts[provider] = {"provider": provider, "status": "quota_exhausted"}
            continue
        started = time.monotonic()
        try:
            result = await chat_with_provider(provider, messages)
        except Exception as exc:
            result = {"provider": provider, "status": "review_failed",
                      "error_type": type(exc).__name__}
        status = result.get("status", "unknown") if isinstance(result, dict) else "invalid_response"
        ai_provider_router.record_result(
            provider, status,
            http_status=result.get("http_status") if isinstance(result, dict) else None,
            latency_ms=int((time.monotonic() - started) * 1000),
            usage=result.get("usage") if isinstance(result, dict) else None,
            estimated_tokens=estimated_tokens, reserved=True,
            retry_after_seconds=result.get("retry_after_seconds") if isinstance(result, dict) else None
        )
        attempts[provider] = result
        if status == "ok" and isinstance(result, dict) and result.get("reply"):
            return {"selected_provider": provider, "result": result,
                    "attempted_providers": list(attempts),
                    "fallback_exhausted": False,
                    "provider_router": ai_provider_router.status(),
                    "candidates": candidates,
                    "attempts": attempts}
    return {"selected_provider": None, "result": None,
            "attempted_providers": list(attempts),
            "fallback_exhausted": bool(candidates),
            "provider_router": ai_provider_router.status(),
            "candidates": candidates,
            "attempts": attempts}


@app.get("/ai/local/status")
async def local_ai_status(x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Report server-local inference readiness; never expose model path or secrets."""
    _require_supervisor_admin(x_admin_token)
    result = await local_ai_runtime.readiness()
    result.pop("endpoint", None)
    result.pop("memory", None)
    return result


@app.post("/ai/local/chat")
async def local_ai_chat(req: AIChatRequest,
                        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Use only the loopback-hosted server model; advisory with no trading permissions."""
    _require_supervisor_admin(x_admin_token)
    messages = compact_chat_messages([{"role": item.role, "content": item.content}
                                      for item in req.messages])
    try:
        result = await local_ai_runtime.chat(messages)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from None
    except httpx.HTTPError:
        raise HTTPException(503, "local_ai_server_unavailable") from None
    return result


@app.post("/ai/chat")
async def ai_chat_endpoint(req: AIChatRequest,
                           x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Authenticated conversational AI. Advisory only; no tools or trading permissions."""
    _require_supervisor_admin(x_admin_token)
    messages = compact_chat_messages([{"role": item.role, "content": item.content} for item in req.messages])
    if req.provider == "local":
        try:
            return await local_ai_runtime.chat(messages)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from None
        except httpx.HTTPError:
            raise HTTPException(503, "local_ai_server_unavailable") from None
    routed = await _run_routed_ai_chat(messages, req.provider)
    result = routed.get("result")
    if not result and req.provider == "auto":
        # Use the server-local model only as a guarded fallback when remote routing fails.
        try:
            local_state = await local_ai_runtime.readiness()
            if local_state.get("ready"):
                local_result = await local_ai_runtime.chat(messages)
                local_result["attempted_providers"] = routed.get("attempted_providers", [])
                local_result["fallback_exhausted"] = routed.get("fallback_exhausted", False)
                local_result["fallback_reason"] = "remote_provider_unavailable"
                return local_result
        except (ValueError, RuntimeError, httpx.HTTPError):
            pass
    if not result:
        if req.provider != "auto" and not ai_provider_router.provider_api_allowed(req.provider):
            raise HTTPException(503, "This AI provider is blocked until its billing and data-handling policy is explicitly confirmed in Blitz Environment.")
        if not routed.get("candidates"):
            raise HTTPException(503, "No configured and policy-approved chat provider is currently available.")
        raise HTTPException(429, "All eligible chat providers are cooling down or have exhausted their configured daily request/token budgets.")
    return {"provider": result["provider"], "model": result.get("model"),
            "reply": result["reply"], "usage": result.get("usage", {}),
            "attempted_providers": routed["attempted_providers"],
            "fallback_exhausted": routed["fallback_exhausted"],
            "provider_router": routed["provider_router"],
            "advisory_only": True, "can_execute_orders": False,
            "can_change_settings": False, "can_enable_real_trading": False}


@app.get("/ai/providers")
def ai_providers_endpoint():
    """Show optional AI providers and persistent routing telemetry without exposing API keys."""
    providers = ai_provider_status()
    local_state = local_ai_runtime.readiness_sync()
    providers["local"] = {"configured": bool(local_state.get("ready")),
                          "enabled": bool(local_state.get("enabled")),
                          "ready": bool(local_state.get("ready")),
                          "reason": local_state.get("reason"),
                          "model_configured": bool(local_state.get("model_configured", False)),
                          "memory_guard_passed": bool(local_state.get("memory_guard_passed", False)),
                          "internet_search_enabled": bool(local_state.get("internet_search_enabled")),
                           "internet_search_status": local_state.get("internet_search_status", "not_checked"),
                          "internet_search_provider": "DuckDuckGo",
                          "runtime": "llama.cpp", "location": "backend_server_only",
                          "model_weights_in_android_app": False}
    confirmed_free_tier = [name for name in ai_provider_router.PROVIDER_ORDER
                           if ai_provider_router.provider_api_allowed(name)]
    eligible = ai_provider_router.available_providers(providers)
    if local_state.get("ready"):
        eligible = ["local"] + eligible
    return {"providers": providers,
            "provider_roles": PROVIDER_ROLES,
            "provider_router": ai_provider_router.status(),
            "free_tier_policy": {
                "confirmed_providers": confirmed_free_tier,
                "eligible_providers": eligible,
                "paid_usage_allowed_by_default": False
            },
            "provider_usage_policy": {
                "confirmed_free_tier_providers": confirmed_free_tier,
                "eligible_providers": ai_provider_router.available_providers(providers),
                "paid_usage_allowed_by_default": False
            },
            "role": "independent_advisory_review_only",
            "keys_location": "backend/.env", "keys_exposed": False,
            "configuration_available": _admin_token_configured(),
            "note": "AI reviews are advisory only and cannot create, modify, or override a trading signal."}


@app.post("/ai/test/local")
async def ai_local_test_endpoint(
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Run one tiny authenticated llama.cpp generation; health checks alone are not inference proof."""
    _require_supervisor_admin(x_admin_token)
    state = local_ai_runtime.status()
    if not state.get("enabled") or not state.get("model_configured") or not state.get("memory_guard_passed"):
        return {"provider": "local", "connected": False, "inference_verified": False,
                "status": "preflight_blocked", "reason": state.get("reason") or "local_ai_preflight_blocked"}
    try:
        result = await asyncio.wait_for(
            local_ai_runtime.chat(
                [{"role": "user", "content": "Reply with the exact text LOCAL_AI_OK and nothing else."}],
                max_tokens=32,
            ),
            timeout=55.0,
        )
        reply = result.get("reply") if isinstance(result, dict) else None
        if not isinstance(reply, str) or not reply.strip():
            return {"provider": "local", "connected": False, "inference_verified": False,
                    "status": "empty_generation"}
        return {"provider": "local", "connected": True, "inference_verified": True,
                "status": "generation_succeeded", "runtime": "llama.cpp",
                "model": result.get("model"), "reply_received": True,
                "advisory_only": True, "can_execute_orders": False}
    except asyncio.TimeoutError:
        return {"provider": "local", "connected": False, "inference_verified": False,
                "status": "generation_timeout"}
    except RuntimeError as exc:
        reason = str(exc)
        allowed_reasons = {
            "local_ai_disabled", "local_ai_model_file_missing",
            "local_ai_memory_guard_blocked", "local_ai_busy_engine_batch",
            "local_ai_empty_response",
        }
        return {"provider": "local", "connected": False, "inference_verified": False,
                "status": "generation_failed",
                "reason": reason if reason in allowed_reasons else "local_ai_generation_failed"}
    except Exception as exc:
        return {"provider": "local", "connected": False, "inference_verified": False,
                "status": "generation_failed", "reason": type(exc).__name__}


@app.post("/ai/configure")
async def ai_configure_endpoint(request: Request, x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Configure a provider from the mobile app; requires a server-side admin token.
    Parse the secret manually so validation errors never echo an API key back to the client.
    """
    if not _admin_token_configured():
        raise HTTPException(503, "In-app key setup is disabled. Set TSL_ADMIN_TOKEN (or keep APP_CONFIG_TOKEN during client migration) in backend secrets.")
    if not _admin_authorized(x_admin_token, allow_delegation=False):
        raise HTTPException(403, "Invalid app configuration token")
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(400, "Invalid configuration request")
    provider = payload.get("provider") if isinstance(payload, dict) else None
    api_key = payload.get("api_key") if isinstance(payload, dict) else None
    if provider not in {"gemini", "zai"} or not isinstance(api_key, str):
        raise HTTPException(422, "In-app key setup supports Gemini and Z.AI only; configure GroqCloud and Cloudflare in Blitz Environment")
    if not 20 <= len(api_key) <= 512 or api_key != api_key.strip() or any(ch.isspace() for ch in api_key):
        raise HTTPException(422, "API key format is invalid; the submitted value is not echoed for safety")
    model = payload.get("model")
    if model is None:
        model = {"gemini": "gemini-3.8-flash", "zai": "glm-4.7-flash"}[provider]
    if not isinstance(model, str) or not 1 <= len(model) <= 100 or not re.fullmatch(r"[A-Za-z0-9._:/-]+", model):
        raise HTTPException(422, "Model identifier format is invalid")
    try:
        _persist_provider_key(provider, api_key, model)
    except OSError:
        raise HTTPException(500, "Could not securely save provider key on the backend")
    return {"provider": provider, "configured": True, "saved": True, "model": model,
            "key_returned": False, "storage": "backend/.env", "restart_required": False}


@app.post("/ai/test")
async def ai_test_endpoint(req: AIProviderTestRequest):
    """Perform a real minimal provider request, independent of market data."""
    if not ai_provider_router.provider_api_allowed(req.provider):
        raise HTTPException(503, "AI provider testing is blocked until its billing and data-handling policy is explicitly confirmed in Blitz Environment.")
    probe = {"symbol": "CONNECTION_TEST", "timeframe": "1m", "mode": "test",
             "engine_direction": "WAIT", "engine_score": 0, "quality": "test",
             "regime": "unknown", "indicators": {}, "risk_notes": ["Connectivity test only"],
             "data_source": "synthetic_test", "is_live_data": False}
    estimated_tokens = _estimate_ai_tokens(probe, 500)
    if not ai_provider_router.reserve_request(req.provider, estimated_tokens):
        return {"provider": req.provider, "connected": False, "status": "quota_exhausted",
                "message": "Configured daily AI request/token budget is exhausted."}
    started = time.monotonic()
    try:
        result = await review_with_provider(req.provider, probe)
    except Exception as exc:
        ai_provider_router.record_result(req.provider, "review_failed",
                                         latency_ms=int((time.monotonic() - started) * 1000),
                                         estimated_tokens=estimated_tokens, reserved=True)
        return {"provider": req.provider, "connected": False, "status": "connection_failed",
                "message": "Provider request failed. Check key, model, quota and server network."}
    ai_provider_router.record_result(
        req.provider, result.get("status", "unknown"), http_status=result.get("http_status"),
        latency_ms=int((time.monotonic() - started) * 1000), usage=result.get("usage"),
        estimated_tokens=estimated_tokens, reserved=True,
        retry_after_seconds=result.get("retry_after_seconds")
    )
    connected = result.get("status") == "ok"
    return {"provider": req.provider, "connected": connected, "status": result.get("status"),
            "model": result.get("model"), "http_status": result.get("http_status"),
            "message": "Live API request succeeded." if connected else "Provider is not ready; check configuration and quota."}


@app.post("/ai/review")
async def ai_review_endpoint(req: AIReviewRequest):
    """Run the deterministic engine, then optionally ask selected LLMs to review a compact snapshot.
    Only indicator summaries are sent; raw OHLC candles and personal data are not transmitted.
    """
    result=analyze(req.analysis)
    iv=result.indicator_values
    snapshot={"symbol":result.symbol,"timeframe":result.timeframe,"mode":result.mode,
              "engine_direction":result.direction,"engine_score":result.score,
              "quality":result.quality,"regime":result.regime,
              "indicators":{k:v for k,v in iv.items() if isinstance(v,(str,int,float,bool)) or v is None},
              "risk_notes":result.risk_notes[:8],"data_source":result.data_source,
              "is_live_data":result.is_live_data}
    expected_bias = "bullish" if result.direction in {"CALL", "BUY"} else "bearish" if result.direction in {"PUT", "SELL"} else "neutral"
    routed = await _run_routed_ai_review(snapshot, req.providers or None, preferred_provider="gemini")
    reviews = list(routed["attempts"].values())
    attempted = list(routed["attempts"].keys())

    def _review_state(items):
        valid_items = [item.get("review") for item in items
                       if isinstance(item, dict) and item.get("status") == "ok" and item.get("review")]
        high = any(item.get("risk_level") == "high" for item in valid_items)
        biases_now = {item.get("bias") for item in valid_items}
        disagrees = len(biases_now) > 1
        engine_conflict = any(bias not in {"neutral", expected_bias} for bias in biases_now)
        neutral = any(bias == "neutral" for bias in biases_now)
        return valid_items, high, biases_now, disagrees, engine_conflict, neutral

    valid, high_risk, biases, disagreement, engine_disagreement, neutral_review = _review_state(reviews)
    # Escalate only when the first usable opinion is uncertain, high-risk or conflicts
    # with the deterministic engine. Stop early if the second opinion agrees cleanly.
    escalation_reason = None
    while valid and len(attempted) < 6 and (high_risk or disagreement or engine_disagreement or neutral_review):
        if escalation_reason is None:
            if high_risk:
                escalation_reason = "high_risk_review"
            elif disagreement:
                escalation_reason = "provider_disagreement"
            elif engine_disagreement:
                escalation_reason = "engine_disagreement"
            else:
                escalation_reason = "neutral_or_uncertain_review"
        followup = await _run_routed_ai_review(
            snapshot, req.providers or None, exclude=attempted
        )
        if not followup["attempts"]:
            break
        reviews.extend(followup["attempts"].values())
        attempted.extend(followup["attempts"].keys())
        routed["provider_router"] = followup["provider_router"]
        valid, high_risk, biases, disagreement, engine_disagreement, neutral_review = _review_state(reviews)
        if not followup["selected_provider"]:
            break
    advisory_stop=high_risk or disagreement or engine_disagreement or neutral_review
    return {"engine_analysis":result.model_dump(),"ai_reviews":reviews,
            "ai_consensus":{"available_reviews":len(valid),"biases":sorted(biases),
                            "disagreement":disagreement,"engine_disagreement":engine_disagreement,
                            "advisory_stop":advisory_stop,
                            "effect":"may recommend WAIT only; never upgrades or overrides engine signal"},
            "raw_candles_sent_to_ai":False,"execution":"analysis_only",
            "ai_provider_routing":{"selected_provider":routed["selected_provider"],
                                   "attempted_providers":attempted,
                                   "escalation_reason":escalation_reason,
                                   "fallback_exhausted":routed["fallback_exhausted"],
                                   "provider_router":routed["provider_router"]},
            "disclaimer":"LLMs can hallucinate and are not calibrated trading predictors. AI output is advisory, not a probability of profit."}


@app.get("/research/engine-config")
def get_engine_config(account_mode: str = "demo",
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token)
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, "account_mode must be demo or real")
    with engine_config_store.account_scope(account_mode):
        return engine_config_store.get_config()


@app.get("/research/engine-config/history")
def get_engine_config_history(limit: int = 30, account_mode: str = "demo",
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token)
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, "account_mode must be demo or real")
    try:
        with engine_config_store.account_scope(account_mode):
            return {"items": engine_config_store.history(limit)}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.put("/research/engine-config")
async def update_engine_config(request: Request, account_mode: str = "demo",
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Save explicit, authenticated research-only engine weights and timeframe coverage."""
    _require_supervisor_admin(x_admin_token, allow_delegation=False)
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, "account_mode must be demo or real")
    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError("engine_config_payload_must_be_object")
        allowed = {"global", "engines", "expected_revision"}
        if set(payload) != allowed:
            raise ValueError("engine_config_requires_global_engines_and_expected_revision")
        config = {"global": payload["global"], "engines": payload["engines"]}
        with engine_config_store.account_scope(account_mode):
            return engine_config_store.save_config(config, payload["expected_revision"], "android_engine_center")
    except ValueError as exc:
        status = 409 if "revision_conflict" in str(exc) else 422
        raise HTTPException(status, str(exc)) from None


@app.post("/research/engine-config/rollback")
async def rollback_engine_config(request: Request, account_mode: str = "demo",
        x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    _require_supervisor_admin(x_admin_token, allow_delegation=False)
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, "account_mode must be demo or real")
    try:
        payload = await request.json()
        if not isinstance(payload, dict) or set(payload) != {"revision", "expected_revision"}:
            raise ValueError("engine_rollback_requires_revision_and_expected_revision")
        with engine_config_store.account_scope(account_mode):
            return engine_config_store.rollback(payload["revision"], payload["expected_revision"])
    except ValueError as exc:
        raise HTTPException(409 if "revision_conflict" in str(exc) else 422, str(exc)) from None


@app.get("/admin/engine-memory-record")
def admin_engine_memory_record(x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Engine memory-record detail: path, counters and last error. Admin only."""
    if not _admin_authorized(x_admin_token):
        raise HTTPException(403, "Valid X-Admin-Token is required")
    from eight_engine_runtime import memory_record_status
    return memory_record_status()


@app.post("/research/eight-engine-ensemble")
def eight_engine_ensemble_endpoint(
    req: AnalyzeRequest,
    x_admin_token: str = Header(default="", alias="X-Admin-Token"),
):
    """Run the configured subset of local engines in isolated processes; research only."""
    if not _admin_authorized(x_admin_token):
        raise HTTPException(status_code=403, detail="Valid X-Admin-Token is required for eight-engine inference")
    if len(req.candles) < 512:
        raise HTTPException(status_code=422, detail="Seven-engine inference requires at least 512 chronological candles")
    try:
        from eight_engine_runtime import run_eight_engine_ensemble
        with engine_config_store.account_scope(req.account_mode):
            engine_config = engine_config_store.get_config()
            report = run_eight_engine_ensemble(req.candles, req.timeframe,
                                               prediction_length=3, engine_config=engine_config)
        from forecast_monitor import record_engine_ensemble_forecasts
        calibration_journal = record_engine_ensemble_forecasts(
            symbol=req.symbol, timeframe=req.timeframe, candles=req.candles,
            ensemble=report, account_mode=req.account_mode)
        return {"symbol": req.symbol, "timeframe": req.timeframe,
                "account_mode": req.account_mode,
                "execution": "research_only_no_orders_sent", "ensemble": report,
                "forward_calibration_journal": calibration_journal}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@app.post("/research/eight-engine-strategy-consensus")
def eight_engine_strategy_consensus_endpoint(
    req: AnalyzeRequest,
    x_admin_token: str = Header(default="", alias="X-Admin-Token"),
):
    """Run the eight local models and six OHLC strategies as one research-only decision."""
    if not _admin_authorized(x_admin_token):
        raise HTTPException(status_code=403, detail="Valid X-Admin-Token is required for ensemble inference")
    if len(req.candles) < 512:
        raise HTTPException(status_code=422, detail="Consensus requires at least 512 chronological candles")
    try:
        import central_ai_controller
        return central_ai_controller.run_research_analysis(
            symbol=req.symbol, timeframe=req.timeframe, candles=req.candles,
            account_mode=req.account_mode
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@app.get("/research/model-runtime/status")
def model_runtime_status_endpoint():
    """Offline optional-model diagnostics; does not download or load model weights."""
    from model_runtime_diagnostics import model_runtime_status
    return model_runtime_status()


@app.get("/research/model-runtime/preflight")
def model_runtime_preflight_endpoint(model_id: str, candle_count: int, timeframe: str = "1m"):
    """Check optional model dependencies and minimum history before explicit inference."""
    from model_runtime_diagnostics import model_preflight
    try:
        return model_preflight(model_id, candle_count, timeframe)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/research/methods")
def research_methods():
    return {
        "implemented_live_data_workflows": [
            "Exness account-scoped closed-candle acquisition",
            "Sequential isolated CPU inference for the eight approved forecasting engines",
            "Six OHLC strategy families evaluated on the same closed-candle window",
            "Fail-closed fusion requiring a complete engine ensemble and strategy agreement",
            "Forward-only forecast journaling with idempotent origin keys",
            "Automatic resolution against the exact subsequent closed target candle",
            "MAE, sMAPE, directional accuracy, sample counts and model drift diagnostics",
            "Read-only Exness bid/ask spread and deal-commission observations",
            "Risk staging, daily-loss limits, position checks and broker-rule validation",
            "Restart reconciliation of broker operations and attached stop-loss/take-profit protection",
        ],
        "research_controls": [
            "Versioned strategy enablement, weights, markets, regimes, timeframes and thresholds with rollback",
            "Versioned eight-engine enablement, weights, timeframe filters and configurable quorum",
            "Chronological cost-aware holdout evaluation on caller-supplied timestamped OHLC",
            "Demo-only strategy-family attribution and read-only weight suggestions by instrument/timeframe",
        ],
        "not_implemented_or_not_claimed": [
            "guaranteed-profit strategy",
            "Verified Exness tick-history ingestion, bid/ask-aware intrabar backtesting and archived-data optimization",
            "Guaranteed-profit strategy or calibrated probability of profit",
            "Validated execution-cost model before matched slippage evidence exists",
            "Automatic promotion of a model or threshold based on its own evaluation data",
            "Order-book liquidity inference from OHLC-only liquidity-sweep heuristics",
            "Live trading readiness before current Blitz inference, forward calibration and broker reconciliation are verified",
        ],
        "execution": "analysis_only",
        "live_eligible": False,
    }


@app.post("/analysis/signal-intelligence")
def signal_intelligence_endpoint(req: AnalyzeRequest):
    """Conservative market-context gate; it may only downgrade to WAIT."""
    base = analyze(req, source="user_supplied_signal_intelligence", live=False)
    regime_info = classify_regime(req.candles)
    try:
        from signal_intelligence import evaluate_signal_intelligence
        gated = evaluate_signal_intelligence(base, regime_info)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return {
        "symbol": req.symbol,
        "timeframe": req.timeframe,
        "base_analysis": base.model_dump(),
        "signal_intelligence": gated,
        "execution": "analysis_only",
    }


class SignalSafetyRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=64)
    timeframe: str
    direction: str
    market_class: str = "unverified"
    candles: List[Dict[str, Any]]
    now_ts: int = Field(gt=0)
    last_candle_closed: bool = False
    otc_validation_confirmed: bool = False
    events: List[Dict[str, Any]] = Field(default_factory=list)
    news_blackout_before_seconds: int = Field(default=900, ge=0, le=86400)
    news_blackout_after_seconds: int = Field(default=900, ge=0, le=86400)
    previous_fingerprint: Optional[str] = None
    signal_created_at: Optional[int] = None
    max_signal_age_seconds: int = Field(default=30, ge=1, le=3600)

    @model_validator(mode="after")
    def validate_signal_safety(self):
        if self.timeframe not in INTERVALS:
            raise ValueError(f"Supported timeframes: {', '.join(TIMEFRAMES)}")
        if self.direction not in {"CALL", "PUT", "BUY", "SELL", "WAIT"}:
            raise ValueError("Unsupported direction")
        if self.market_class not in {"unverified", "real_market", "otc", "composite"}:
            raise ValueError("Unsupported market class")
        return self


@app.post("/safety/evaluate-signal")
def safety_evaluate_signal(req: SignalSafetyRequest):
    """Pre-signal freshness, candle, event-calendar, market-class and duplicate gate."""
    from execution_safety import evaluate_signal_safety
    try:
        return evaluate_signal_safety(**req.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc))
