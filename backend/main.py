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
from pydantic import BaseModel, Field, model_validator
from cryptography.fernet import Fernet
import math
import re
from datetime import datetime, timezone, timedelta
from indicators import calculate_indicators, calculate_indicator_series, detect_divergences
from research import run_backtest, breakeven_fixed_time
from advanced import (payout_economics, classify_regime, risk_decision, add_trade, list_trades, journal_stats, journal_csv, monte_carlo_risk, update_trade_outcome, journal_pdf)
from ai_advisors import provider_status as ai_provider_status, review_with_provider
from model_registry import model_registry
from ai_integration_audit import ai_integration_audit
from security import install_security
from csv_data_validation import validate_ohlc_csv
from exness_api import ExnessReadOnlyClient, ExnessConfigError, ExnessAPIError, configuration_status
from exness_live import ExnessLiveClient
from live_execution_store import reserve_request, update_request, recent_requests
from exness_profiles import save_profile as save_exness_profile, profile_status as exness_profile_status
import auto_live
from auto_paper import run_step as run_auto_paper_step, status as auto_paper_status

app = FastAPI(title="Trade Signal Lab API", version="1.34.21")
# Compress larger JSON responses (candles, journals, reports) to cut mobile data use and latency.
from starlette.middleware.gzip import GZipMiddleware
app.add_middleware(GZipMiddleware, minimum_size=1024)
install_security(app)

# TSL_FAIL_CLOSED_PROCESS_BOOT_13419
# A restarted process must never resume an old armed state or stale candidate.
# Existing broker positions are NOT closed by this reset.
auto_live.set_state(
    armed="0",
    require_trade_approval="1",
    pending_candidate="",
    pending_expires_at="0",
    pending_candidate_id="",
    halted_reason="server_restarted",
    last_decision="HALTED",
    last_reason="server_restarted",
)


def _request_uses_https(request: Request) -> bool:
    """Honor forwarded HTTPS only when explicitly enabled for the proxy."""
    if request.url.scheme.lower() == "https":
        return True
    trusted = os.getenv(
        "TSL_TRUST_PROXY_HEADERS", "false"
    ).strip().lower() in {"1", "true", "yes", "on"}
    if not trusted:
        return False
    forwarded = request.headers.get(
        "x-forwarded-proto", ""
    ).split(",", 1)[0].strip().lower()
    return forwarded == "https"


INTERVALS = {"1m": "1min", "5m": "5min", "15m": "15min", "1h": "1h"}
MONITOR_AI_CACHE: Dict[str, tuple[float, dict]] = {}
_AUTO_SCAN_UNIVERSE_CACHE: Dict[str, tuple[float, list[str]]] = {}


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
    candles: List[Candle] = Field(min_length=50)

    @model_validator(mode="after")
    def validate_request(self):
        if self.timeframe not in INTERVALS:
            raise ValueError("Supported timeframes: 1m, 5m, 15m, 1h")
        if self.mode not in {"forex", "fixed_time"}:
            raise ValueError("mode must be forex or fixed_time")
        if not self.symbol.strip():
            raise ValueError("symbol cannot be blank")
        _validate_request_candles(self.candles)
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


class JournalTradeRequest(BaseModel):
    symbol: str
    timeframe: str
    mode: str
    direction: str
    otc: bool = False
    entry_price: Optional[float] = None
    payout_rate: Optional[float] = None
    stake: Optional[float] = None
    outcome: str = "pending"
    pnl: float = 0.0
    strategy: str = ""
    regime: str = ""
    accepted_reason: str = ""
    rejected_reason: str = ""
    metadata: Dict[str, Any] = Field(default_factory=dict)


class MonteCarloRiskRequest(BaseModel):
    trade_returns: List[float] = Field(min_length=1, max_length=10000)
    starting_balance: float = 1000.0
    simulations: int = Field(default=1000, ge=100, le=10000)
    trades_per_path: Optional[int] = Field(default=None, ge=1, le=10000)
    seed: int = 42


class OcrObservationRequest(BaseModel):
    capture_confirmed: bool
    ocr_text: str = Field(min_length=1, max_length=12000)
    captured_at: Optional[int] = None

    @model_validator(mode="after")
    def validate_ocr_observation(self):
        if not self.ocr_text.strip():
            raise ValueError("OCR text cannot be blank")
        if self.captured_at is not None and self.captured_at <= 0:
            raise ValueError("captured_at must be a positive Unix timestamp")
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
            raise ValueError("Supported timeframes: 1m, 5m, 15m, 1h")
        return self


class MonitorRequest(BaseModel):
    symbol: str
    timeframe: str
    mode: str = "forex"
    market_class: str = "unverified"  # unverified | real_market | otc | composite
    ai_review: bool = False

    @model_validator(mode="after")
    def validate_monitor(self):
        if self.timeframe not in INTERVALS:
            raise ValueError("Supported timeframes: 1m, 5m, 15m, 1h")
        if self.mode != "forex":
            raise ValueError("Exness MT5 monitor supports forex/CFD analysis only")
        if self.market_class not in {"unverified", "real_market", "otc", "composite"}:
            raise ValueError("market_class must be unverified, real_market, otc or composite")
        if not self.symbol.strip():
            raise ValueError("symbol cannot be blank")
        return self



class AIReviewRequest(BaseModel):
    analysis: AnalyzeRequest
    providers: List[str] = Field(default_factory=lambda: ["gemini", "openai"])

    @model_validator(mode="after")
    def validate_providers(self):
        allowed={"openai", "gemini", "anthropic", "openai_compatible"}
        if not self.providers or len(set(self.providers)) != len(self.providers) or any(p not in allowed for p in self.providers):
            raise ValueError("providers must be a unique non-empty list of configured supported AI adapters")
        return self


class AIProviderConfigRequest(BaseModel):
    provider: str
    api_key: str = Field(min_length=20, max_length=512)

    @model_validator(mode="after")
    def validate_config(self):
        if self.provider not in {"openai", "gemini", "anthropic"}:
            raise ValueError("Supported in-app providers: OpenAI, Gemini, Anthropic")
        if self.api_key != self.api_key.strip() or any(ch.isspace() for ch in self.api_key):
            raise ValueError("API key must not contain whitespace")
        return self


class AIProviderTestRequest(BaseModel):
    provider: str

    @model_validator(mode="after")
    def validate_provider(self):
        if self.provider not in {"openai", "gemini", "anthropic"}:
            raise ValueError("provider must be openai, gemini, or anthropic")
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
        disclaimer="درجة توافق قواعد وليست احتمال ربح أو ضمانًا. Paper Trading فقط؛ لا تنفيذ حقيقي.",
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
        "execution": "paper_only",
    }


@app.get("/health")
def health():
    return {
        "status": "ok",
        "provider": "Exness Trader API (read-only connection test available)",
        "exness_api_configured": configuration_status()["configured"],
        "execution": "paper_only"
    }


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
        "free_hosting_warning": "Free hosting may sleep, restart, enforce quotas, or change its terms. Continuous real-time monitoring is not guaranteed.",
        "broker_integration": "Exness Trader API signed read-only account connection; market data streaming pending; no order execution",
        "execution": "paper_only"
    }



class MT5IngestRequest(BaseModel):
    account_mode: str = Field(pattern="^(demo|live)$")
    broker_server: str = Field(min_length=1, max_length=120)
    symbol: str = Field(min_length=1, max_length=40)
    timeframe: str = Field(pattern="^(1m|5m|15m|1h)$")
    candles: List[Candle] = Field(min_length=60, max_length=500)

    @model_validator(mode="after")
    def validate_mt5_candles(self):
        _validate_request_candles(self.candles)
        return self

MT5_BRIDGE_TOKEN = os.getenv("MT5_BRIDGE_TOKEN", "").strip()
MT5_LAST_INGEST: Dict[str, Any] = {}
MT5_LAST_CANDLES: List[Dict[str, Any]] = []

@app.get("/exness/mt5/status")
def exness_mt5_status():
    return {"broker": "Exness", "terminal": "MetaTrader 5",
            "bridge_configured": bool(MT5_BRIDGE_TOKEN),
            "connected": bool(MT5_LAST_INGEST),
            "last_ingest": MT5_LAST_INGEST or None,
            "age_seconds": max(0, int(time.time()) - int(MT5_LAST_INGEST.get("received_at", 0))) if MT5_LAST_INGEST else None,
            "fresh": bool(MT5_LAST_INGEST) and max(0, int(time.time()) - int(MT5_LAST_INGEST.get("received_at", 0))) <= 90,
            "market_data": "MT5 terminal bridge", "execution": "disabled",
            "account_mode": MT5_LAST_INGEST.get("account_mode") if MT5_LAST_INGEST else None,
            "note": "MT5 data ingestion only. No order endpoint is enabled."}

@app.post("/exness/mt5/ingest")
def exness_mt5_ingest(payload: MT5IngestRequest, x_mt5_bridge_token: str = Header(default="")):
    if len(MT5_BRIDGE_TOKEN) < 32:
        raise HTTPException(503, "MT5_BRIDGE_TOKEN must be configured with at least 32 characters")
    if not hmac.compare_digest(x_mt5_bridge_token, MT5_BRIDGE_TOKEN):
        raise HTTPException(401, "Invalid MT5 bridge token")
    latest = payload.candles[-1]
    MT5_LAST_CANDLES.clear()
    MT5_LAST_CANDLES.extend([c.model_dump(exclude_none=True) for c in payload.candles])
    MT5_LAST_INGEST.clear()
    MT5_LAST_INGEST.update({"account_mode": payload.account_mode,
        "broker_server": payload.broker_server, "symbol": payload.symbol,
        "timeframe": payload.timeframe, "candle_count": len(payload.candles),
        "last_candle_timestamp": latest.timestamp, "received_at": int(time.time())})
    return {"accepted": True, "broker": "Exness", "terminal": "MetaTrader 5",
            "symbol": payload.symbol, "timeframe": payload.timeframe,
            "candle_count": len(payload.candles), "execution": "disabled"}

@app.get("/exness/mt5/candles")
def exness_mt5_candles(symbol: Optional[str] = None, timeframe: Optional[str] = None):
    if not MT5_LAST_INGEST or not MT5_LAST_CANDLES:
        raise HTTPException(404, "No Exness MT5 candles have been received yet")
    if symbol and symbol != MT5_LAST_INGEST.get("symbol"):
        raise HTTPException(404, "The requested symbol is not the latest MT5 bridge symbol")
    if timeframe and timeframe != MT5_LAST_INGEST.get("timeframe"):
        raise HTTPException(404, "The requested timeframe is not the latest MT5 bridge timeframe")
    age = max(0, int(time.time()) - int(MT5_LAST_INGEST["received_at"]))
    return {"broker": "Exness", "terminal": "MetaTrader 5", "account_mode": MT5_LAST_INGEST["account_mode"],
            "symbol": MT5_LAST_INGEST["symbol"], "timeframe": MT5_LAST_INGEST["timeframe"],
            "received_at": MT5_LAST_INGEST["received_at"], "age_seconds": age,
            "fresh": age <= max(90, 3 * {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}[MT5_LAST_INGEST["timeframe"]]),
            "candles": MT5_LAST_CANDLES, "execution": "disabled"}

















def _persist_exness_credentials(api_key: str, private_key: str, account_id: str, gateway: str) -> None:
    """Encrypt Exness credentials at rest using the backend-only APP_CONFIG_TOKEN."""
    master = os.getenv("APP_CONFIG_TOKEN", "").strip()
    if len(master) < 32:
        raise ValueError("APP_CONFIG_TOKEN is not configured")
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
    """Save/change Exness API credentials; never echo secrets. Requires HTTPS and APP_CONFIG_TOKEN."""
    expected = os.getenv("APP_CONFIG_TOKEN", "").strip()
    if len(expected) < 32:
        raise HTTPException(503, "In-app Exness setup is disabled. Configure APP_CONFIG_TOKEN on the backend.")
    if not hmac.compare_digest(x_admin_token, expected):
        raise HTTPException(403, "Invalid app configuration token")
    if not _request_uses_https(request) and (request.client.host if request.client else "") not in {"127.0.0.1", "::1", "testclient"}:
        raise HTTPException(400, "Exness credentials may only be submitted over HTTPS")
    try:
        data = await request.json()
    except Exception as exc:
        raise HTTPException(400, "Invalid configuration request")
    if not isinstance(data, dict): raise HTTPException(422, "Invalid Exness configuration")
    api_key = data.get("api_key"); private_key = data.get("private_key")
    account_id = data.get("account_id"); gateway = data.get("gateway")
    if not all(isinstance(v, str) for v in (api_key, private_key, account_id, gateway)):
        raise HTTPException(422, "Provide API key, private key, account ID and Gateway URL")
    if not 8 <= len(api_key) <= 512 or api_key != api_key.strip():
        raise HTTPException(422, "Exness API key format is invalid")
    if not 1 <= len(private_key) <= 4096:
        raise HTTPException(422, "Exness private key format is invalid")
    if not re.fullmatch(r"[1-9][0-9]{0,19}", account_id) or int(account_id) > 2**64 - 1:
        raise HTTPException(422, "Exness account ID must be a positive uint64 decimal string")
    try:
        from exness_api import _load_private_key, _base_url
        _load_private_key(private_key)
        gateway = _base_url(gateway, "Exness Gateway")
        if not ((gateway.endswith(".exness.com") or gateway.endswith(".exness-api.com") or
                 gateway in {"https://api.exness.com", "https://api.exness-api.com"})):
            raise ValueError("Gateway must be an Exness API DNS host")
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
    status["in_app_configuration_available"] = len(os.getenv("APP_CONFIG_TOKEN", "").strip()) >= 32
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
    expected = os.getenv("APP_CONFIG_TOKEN", "").strip()
    if len(expected) < 32:
        raise HTTPException(503, detail="APP_CONFIG_TOKEN is not configured on the backend")
    if not hmac.compare_digest(x_admin_token, expected):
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
    account_id, gateway = data.get("account_id"), data.get("gateway")
    if not all(isinstance(v, str) for v in (api_key, private_key, account_id, gateway)):
        raise HTTPException(422, detail="Provide API key, private key, account ID and Gateway URL")
    if not 8 <= len(api_key) <= 512 or api_key != api_key.strip() or any(c.isspace() for c in api_key):
        raise HTTPException(422, detail="Exness API key format is invalid")
    if not 1 <= len(private_key) <= 4096:
        raise HTTPException(422, detail="Exness private key format is invalid")
    if not re.fullmatch(r"[1-9][0-9]{0,19}", account_id) or int(account_id) > 2**64 - 1:
        raise HTTPException(422, detail="Exness account ID must be a positive uint64 decimal string")
    try:
        from exness_api import _load_private_key, _base_url
        _load_private_key(private_key)
        gateway = _base_url(gateway, "Exness Gateway")
        host = (httpx.URL(gateway).host or "").lower()
        if not (host == "exness.com" or host.endswith(".exness.com") or host == "exness-api.com" or host.endswith(".exness-api.com")):
            raise ValueError("Gateway must use an official Exness API domain")
        save_exness_profile(account_mode, api_key, private_key, account_id, gateway)
    except (ValueError, OSError) as exc:
        raise HTTPException(422 if isinstance(exc, ValueError) else 500,
                            "Exness profile was not saved; verify key, private key, Gateway and backend storage.") from None
    return {"broker": "Exness", "account_mode": account_mode, "configured": True,
            "account_id_suffix": account_id[-4:], "credentials_returned": False,
            "storage": "encrypted backend environment profile", "execution": "unchanged"}


@app.get("/exness/accounts/{account_mode}/snapshot")
def exness_account_profile_snapshot(account_mode: str):
    """Read-only account summary for the mobile account picker/dashboard."""
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, detail="account_mode must be demo or real")
    try:
        client = ExnessReadOnlyClient.from_profile(account_mode)
        account = client.read_account()
        snapshot = client.read_snapshot()
        settings = account.get("settings", {}) if isinstance(account.get("settings"), dict) else {}
        state = snapshot.get("account_state", {}) if isinstance(snapshot.get("account_state"), dict) else {}
        required = ("balance", "equity", "used_margin")
        if any(state.get(key) is None for key in required):
            raise ValueError("Exness account snapshot is missing balance/equity/margin fields")
        return {"broker": "Exness", "account_mode": account_mode,
                "account_name": account.get("account_name", "Exness"),
                "account_id_suffix": client.account_id[-4:],
                "currency": settings.get("currency"), "leverage": settings.get("leverage"),
                "balance": state.get("balance"), "equity": state.get("equity"),
                "used_margin": state.get("used_margin"), "free_margin": state.get("free_margin"),
                "connection_verified": True, "read_only": True}
    except ExnessConfigError as exc:
        raise HTTPException(503, detail=str(exc)) from None
    except (ExnessAPIError, ValueError, TypeError) as exc:
        raise HTTPException(502, detail=str(exc)) from None


@app.post("/exness/accounts/{account_mode}/test-connection")
def exness_account_profile_test(account_mode: str):
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, detail="account_mode must be demo or real")
    try:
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
                "profile_label_is_user_selected": True, "execution": "read_only_test_no_orders_sent"}
    except ExnessConfigError as exc:
        raise HTTPException(503, detail=str(exc)) from None
    except (ExnessAPIError, ValueError) as exc:
        raise HTTPException(502, detail=str(exc)) from None


@app.get("/exness/accounts/{account_mode}/preflight")
def exness_account_profile_preflight(account_mode: str, instrument: str):
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, detail="account_mode must be demo or real")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,11}", instrument):
        raise HTTPException(422, detail="Invalid Exness instrument")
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
        raise HTTPException(status_code=502, detail=str(exc)) from None



@app.get("/exness/accounts/{account_mode}/deals")
def exness_account_deals(account_mode: str, from_time: Optional[str] = None,
                         to_time: Optional[str] = None, cursor: Optional[str] = None,
                         limit: int = 100, deal_type: Optional[str] = None,
                         instrument: Optional[str] = None):
    """Read historical deals for exactly one saved Exness profile. No orders are sent."""
    if account_mode not in {"demo", "real"}:
        raise HTTPException(status_code=422, detail="account_mode must be demo or real")
    try:
        client = ExnessReadOnlyClient.from_profile(account_mode)

        # Verify that the selected encrypted profile still belongs to this account.
        account = client.read_account()
        if str(account.get("account_id", "")) != client.account_id:
            raise ValueError("Exness account identity did not match the selected profile")

        data = client.read_deals(
            from_time=from_time, to_time=to_time, cursor=cursor,
            limit=limit, deal_type=deal_type, instrument=instrument
        )
        return {
            "broker": "Exness",
            "account_mode": account_mode,
            "items": data["items"],
            "next_cursor": data.get("next_cursor"),
            "has_more": bool(data.get("has_more", False)),
            "range": data.get("range"),
            "execution": "read_only_history_no_orders_sent",
        }
    except ExnessConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ExnessAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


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
        raise HTTPException(status_code=502, detail=str(exc)) from None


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
    update_request(_exness_journal_key(account_mode, request_id), final_status,
                   str(event.get("operation_id", "")) or None,
                   str(event.get("error_message", event.get("status", ""))))
    return True


@app.get("/exness/live/status")
def exness_live_status():
    """Live trading is opt-in at deployment and remains off by default."""
    enabled = os.getenv("LIVE_TRADING_ENABLED", "false").strip().lower() == "true"
    demo_enabled = os.getenv("LIVE_TRADING_DEMO_ENABLED", "false").strip().lower() == "true"
    real_enabled = os.getenv("LIVE_TRADING_REAL_ENABLED", "false").strip().lower() == "true"
    profiles = exness_profile_status()
    configured = {mode: bool(profiles.get(mode, {}).get("configured")) for mode in ("demo", "real")}
    auto_real_enabled = real_enabled and os.getenv("LIVE_AUTO_REAL_ENABLED", "false").strip().lower() == "true"
    return {"broker": "Exness", "live_trading_enabled": enabled,
            "account_execution": {"demo": demo_enabled, "real": real_enabled},
            "account_profiles_configured": configured,
            "credentials_configured": any(configured.values()) or configuration_status().get("configured", False),
            "execution": ("demo_and_real_separate_profiles" if (demo_enabled and auto_real_enabled) else
                          "demo_enabled_real_locked" if demo_enabled else
                          "real_enabled_demo_locked" if auto_real_enabled else "disabled"),
            "automatic_execution": bool(demo_enabled or auto_real_enabled),
            "required_api_scope": "Trading Full for the selected Exness profile; Demo and Real credentials remain separate",
            "live_controls": {"max_volume_hard_cap": "0.01", "max_open_positions_default": 1,
                              "max_daily_requests_default": 3, "stop_loss_required": True,
                              "take_profit_required": True, "duplicate_request_blocking": True},
            "known_gaps": ["realized daily PnL lock is currently based on equity snapshots; finalized deal reconciliation remains separate",
                           "Android background delivery depends on OS notification and battery policies"],
            "safety_note": "No order is sent by this status endpoint. Demo and Real execution are independently gated; Real additionally requires LIVE_AUTO_REAL_ENABLED."}


@app.post("/exness/live/open-position")
def exness_live_open_position(req: ExnessLiveOrderRequest, account_mode: Optional[str] = None,
                              x_live_trade_confirm: str = Header(default="", alias="X-Live-Trade-Confirm")):
    """Explicit manual order path. It is disabled unless separately armed on the backend."""
    if account_mode is None:
        raise HTTPException(423, detail="Legacy execution is disabled; select a saved Exness Demo or Real account profile")
    if account_mode not in {"demo", "real"}:
        raise HTTPException(422, detail="Select a saved Exness Demo or Real account profile")
    live_flag = ("LIVE_TRADING_DEMO_ENABLED" if account_mode == "demo" else
                 "LIVE_TRADING_REAL_ENABLED")
    if os.getenv(live_flag, "false").strip().lower() != "true":
        raise HTTPException(423, detail=f"Live trading for {account_mode or 'legacy'} profile is disabled on the backend. No order was sent.")
    confirmation = os.getenv("APP_CONFIG_TOKEN", "").strip()
    if len(confirmation) < 32 or not hmac.compare_digest(x_live_trade_confirm, confirmation):
        raise HTTPException(403, detail="Explicit live-trade confirmation is required")
    # Conservative deployment cap; this is not a substitute for instrument conditions,
    # margin checks, daily-loss accounting, or asynchronous operation reconciliation.
    try:
        volume = float(req.volume)
    except (TypeError, ValueError):
        raise HTTPException(422, detail="Invalid volume") from None
    max_volume = float(os.getenv("LIVE_TRADING_MAX_VOLUME", "0.01"))
    if not math.isfinite(volume) or volume <= 0 or volume > min(max_volume, 0.01):
        raise HTTPException(422, detail="Volume exceeds the hard-coded 0.01 safety ceiling")
    max_positions = min(1, max(1, int(os.getenv("LIVE_TRADING_MAX_OPEN_POSITIONS", "1"))))
    max_daily = min(3, max(1, int(os.getenv("LIVE_TRADING_MAX_DAILY_TRADES", "3"))))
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
        if not isinstance(positions, list):
            raise ValueError("Exness snapshot did not return a valid positions list")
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
        try:
            result = client.open_position(req.instrument, req.side, req.volume,
                                          req.idempotency_key, req.stop_loss_price,
                                          req.take_profit_price)
            update_request(journal_key, "accepted", str(result["operation_id"]), "ACK accepted; final result pending")
        except (ExnessAPIError, ValueError) as exc:
            state = "unknown" if isinstance(exc, ExnessAPIError) and "outcome is unknown" in str(exc).lower() else "rejected"
            update_request(journal_key, state, detail=str(exc))
            raise
        return {"broker": "Exness", "account_mode": account_mode, "request_accepted": True,
                "final_execution_confirmed": False, "operation": result,
                "preflight": {"instrument_trade_mode": conditions.get("trade_mode"),
                              "open_positions_before_request": len(positions),
                              "max_open_positions": max_positions,
                              "daily_request_reservation": reservation},
                "warning": "ACK is not execution confirmation. Poll operation status or reconcile transaction events before any further order."}
    except (ExnessConfigError, ValueError) as exc:
        raise HTTPException(422, detail=str(exc)) from None
    except ExnessAPIError as exc:
        raise HTTPException(502, detail=str(exc)) from None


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
        blockers = []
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
                "account_state_fields": sorted(snapshot.get("account_state", {}).keys()) if isinstance(snapshot.get("account_state"), dict) else [],
                "api_limits_fields": sorted(limits.keys()),
                "live_trading_enabled": os.getenv("LIVE_TRADING_ENABLED", "false").strip().lower() == "true",
                "readiness_blockers": blockers,
                "execution": "read_only_preflight_no_orders_sent"}
    except ExnessConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except ExnessAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@app.get("/exness/live/operations/{operation_id}")
def exness_live_operation_status(operation_id: str, account_mode: Optional[str] = None):
    """Read the final status of an asynchronous Exness trading operation."""
    try:
        if account_mode not in {None, "demo", "real"}:
            raise ValueError("account_mode must be demo or real")
        client = ExnessReadOnlyClient.from_profile(account_mode) if account_mode else ExnessReadOnlyClient.from_env()
        result = client.read_operation_status(operation_id)
        request_id = str(result.get("client_request_id", ""))
        if request_id and result.get("status") in {"pending", "confirmed", "rejected", "failed"}:
            update_request(_exness_journal_key(account_mode, request_id), result["status"], str(operation_id), str(result.get("error_message", "")))
        return {"broker": "Exness", "account_mode": account_mode, "operation": result,
                "final_execution_confirmed": result.get("status") == "confirmed"}
    except ExnessConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ExnessAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@app.delete("/exness/live/positions/{position_id}")
def exness_live_close_position(position_id: str, account_mode: Optional[str] = None,
                               idempotency_key: str = Header(default="", alias="X-Idempotency-Key"),
                               x_live_trade_confirm: str = Header(default="", alias="X-Live-Trade-Confirm")):
    """Explicitly confirmed manual close; no automatic close policy is attached."""
    if account_mode not in {None, "demo", "real"}:
        raise HTTPException(422, detail="account_mode must be demo or real")
    live_flag = ("LIVE_TRADING_DEMO_ENABLED" if account_mode == "demo" else
                 "LIVE_TRADING_REAL_ENABLED" if account_mode == "real" else "LIVE_TRADING_ENABLED")
    if os.getenv(live_flag, "false").strip().lower() != "true":
        raise HTTPException(423, detail=f"Live trading for {account_mode or 'legacy'} profile is disabled on the backend")
    confirmation = os.getenv("APP_CONFIG_TOKEN", "").strip()
    if len(confirmation) < 32 or not hmac.compare_digest(x_live_trade_confirm, confirmation):
        raise HTTPException(403, detail="Explicit live-trade confirmation is required")
    if not re.fullmatch(r"[0-9]{1,20}", position_id):
        raise HTTPException(422, detail="Invalid position_id")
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
        if not isinstance(positions, list) or not any(str(p.get("position_id", "")) == position_id for p in positions if isinstance(p, dict)):
            raise ValueError("Position was not found in the current Exness account snapshot")
        result = client.close_position(position_id, idempotency_key)
        return {"broker": "Exness", "account_mode": account_mode, "close_request_accepted": True,
                "final_close_confirmed": False, "operation": result,
                "warning": "Close ACK is not final close confirmation; reconcile the operation status."}
    except (ExnessConfigError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ExnessAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@app.get("/exness/live/journal")
def exness_live_journal(limit: int = 20):
    return {"requests": recent_requests(limit), "execution": "journal_only"}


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
        raise HTTPException(status_code=502, detail=str(exc)) from None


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
        raise HTTPException(status_code=502, detail=str(exc)) from None


@app.get("/exness/api/analyze")
def exness_api_analyze(instrument: str, timeframe: str, start: str,
                       count: int = 300, price_type: str = "bid", mode: str = "forex",
                       account_mode: Optional[str] = None):
    """Fetch historical Exness candles and pass them directly into the analysis engine.

    Historical candles are deliberately marked non-live. This endpoint is read-only
    and returns an observation only; it never submits or stages an order.
    """
    timeframe_map = {"1m": "M1", "5m": "M5", "15m": "M15", "1h": "H1"}
    if timeframe not in timeframe_map:
        raise HTTPException(status_code=422, detail="Supported analysis timeframes: 1m, 5m, 15m, 1h")
    if mode not in {"forex", "fixed_time"}:
        raise HTTPException(status_code=422, detail="mode must be forex or fixed_time")
    if not isinstance(count, int) or count < 60 or count > 1000:
        raise HTTPException(status_code=422, detail="count must be between 60 and 1000")
    try:
        if account_mode not in {None, "demo", "real"}:
            raise ValueError("account_mode must be demo or real")
        client = ExnessReadOnlyClient.from_profile(account_mode) if account_mode else ExnessReadOnlyClient.from_env()
        raw = client.read_candles(instrument, timeframe_map[timeframe], start, count, price_type)
        normalized = []
        for item in raw.get("candles", []):
            if not isinstance(item, dict):
                raise ValueError("Unexpected Exness candle item")
            stamp = item.get("timestamp", item.get("time", item.get("datetime")))
            if isinstance(stamp, str):
                parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                stamp = int(parsed.timestamp())
            elif isinstance(stamp, (int, float)):
                stamp = int(stamp / 1000) if stamp > 10_000_000_000 else int(stamp)
            else:
                raise ValueError("Exness candle is missing a supported time field")
            normalized.append(Candle(
                timestamp=stamp,
                open=float(item["open"]), high=float(item["high"]),
                low=float(item["low"]), close=float(item["close"]),
                volume=float(item["volume"]) if item.get("volume") is not None else None,
            ))
        _validate_request_candles(normalized)
        request = AnalyzeRequest(symbol=instrument, timeframe=timeframe, mode=mode, candles=normalized)
        result = analyze(request, source="Exness Trader API historical candles", live=False)
        payload = result.model_dump()
        payload.update({"broker": "Exness", "account_mode": account_mode, "price_type": price_type,
                        "candles_received": len(normalized), "execution": "disabled",
                        "data_is_historical": True})
        return payload
    except ExnessConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ExnessAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"Invalid Exness candle payload: {type(exc).__name__}") from None


@app.get("/exness/paper/auto-step")
def exness_paper_auto_step(instrument: str, timeframe: str = "5m", mode: str = "forex",
                           start: Optional[str] = None, count: int = 300,
                           min_score: int = 90, max_trades_per_session: int = 5,
                           session_started_at: Optional[int] = None,
                           session_duration_minutes: int = 240,
                           loss_action: str = "stop_session", account_mode: Optional[str] = None):

    """Fetch Exness candles, analyze, then manage/open a simulated paper position only."""
    timeframe_map = {"1m": "M1", "5m": "M5", "15m": "M15", "1h": "H1"}
    if timeframe not in timeframe_map:
        raise HTTPException(422, "Supported timeframes: 1m, 5m, 15m, 1h")
    if mode != "forex":
        raise HTTPException(422, "Automatic Exness paper execution currently supports forex mode only")
    if not 50 <= min_score <= 100:
        raise HTTPException(422, "min_score must be between 50 and 100")
    if not 1 <= max_trades_per_session <= 100:
        raise HTTPException(422, "max_trades_per_session must be between 1 and 100")
    if not 1 <= session_duration_minutes <= 1440:
        raise HTTPException(422, "session_duration_minutes must be between 1 and 1440")
    if session_started_at is not None and (session_started_at <= 0 or session_started_at > int(time.time()) + 60):
        raise HTTPException(422, "session_started_at must be a valid non-future Unix timestamp")
    if loss_action not in {"stop_session", "pause_one_candle", "half_stake"}:
        raise HTTPException(422, "unsupported loss_action")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,11}", instrument):
        raise HTTPException(422, "Invalid Exness instrument")
    if not isinstance(count, int) or count < 60 or count > 1000:
        raise HTTPException(422, "count must be between 60 and 1000")
    if not start:
        interval_seconds = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}[timeframe]
        start = (datetime.now(timezone.utc) - timedelta(seconds=interval_seconds * (count + 1))).isoformat()
    try:
        if account_mode not in {None, "demo", "real"}:
            raise ValueError("account_mode must be demo or real")
        client = ExnessReadOnlyClient.from_profile(account_mode) if account_mode else ExnessReadOnlyClient.from_env()
        raw = client.read_candles(instrument, timeframe_map[timeframe], start, count, "bid")
        normalized = []
        for item in raw.get("candles", []):
            if not isinstance(item, dict):
                raise ValueError("Unexpected Exness candle item")
            stamp = item.get("timestamp", item.get("time", item.get("datetime")))
            if isinstance(stamp, str):
                parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                if parsed.tzinfo is None: parsed = parsed.replace(tzinfo=timezone.utc)
                stamp = int(parsed.timestamp())
            elif isinstance(stamp, (int, float)):
                stamp = int(stamp / 1000) if stamp > 10_000_000_000 else int(stamp)
            else:
                raise ValueError("Exness candle is missing a supported time field")
            normalized.append(Candle(timestamp=int(stamp), open=float(item["open"]), high=float(item["high"]),
                low=float(item["low"]), close=float(item["close"]),
                volume=float(item["volume"]) if item.get("volume") is not None else None))
        _validate_request_candles(normalized)
        req = AnalyzeRequest(symbol=instrument, timeframe=timeframe, mode=mode, candles=normalized)
        report = analyze(req, source="Exness Trader API historical candles", live=False).model_dump()
        paper_candles = [{"timestamp": int(c.timestamp), "open": c.open, "high": c.high,
                          "low": c.low, "close": c.close} for c in normalized]
        paper = run_auto_paper_step(symbol=instrument, timeframe=timeframe, analysis=report,
                                    candles=paper_candles, now_ts=int(time.time()),
                                    min_score=min_score, max_trades_per_day=max_trades_per_session,
                                    session_started_at=session_started_at,
                                    session_duration_minutes=session_duration_minutes,
                                    loss_action=loss_action)
        return {"broker": "Exness", "analysis": report, "paper_execution": paper,
                "candles_received": len(normalized), "data_is_historical": True,
                "execution": "paper_only", "broker_orders_sent": False}
    except ExnessConfigError as exc:
        raise HTTPException(503, detail=str(exc)) from None
    except ExnessAPIError as exc:
        raise HTTPException(502, detail=str(exc)) from None
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(502, detail=f"Invalid Exness candle payload: {type(exc).__name__}") from None


# ---------------------------------------------------------------------------
# Auto-live trading (opt-in). Every order still goes through exness_live_open_position,
# so all manual-path safety gates (env flags, 0.01 cap, SL/TP, 1 position, daily limit,
# idempotency) apply. Extra gates here: per-candle dedup, signal quality, daily equity-loss
# lock (fail-closed), 3-failure halt, and a kill switch.
# ---------------------------------------------------------------------------
class AutoLiveStartRequest(BaseModel):
    account_mode: str = "demo"
    instrument: str = Field(default="EURUSD", min_length=1, max_length=11, pattern=r"^[A-Za-z0-9._-]+$")
    timeframe: str = "5m"
    min_score: int = Field(default=90, ge=50, le=100)
    position_value: str = Field(default="100.00", min_length=1, max_length=24)
    ai_provider: str = ""  # optional veto layer: openai|gemini|anthropic|openai_compatible, empty = off
    scan_all_assets: bool = False
    require_trade_approval: bool = True


def _auto_live_flags(account_mode: str) -> Optional[str]:
    """Return a reason string if auto-live is not permitted for this account mode, else None."""
    on = lambda name: os.getenv(name, "false").strip().lower() == "true"
    if account_mode == "demo":
        return None if on("LIVE_TRADING_DEMO_ENABLED") else "LIVE_TRADING_DEMO_ENABLED is not true on the backend"
    if account_mode == "real":
        if not on("LIVE_TRADING_REAL_ENABLED"): return "LIVE_TRADING_REAL_ENABLED is not true on the backend"
        if not on("LIVE_AUTO_REAL_ENABLED"): return "LIVE_AUTO_REAL_ENABLED is not true on the backend (real auto-trading is separately locked)"
        return None
    return "account_mode must be demo or real"


def _auto_live_candles(client, instrument: str, timeframe: str, count: int = 300):
    tf = {"1m": "M1", "5m": "M5", "15m": "M15", "1h": "H1"}[timeframe]
    seconds = auto_live.INTERVALS[timeframe]
    start = (datetime.now(timezone.utc) - timedelta(seconds=seconds * (count + 1))).isoformat()
    raw = client.read_candles(instrument, tf, start, count, "bid")
    out = []
    for item in raw.get("candles", []):
        stamp = item.get("timestamp", item.get("time", item.get("datetime")))
        if isinstance(stamp, str):
            parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if parsed.tzinfo is None: parsed = parsed.replace(tzinfo=timezone.utc)
            stamp = int(parsed.timestamp())
        elif isinstance(stamp, (int, float)):
            stamp = int(stamp / 1000) if stamp > 10_000_000_000 else int(stamp)
        else:
            raise ValueError("Exness candle is missing a supported time field")
        out.append(Candle(timestamp=int(stamp), open=float(item["open"]), high=float(item["high"]),
                          low=float(item["low"]), close=float(item["close"]),
                          volume=float(item["volume"]) if item.get("volume") is not None else None))
    _validate_request_candles(out)
    return out


def _auto_scan_universe(client, account_mode: str) -> list[str]:
    """Return the complete valid instrument list exposed by the selected Exness account."""
    cached = _AUTO_SCAN_UNIVERSE_CACHE.get(account_mode)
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
    universe = sorted(set(found))
    if not universe:
        raise ValueError("Exness returned no supported instrument symbols for this account")
    _AUTO_SCAN_UNIVERSE_CACHE[account_mode] = (time.time(), universe)
    return universe


def _auto_scan_best_for_instrument(client, instrument: str, min_score: int):
    """Compare supported timeframes for one executable instrument; return its strongest closed-bar signal."""
    try:
        conditions = client.read_instrument_conditions(instrument)
        category = str(conditions.get("category", "")).strip().lower()
        if conditions.get("trade_mode") != "enabled" or "stock" in category or category in {"index", "indices"}:
            return None
    except (ExnessConfigError, ExnessAPIError, ValueError, KeyError, TypeError):
        return None
    choices = []
    for timeframe in ("1m", "5m", "15m", "1h"):
        try:
            candles = _auto_live_candles(client, instrument, timeframe)
            interval = auto_live.INTERVALS[timeframe]
            age = int(time.time()) - int(candles[-1].timestamp)
            if age < interval or age > interval * 2:
                continue
            report = analyze(AnalyzeRequest(symbol=instrument, timeframe=timeframe, mode="forex", candles=candles),
                             source="Exness Trader API historical candles", live=False).model_dump()
            if auto_live.signal_blockers(report, min_score):
                continue
            # Prefer higher engine score; on ties prefer slower frames to reduce noise.
            rank = int(report.get("score", 0)) * 10 + {"1m": 0, "5m": 1, "15m": 2, "1h": 3}[timeframe]
            choices.append((rank, timeframe, candles, report))
        except (ExnessConfigError, ExnessAPIError, ValueError, KeyError, TypeError):
            continue
    if not choices:
        return None
    _, timeframe, candles, report = max(choices, key=lambda row: row[0])
    return timeframe, candles, report


def _auto_live_cycle() -> dict:
    """One evaluation pass. Safe to call repeatedly; acts at most once per closed candle."""
    st = auto_live.get_state()
    if st["armed"] != "1":
        return {"decision": "IDLE"}
    mode, instrument, timeframe = st["account_mode"], st["instrument"], st["timeframe"]
    # Keep an existing opportunity available until it is accepted, rejected, or expires.
    if st.get("pending_candidate"):
        try:
            pending = json.loads(st["pending_candidate"])
            if int(time.time()) <= int(pending.get("expires_at", 0)):
                return {"decision": "AWAITING_APPROVAL", "candidate": pending}
            auto_live.set_state(pending_candidate="", pending_expires_at="0", pending_candidate_id="")
        except (TypeError, ValueError):
            auto_live.set_state(pending_candidate="", pending_expires_at="0", pending_candidate_id="")
    now = datetime.now(timezone.utc).isoformat()

    def done(decision: str, reason: str, candle_ts: Optional[int] = None):
        fields = {"last_decision": decision, "last_reason": reason[:200], "last_run_at": now}
        if candle_ts is not None: fields["last_candle_ts"] = candle_ts
        auto_live.set_state(**fields)
        return {"decision": decision, "reason": reason}

    if mode not in {"demo", "real"}:
        auto_live.halt("invalid_account_mode")
        return {"decision": "HALTED", "reason": "invalid_account_mode"}
    blocked = _auto_live_flags(mode)
    if blocked:
        auto_live.halt(blocked); return {"decision": "HALTED", "reason": blocked}
    try:
        client = ExnessReadOnlyClient.from_profile(mode)
        precomputed_report = None
        scan_key = ""
        if st.get("scan_all") == "1":
            universe = _auto_scan_universe(client, mode)
            cursor = int(st.get("scan_cursor", "0")) % len(universe)
            batch_size = max(1, min(8, int(os.getenv("LIVE_AUTO_SCAN_BATCH_SIZE", "4"))))
            batch = [universe[(cursor + offset) % len(universe)] for offset in range(min(batch_size, len(universe)))]
            auto_live.set_state(scan_cursor=(cursor + len(batch)) % len(universe))
            ranked = []
            for candidate_instrument in batch:
                selected = _auto_scan_best_for_instrument(client, candidate_instrument, int(st["min_score"]))
                if selected is None:
                    continue
                candidate_tf, candidate_candles, candidate_report = selected
                rank = int(candidate_report.get("score", 0)) * 10 + {"1m": 0, "5m": 1, "15m": 2, "1h": 3}[candidate_tf]
                ranked.append((rank, candidate_instrument, candidate_tf, candidate_candles, candidate_report))
            if not ranked:
                return done("SCANNING", f"No eligible closed-bar signal in this batch; scanned {len(batch)} of {len(universe)} Exness instruments")
            _, selected_instrument, timeframe, candles, precomputed_report = max(ranked, key=lambda row: row[0])
            instrument = selected_instrument
            scan_key = f"{mode}:{instrument}:{timeframe}:{int(candles[-1].timestamp)}"
            if scan_key == st.get("last_scan_key", ""):
                return done("DUPLICATE_SKIPPED", "This instrument/timeframe candle was already evaluated")
            auto_live.set_state(instrument=instrument, timeframe=timeframe)
        else:
            candles = _auto_live_candles(client, instrument, timeframe)
        last_ts = int(candles[-1].timestamp)
        interval = auto_live.INTERVALS[timeframe]
        age = int(time.time()) - last_ts
        if age < interval: return done("WAIT", "latest_candle_not_confirmed_closed")
        if age > interval * 2: return done("STOP", "stale_market_data")
        if st.get("scan_all") != "1" and last_ts <= int(st["last_candle_ts"]): return {"decision": "DUPLICATE_SKIPPED"}
        snapshot = client.read_snapshot()
        try:
            equity = float((snapshot.get("account_state") or {}).get("equity"))
        except (TypeError, ValueError):
            equity = float("nan")
        try:
            max_loss = float(os.getenv("LIVE_AUTO_MAX_DAILY_LOSS_PCT", "2"))
            breached, updates = auto_live.daily_loss_breached(st, equity, max_loss)
        except ValueError:
            auto_live.halt("equity_unavailable_fail_closed"); return {"decision": "HALTED", "reason": "equity_unavailable_fail_closed"}
        if updates: auto_live.set_state(**updates)
        if breached:
            auto_live.halt("daily_loss_limit_reached"); return {"decision": "HALTED", "reason": "daily_loss_limit_reached"}
        positions = snapshot.get("positions", [])
        if not isinstance(positions, list): return done("BLOCKED", "snapshot_positions_unavailable", last_ts)
        if positions: return done("BLOCKED", "open_position_exists", last_ts)
        report = precomputed_report or analyze(AnalyzeRequest(symbol=instrument, timeframe=timeframe, mode="forex", candles=candles),
                         source="Exness Trader API historical candles", live=False).model_dump()
        reasons = auto_live.signal_blockers(report, int(st["min_score"]))
        if reasons: return done("BLOCKED", ",".join(reasons), last_ts)
        ai_name = st.get("ai_provider", "")
        if ai_name:  # AI can only VETO a signal the engine already accepted; it never creates or alters one
            snapshot_ai = {"symbol": instrument, "timeframe": timeframe, "engine_direction": report.get("direction"),
                           "score": report.get("score"), "quality": report.get("quality"), "regime": report.get("regime"),
                           "strategies": report.get("strategies"), "risk_notes": report.get("risk_notes"),
                           "indicators": {k: (report.get("indicator_values") or {}).get(k) for k in
                                          ("EMA_20", "EMA_50", "EMA_200", "RSI_14", "MACD", "ATR_14", "ADX_14")}}
            try:
                ai = asyncio.run(review_with_provider(ai_name, snapshot_ai))
            except Exception as exc:
                return done("BLOCKED", f"ai_review_error_fail_closed:{type(exc).__name__}", last_ts)
            if ai.get("status") != "ok":
                return done("BLOCKED", f"ai_review_unavailable_fail_closed:{ai.get('status')}", last_ts)
            if _ai_review_blocks_direction(str(report.get("direction", "")).upper(), ai.get("review", {})):
                return done("BLOCKED", "ai_review_veto:" + str(ai["review"].get("summary", ""))[:120], last_ts)
        conditions = client.read_instrument_conditions(instrument)
        category = str(conditions.get("category", "")).strip().lower()
        if conditions.get("trade_mode") != "enabled":
            return done("BLOCKED", "instrument_not_enabled_for_trading", last_ts)
        if "stock" in category or category in {"index", "indices"}:
            return done("BLOCKED", "instrument_category_not_supported_for_order_execution", last_ts)
        raw_candles = [{"open": c.open, "high": c.high, "low": c.low, "close": c.close} for c in candles]
        try:
            levels = auto_live.compute_levels(str(report["direction"]).upper(), raw_candles, conditions.get("point_digits"))
        except ValueError as exc:
            return done("BLOCKED", str(exc), last_ts)
        side = "buy" if str(report["direction"]).upper() == "BUY" else "sell"
        try:
            account_info = client.read_account()
            account_settings = account_info.get("settings", {}) if isinstance(account_info.get("settings"), dict) else {}
            lots, actual_notional = auto_live.volume_for_notional(
                st.get("position_value", "100.00"), levels["entry"], conditions,
                str(account_settings.get("currency", "")))
        except (ValueError, KeyError, TypeError) as exc:
            return done("BLOCKED", str(exc)[:180], last_ts)
        key = re.sub(r"[^A-Za-z0-9._~-]", "-", f"auto-{mode}-{instrument}-{timeframe}-{last_ts}-{side}")
        order_request = ExnessLiveOrderRequest(instrument=instrument, side=side, volume=lots,
                                               stop_loss_price=levels["stop_loss"],
                                               take_profit_price=levels["take_profit"],
                                               idempotency_key=key)
        # Stage an approval candidate, or execute immediately only when the user
        # has explicitly disabled per-trade approval in app settings.
        candidate_id = f"{mode}-{instrument}-{timeframe}-{last_ts}-{side}"
        candidate = {
            "candidate_id": candidate_id, "account_mode": mode, "instrument": instrument,
            "timeframe": timeframe, "side": side, "direction": str(report["direction"]).upper(),
            "score": int(report.get("score", 0)), "entry": levels["entry"],
            "stop_loss": levels["stop_loss"], "take_profit": levels["take_profit"],
            "volume": lots, "position_value": st.get("position_value", "100.00"),
            "calculated_notional": actual_notional, "candle_timestamp": last_ts,
            "created_at": int(time.time()), "expires_at": int(time.time()) + 120,
            "idempotency_key": key, "analysis_quality": report.get("quality", "unknown"),
            "regime": report.get("regime", "unknown"),
        }
        auto_live.set_state(last_candle_ts=last_ts, last_scan_key=scan_key or st.get("last_scan_key", ""))
        # Real-account orders ALWAYS require an explicit per-trade approval.
        # This is enforced server-side even if an old client sends approval=false.
        if mode == "real" or st.get("require_trade_approval", "1") == "1":
            auto_live.set_state(pending_candidate=json.dumps(candidate), pending_expires_at=candidate["expires_at"],
                                pending_candidate_id=candidate_id)
            return done("AWAITING_APPROVAL", f"{side} {instrument} {timeframe}; user approval required", last_ts) | {"candidate": candidate}

        # Demo-only automatic execution may follow the user's explicit setting.
        try:
            result = exness_live_open_position(order_request, mode, os.getenv("APP_CONFIG_TOKEN", "").strip())
        except HTTPException as exc:
            failures = int(st["failures"]) + 1
            auto_live.set_state(failures=failures)
            if failures >= 3:
                auto_live.halt(f"3_consecutive_order_failures: {exc.detail}")
            return done("ORDER_FAILED", str(exc.detail), last_ts)
        auto_live.set_state(failures=0, orders_sent=int(st["orders_sent"]) + 1,
                            pending_candidate="", pending_expires_at="0", pending_candidate_id="")
        return done("ORDER_SENT", f"{side} {instrument} {timeframe}; auto-approved by user setting", last_ts) | {"broker": result}
    except (ExnessConfigError, ExnessAPIError, ValueError, KeyError, TypeError) as exc:
        return done("ERROR", f"{type(exc).__name__}: {exc}")


@app.get("/exness/live/auto/status")
def exness_live_auto_status():
    st = auto_live.get_state()
    return {"armed": st["armed"] == "1", "account_mode": st["account_mode"], "instrument": st["instrument"],
            "timeframe": st["timeframe"], "scan_all_assets": st.get("scan_all", "0") == "1",
            "scan_cursor": int(st.get("scan_cursor", "0")), "scan_total": int(st.get("scan_total", "0")),
            "min_score": int(st["min_score"]), "position_value": st.get("position_value", "100.00"),
            "ai_provider": st["ai_provider"], "require_trade_approval": st.get("require_trade_approval", "1") == "1",
            "last_decision": st["last_decision"], "last_reason": st["last_reason"], "last_run_at": st["last_run_at"],
            "orders_sent": int(st["orders_sent"]), "consecutive_failures": int(st["failures"]),
            "halted_reason": st["halted_reason"],
            "pending_candidate": (json.loads(st["pending_candidate"]) if st.get("pending_candidate") else None),
            "limits": {"max_volume": "0.01", "max_open_positions": 1, "max_daily_orders": 3,
                       "max_daily_equity_loss_pct": float(os.getenv("LIVE_AUTO_MAX_DAILY_LOSS_PCT", "2"))},
            "demo_auto_allowed": _auto_live_flags("demo") is None,
            "real_auto_allowed": _auto_live_flags("real") is None,
            "note": "Positions are protected by exchange-side SL/TP. Stopping auto-trading does not close open positions."}


@app.post("/exness/live/auto/start")
def exness_live_auto_start(req: AutoLiveStartRequest,
                           x_live_trade_confirm: str = Header(default="", alias="X-Live-Trade-Confirm")):
    if req.account_mode not in {"demo", "real"}:
        raise HTTPException(422, "Select the saved Exness Demo or Real account profile")
    if req.timeframe not in auto_live.INTERVALS: raise HTTPException(422, "Supported timeframes: 1m, 5m, 15m, 1h")
    confirmation = os.getenv("APP_CONFIG_TOKEN", "").strip()
    if len(confirmation) < 32 or not hmac.compare_digest(x_live_trade_confirm, confirmation):
        raise HTTPException(403, "Explicit live-trade confirmation is required")
    blocked = _auto_live_flags(req.account_mode)
    if blocked: raise HTTPException(423, f"Auto-trading refused: {blocked}. Nothing was started.")
    try:
        if not exness_profile_status().get(req.account_mode, {}).get("configured"):
            raise HTTPException(422, f"{req.account_mode} Exness profile is not configured")
        from decimal import Decimal, InvalidOperation
        try:
            requested_value = Decimal(req.position_value)
        except InvalidOperation:
            raise HTTPException(422, "position_value must be a positive account-currency amount") from None
        if not requested_value.is_finite() or requested_value <= 0:
            raise HTTPException(422, "position_value must be a positive account-currency amount")
        profile_client = ExnessReadOnlyClient.from_profile(req.account_mode)
        scan_total = 0
        if req.scan_all_assets:
            universe = _auto_scan_universe(profile_client, req.account_mode)
            scan_total = len(universe)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except (ExnessConfigError, ExnessAPIError) as exc:
        raise HTTPException(502, str(exc)) from None
    if req.ai_provider:
        from ai_advisors import PROVIDERS as _AI_PROVIDERS
        if req.ai_provider not in _AI_PROVIDERS:
            raise HTTPException(422, "Unsupported ai_provider")
        if not os.getenv(_AI_PROVIDERS[req.ai_provider]["env"], "").strip():
            raise HTTPException(422, f"{req.ai_provider} API key is not configured on the backend; AI review not started")
    auto_live.set_state(armed="1", account_mode=req.account_mode, instrument=req.instrument.upper(),
                        timeframe=req.timeframe, min_score=req.min_score, position_value=req.position_value,
                        ai_provider=req.ai_provider, failures=0, halted_reason="", last_candle_ts=0, day="", day_equity="",
                        scan_all="1" if req.scan_all_assets else "0", scan_cursor=0, scan_total=scan_total, last_scan_key="",
                        require_trade_approval="1" if (req.account_mode == "real" or req.require_trade_approval) else "0",
                        pending_candidate="", pending_expires_at="0", pending_candidate_id="")
    return exness_live_auto_status()


class AutoLiveCandidateDecision(BaseModel):
    candidate_id: str = Field(min_length=8, max_length=160)


class AutoLiveApprovalModeRequest(BaseModel):
    require_trade_approval: bool


@app.post("/exness/live/auto/approval-mode")
def exness_live_auto_approval_mode(req: AutoLiveApprovalModeRequest,
                                  x_live_trade_confirm: str = Header(default="", alias="X-Live-Trade-Confirm")):
    """Change per-trade confirmation policy without starting or placing an order."""
    confirmation = os.getenv("APP_CONFIG_TOKEN", "").strip()
    if len(confirmation) < 32 or not hmac.compare_digest(x_live_trade_confirm, confirmation):
        raise HTTPException(403, "Explicit settings confirmation is required")
    st = auto_live.get_state()
    if st.get("armed") != "1":
        raise HTTPException(423, "Start the auto-trading engine before changing its confirmation policy")
    # Real mode cannot disable per-trade approval. Keep any pending candidate intact.
    if st.get("account_mode") == "real" and not req.require_trade_approval:
        raise HTTPException(423, "Real account requires explicit approval for every trade")
    auto_live.set_state(require_trade_approval="1" if req.require_trade_approval else "0")
    return {"updated": True, "require_trade_approval": req.require_trade_approval,
            "next_opportunity_policy": "approval_required" if req.require_trade_approval else "automatic_execution",
            "pending_candidate_cleared": True}


@app.get("/exness/live/auto/pending")
def exness_live_auto_pending():
    """Return the current unexpired trade candidate, if any; never sends an order."""
    st = auto_live.get_state()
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
    """Execute only the exact, unexpired candidate explicitly approved by the user."""
    st = auto_live.get_state()
    confirmation = os.getenv("APP_CONFIG_TOKEN", "").strip()
    if len(confirmation) < 32 or not hmac.compare_digest(x_live_trade_confirm, confirmation):
        raise HTTPException(403, "Explicit trade approval is required")
    if st.get("armed") != "1":
        raise HTTPException(423, "Auto-trading is stopped; no order was sent")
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
        snapshot = client.read_snapshot()
        if snapshot.get("positions"):
            raise HTTPException(409, "An open position already exists; no order was sent")
        conditions = client.read_instrument_conditions(candidate["instrument"])
        from exness_live import validate_instrument_volume, validate_price_precision
        validate_instrument_volume(candidate["volume"], conditions)
        validate_price_precision("stop_loss_price", candidate["stop_loss"], conditions)
        validate_price_precision("take_profit_price", candidate["take_profit"], conditions)
    except HTTPException:
        raise
    except (ExnessConfigError, ExnessAPIError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(502, f"Pre-trade recheck failed; no order was sent: {exc}") from None
    order = ExnessLiveOrderRequest(
        instrument=candidate["instrument"], side=candidate["side"], volume=candidate["volume"],
        stop_loss_price=candidate["stop_loss"], take_profit_price=candidate["take_profit"],
        idempotency_key=candidate["idempotency_key"])
    try:
        result = exness_live_open_position(order, mode, confirmation)
    except HTTPException:
        raise
    auto_live.set_state(pending_candidate="", pending_expires_at="0", pending_candidate_id="",
                        orders_sent=int(st["orders_sent"]) + 1, failures=0,
                        last_decision="ORDER_SENT", last_reason=f"user_approved:{candidate['candidate_id']}")
    return {"decision": "ORDER_SENT", "candidate_id": req.candidate_id, "broker": result}


@app.post("/exness/live/auto/reject")
def exness_live_auto_reject(req: AutoLiveCandidateDecision):
    st = auto_live.get_state()
    try:
        candidate = json.loads(st.get("pending_candidate", ""))
    except (TypeError, ValueError):
        return {"decision": "NO_PENDING_CANDIDATE"}
    if candidate.get("candidate_id") != req.candidate_id:
        raise HTTPException(409, "Candidate changed")
    auto_live.set_state(pending_candidate="", pending_expires_at="0", pending_candidate_id="",
                        last_decision="USER_REJECTED", last_reason="user_rejected_candidate")
    return {"decision": "REJECTED", "candidate_id": req.candidate_id}


@app.post("/exness/live/auto/stop")
def exness_live_auto_stop():
    """Kill switch: no confirmation needed, always allowed."""
    auto_live.halt("stopped_by_user")
    return exness_live_auto_status()


@app.post("/exness/live/auto/step")
def exness_live_auto_step():
    """Manual single cycle (the background loop calls the same function)."""
    return _auto_live_cycle()


_auto_live_task = None


@app.on_event("startup")
async def _auto_live_start_loop():
    global _auto_live_task
    # Fail closed after every server restart: disarm new entries and discard
    # stale approval prompts. Existing broker positions are NOT closed here.
    auto_live.set_state(
        armed="0",
        halted_reason="server_restarted_disarmed",
        pending_candidate="",
        pending_expires_at="0",
        pending_candidate_id="",
        last_decision="DISARMED",
        last_reason="Server restarted; explicit user start is required",
    )
    poll = max(10, int(os.getenv("LIVE_AUTO_POLL_SECONDS", "30")))
    async def loop():
        failure_count = 0
        retry_delay = 10
        while True:
            await asyncio.sleep(poll if failure_count == 0 else retry_delay)
            try:
                await asyncio.to_thread(_auto_live_cycle)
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


@app.get("/exness/paper/status")
def exness_paper_status():
    return auto_paper_status()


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
    require_auth = os.getenv("TSL_REQUIRE_AUTH", "").strip().lower() in {"1", "true", "yes", "on"}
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
        async with websockets.connect(ws_url, additional_headers=headers, open_timeout=12,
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
    require_auth = os.getenv("TSL_REQUIRE_AUTH", "").strip().lower() in {"1", "true", "yes", "on"}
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
        async with websockets.connect(ws_url, additional_headers=headers, open_timeout=12,
                                       close_timeout=3, ping_interval=20, proxy=None) as upstream:
            await upstream.send(_json.dumps({"id": f"tsl-{account_mode}-transactions", "subscribe": {
                "event": "transactions"}}, separators=(",", ":")))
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
    return {"version":"1.34.21","timeframes":["1m","5m","15m","1h"],
      "modes":["forex"],"risk_profile":"low",
            "strategies":["EMA trend","MACD momentum","RSI filter","Bollinger mean context","Stochastic filter","Pin Bar","Engulfing","Breakout/Retest context","Liquidity sweep heuristic","ADX regime filter","Supertrend","Ichimoku context","CCI momentum","Williams %R filter","Aroon trend","Donchian breakout","Keltner breakout","DeMarker pressure","Bulls/Bears Power","ROC momentum","Awesome Oscillator"],
      "indicator_calculation_endpoint":"indicator_values is included in POST /analyze responses",
      "vision_endpoint":"POST /vision/reconstruct (calibrated candidate OHLC); POST /analyze-screen (explicit user-confirmed, unverified screenshot OHLC; paper-only)",
      "safety_endpoints":["POST /safety/evaluate-signal"],
      "research_endpoints":["POST /research/backtest","GET /research/fixed-time-economics","GET /research/methods","POST /research/ml-ensemble","POST /research/walk-forward","POST /research/optuna-tune","POST /research/chronos2-forecast","POST /research/ttm-forecast","POST /research/foundation-forecast","POST /research/foundation-compare","POST /research/model-comparison","POST /research/forecast-evaluation","POST /research/forecast-oos-validation","POST /research/signal-robustness","GET /research/model-runtime/status","GET /research/model-runtime/preflight","POST /research/model-benchmark","POST /research/holt-forecast","POST /research/forecast-observations","PUT /research/forecast-observations/{forecast_id}/actual","GET /research/forecast-performance","POST /analysis/payout-economics","POST /analysis/market-regime","POST /analysis/signal-intelligence","POST /analysis/multi-timeframe","POST /risk/check","POST /research/monte-carlo-risk","POST /journal/trades","GET /journal/summary","GET /journal/export.csv","GET /journal/export.pdf","PUT /journal/trades/{trade_id}/outcome","GET /ai/providers","GET /models/registry","GET /research/ai-integration-audit","POST /research/ai-runtime-validation","POST /ai/configure","POST /ai/test","POST /ai/review","POST /monitor/analyze"],
      "data_policy":"Exness Trader API read-only account verification, instruments, historical candles and signed live tick WebSocket proxy are implemented; live connection requires backend credentials and is not claimed verified until tested; trading execution is disabled",
      "execution":"paper_only"}



@app.post("/screen/ocr-observation")
def screen_ocr_observation(payload: OcrObservationRequest):
    """Inspect user-approved OCR text only; never treats OCR text as OHLC candles."""
    if payload.capture_confirmed is not True:
        raise HTTPException(403, "User screen-capture consent is required")
    text = payload.ocr_text
    symbol_candidates = sorted(set(re.findall(r"\b[A-Z]{3}\s*/\s*[A-Z]{3}(?:\s*\(?OTC\)?)?\b", text, re.I)))
    timeframe_candidates = sorted(set(re.findall(r"(?i)\b(?:1m|5m|15m|1h|1\s*min(?:ute)?s?|5\s*min(?:ute)?s?|15\s*min(?:ute)?s?|1\s*hour)\b", text)))
    numeric_tokens = re.findall(r"(?<![A-Za-z])[-+]?\d{1,7}(?:[.,]\d{1,10})?(?![A-Za-z])", text)
    return {
        "status": "ocr_observation_received",
        "capture_confirmed": True,
        "captured_at": payload.captured_at,
        "text_characters": len(text),
        "text_lines": sum(1 for line in text.splitlines() if line.strip()),
        "numeric_token_count": len(numeric_tokens),
        "symbol_candidates": symbol_candidates[:10],
        "timeframe_candidates": timeframe_candidates[:10],
        "analysis_ready": False,
        "entry_signal": None,
        "market_classification": "otc" if re.search(r"\bOTC\b", text, re.I) else ("composite_or_synthetic" if re.search(r"quickler|boom|crash|composite|asia composite|europe composite", text, re.I) else "unverified_real_asset"),
        "required_next_step": "Provide at least 60 validated OHLC candles with strictly increasing timestamps from an authorized source; OCR text alone is not a candle feed. No entry alert may be generated from OCR text alone.",
        "privacy": "The API does not persist OCR text or return raw text. The Android client should send it only after an explicit user action.",
        "execution": "paper_only"
    }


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
            timeframe_seconds={"1m": 60, "5m": 300, "15m": 900, "1h": 3600}[payload.timeframe],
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
    result["execution"]="paper_only"
    return result

@app.post("/analyze", response_model=AnalysisResponse)
def analyze_endpoint(req: AnalyzeRequest):
    return analyze(req)

def _ai_review_blocks_direction(direction: str, review: dict) -> bool:
    """Conservative advisory gate: neutral/opposing bias, high risk or red flags block."""
    expected_bias = "bullish" if direction in {"CALL", "BUY"} else "bearish"
    return (review.get("bias") != expected_bias or review.get("risk_level") == "high"
            or bool(review.get("red_flags")))


@app.post("/monitor/analyze")
async def monitor_analyze(req: MonitorRequest):
    """Analyze the latest authenticated Exness MT5 bridge candles; paper-only."""
    symbol_text = req.symbol.strip()
    if re.search(r"\bOTC\b|quickler|boom|crash|composite", symbol_text, re.I):
        raise HTTPException(422, "OTC and composite feeds are not supported by the Exness MT5 monitor.")
    if req.market_class != "real_market":
        raise HTTPException(422, "Only verified real-market instruments are accepted; OTC and composite feeds are not supported.")
    if not MT5_LAST_INGEST or not MT5_LAST_CANDLES:
        raise HTTPException(503, "No Exness MT5 candles received yet")
    if symbol_text.upper() != str(MT5_LAST_INGEST.get("symbol", "")).upper() or req.timeframe != MT5_LAST_INGEST.get("timeframe"):
        raise HTTPException(409, "Requested symbol/timeframe does not match the latest Exness MT5 feed")
    receive_age = max(0, int(time.time()) - int(MT5_LAST_INGEST.get("received_at", 0)))
    if receive_age > 90:
        raise HTTPException(422, "Exness MT5 bridge data is stale; NO TRADE")
    candles = [Candle(**c) for c in MT5_LAST_CANDLES]
    request = AnalyzeRequest(symbol=req.symbol, timeframe=req.timeframe, mode=req.mode, candles=candles)
    latest = request.candles[-1].timestamp
    if latest is None:
        raise HTTPException(422, "MT5 candles lack timestamps; NO TRADE")
    period_seconds = {"1m":60,"5m":300,"15m":900,"1h":3600}[req.timeframe]
    age = datetime.now(timezone.utc).timestamp() - latest
    if age < -period_seconds or age > period_seconds * 3:
        raise HTTPException(422, "Exness MT5 candle data is stale or future-dated; NO TRADE")
    gaps = [b.timestamp - a.timestamp for a, b in zip(candles, candles[1:])]
    if any(g > period_seconds * 2 for g in gaps):
        raise HTTPException(422, "Exness MT5 candle history contains gaps; NO TRADE")
    result = analyze(request, source="Exness MT5 bridge", live=True)
    notify = result.quality == "accepted" and result.direction != "WAIT"
    ai_gate = {"requested": req.ai_review, "status": "not_requested", "reviews": []}
    if notify and req.ai_review:
        ai_gate["status"] = "skipped_not_configured"
        configured = [name for name, info in ai_provider_status().items()
                      if name in {"openai", "gemini"} and info.get("configured")]
        if configured:
            cache_key = f"{req.symbol.upper()}|{req.timeframe}|{result.direction}"
            cached = MONITOR_AI_CACHE.get(cache_key)
            now = time.time()
            if cached and now - cached[0] < 600:
                ai_gate = dict(cached[1])
                ai_gate["status"] = "cached_" + str(ai_gate.get("status", "reviewed"))
            else:
                snapshot = {
                    "symbol": req.symbol, "timeframe": req.timeframe, "mode": req.mode,
                    "engine_direction": result.direction, "score": result.score,
                    "quality": result.quality, "regime": result.regime,
                    "strategies": result.strategies, "risk_notes": result.risk_notes,
                    "indicators": {k: result.indicator_values.get(k) for k in
                                   ("EMA_20", "EMA_50", "EMA_200", "RSI_14", "MACD", "ATR_14", "ADX_14")}
                }
                reviews = []
                failed = False
                for provider_name in configured:
                    try:
                        review = await review_with_provider(provider_name, snapshot)
                        reviews.append(review)
                        if review.get("status") != "ok":
                            failed = True
                        elif _ai_review_blocks_direction(result.direction, review.get("review", {})):
                            failed = True
                    except Exception as exc:
                        reviews.append({"provider": provider_name, "status": "review_error",
                                        "error_type": type(exc).__name__})
                        failed = True
                ai_gate = {"requested": True, "status": "blocked" if failed else "reviewed_clear",
                           "reviews": reviews}
                MONITOR_AI_CACHE[cache_key] = (now, ai_gate)
            if ai_gate.get("status") not in {"reviewed_clear", "cached_reviewed_clear"}:
                notify = False
    signal_id = f"{req.symbol.upper()}|{req.timeframe}|{req.mode}|{result.direction}|{latest}"
    return {
        **result.model_dump(),
        "market_class": "real_market_exness_mt5",
        "provider": "Exness MetaTrader 5",
        "account_mode": MT5_LAST_INGEST.get("account_mode"),
        "latest_candle_timestamp": latest,
        "latest_price": candles[-1].close,
        "latest_candle_age_seconds": max(0, int(age)),
        "notify_candidate": notify,
        "ai_gate": ai_gate,
        "signal_id": signal_id,
        "notification_label": "إشارة تجريبية من بيانات Exness MT5 — Paper Trading فقط",
        "platform_quote_verified": True,
        "execution": "paper_only",
        "limitations": ["التحليل لا يضمن الربح", "لا ينفذ هذا الإصدار أوامر تداول", "تحقق من حالة الاتصال وحداثة الشموع قبل القرار"]
    }


class SignalRobustnessRequest(BaseModel):
    symbol: str = "UNKNOWN"
    timeframe: str = "1m"
    mode: str = "fixed_time"
    candles: List[Candle] = Field(min_length=100, max_length=2000)
    horizons: List[int] = Field(default_factory=lambda: [1, 2, 3, 5], min_length=1, max_length=6)
    max_origins: int = Field(default=120, ge=10, le=400)
    minimum_samples: int = Field(default=20, ge=5, le=200)

    @model_validator(mode="after")
    def validate_request(self):
        if self.timeframe not in INTERVALS:
            raise ValueError("Supported timeframes: 1m, 5m, 15m, 1h")
        if self.mode not in {"forex", "fixed_time"}:
            raise ValueError("mode must be forex or fixed_time")
        if not self.symbol.strip():
            raise ValueError("symbol cannot be blank")
        if any(type(h) is not int or not 1 <= h <= 12 for h in self.horizons) or len(set(self.horizons)) != len(self.horizons):
            raise ValueError("horizons must be unique integers from 1 to 12")
        _validate_request_candles(self.candles)
        return self


@app.post("/research/signal-robustness")
def research_signal_robustness(req: SignalRobustnessRequest):
    from signal_robustness import evaluate_signal_robustness
    try:
        return evaluate_signal_robustness(req.candles, req.symbol, req.timeframe, req.mode,
                                          req.horizons, req.max_origins, req.minimum_samples)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(422, str(exc))


class BacktestRequest(BaseModel):
    symbol: str = "UNKNOWN"
    timeframe: str = "1m"
    mode: str = "fixed_time"
    candles: List[Candle] = Field(min_length=100, max_length=2000)
    payout_rate: float = 0.80
    stake: float = 1.0
    fee_rate: float = 0.0
    monte_carlo_simulations: int = Field(default=500, ge=100, le=5000)

    @model_validator(mode="after")
    def validate_request(self):
        if self.timeframe not in INTERVALS:
            raise ValueError("Supported timeframes: 1m, 5m, 15m, 1h")
        if self.mode not in {"forex", "fixed_time"}:
            raise ValueError("mode must be forex or fixed_time")
        if not self.symbol.strip():
            raise ValueError("symbol cannot be blank")
        _validate_request_candles(self.candles)
        if not math.isfinite(self.payout_rate) or not math.isfinite(self.stake) or not math.isfinite(self.fee_rate):
            raise ValueError("Backtest economics must be finite numbers")
        return self

@app.post("/research/backtest")
def research_backtest(req: BacktestRequest):
    if req.timeframe not in INTERVALS:
        raise HTTPException(400, "Supported timeframes: 1m, 5m, 15m, 1h")
    # Enforce valid OHLC and strictly increasing timestamps before simulation.
    for c in req.candles:
        if c.high < max(c.open, c.close, c.low) or c.low > min(c.open, c.close, c.high):
            raise HTTPException(422, "Invalid OHLC candle geometry")
    ts = [c.timestamp for c in req.candles if c.timestamp is not None]
    if len(ts) > 1 and any(b <= a for a, b in zip(ts, ts[1:])):
        raise HTTPException(422, "Candle timestamps must be strictly increasing")
    report = run_backtest(req.candles, req.mode, req.payout_rate, req.stake, req.fee_rate, req.monte_carlo_simulations)
    report["symbol"] = req.symbol
    report["timeframe"] = req.timeframe
    return report

@app.get("/research/fixed-time-economics")
def research_fixed_time_economics(payout_rate: float = 0.80, fee_rate: float = 0.0):
    return breakeven_fixed_time(payout_rate, fee_rate)

@app.post("/analysis/payout-economics")
def payout_economics_endpoint(payload: Dict[str, Any]):
    try: return payout_economics(float(payload.get("payout_rate", 0.80)), payload.get("observed_win_rate"), float(payload.get("fee_rate", 0.0)), float(payload.get("stake", 1.0)))
    except (ValueError, TypeError) as exc: raise HTTPException(422, str(exc))

@app.post("/analysis/market-regime")
def market_regime_endpoint(req: AnalyzeRequest):
    return {"symbol":req.symbol,"timeframe":req.timeframe,**classify_regime(req.candles)}

@app.post("/analysis/multi-timeframe")
def multi_timeframe_endpoint(req: MultiTimeframeRequest):
    results={}
    for tf, candles in req.candles_by_timeframe.items():
        results[tf]=analyze(AnalyzeRequest(symbol=req.symbol,timeframe=tf,mode=req.mode,candles=candles),source="user_supplied_multi_timeframe",live=False).model_dump()
    primary=results[req.primary_timeframe]
    def up(d): return d in {"CALL","BUY"}
    ranks={"1m":1,"5m":2,"15m":3,"1h":4}
    primary_dir=primary["direction"]
    higher=[(tf,r["direction"]) for tf,r in results.items() if ranks[tf]>ranks[req.primary_timeframe] and r["direction"]!="WAIT"]
    higher_signs={up(d) for _,d in higher}
    conflicts=len(higher_signs)>1
    higher_conflict=bool(higher and primary_dir!="WAIT" and any(up(d)!=up(primary_dir) for _,d in higher))
    blocked=conflicts or higher_conflict or primary_dir=="WAIT"
    return {"symbol":req.symbol,"primary_timeframe":req.primary_timeframe,"direction":"WAIT" if blocked else primary_dir,"quality":"rejected" if blocked else primary["quality"],"decision":"NO_TRADE" if blocked else "PAPER_SIGNAL","conflict":conflicts or higher_conflict,"timeframe_results":results,"reasons":["تضارب بين الفريمات؛ لا تداول" if conflicts or higher_conflict else "الفريم الأساسي لم ينتج إشارة" if primary_dir=="WAIT" else "توافق الفريمات؛ تظل الإشارة تجريبية فقط"],"execution":"paper_only"}

@app.post("/risk/check")
def risk_check_endpoint(req: RiskCheckRequest):
    try:return risk_decision(req.day_pnl,req.loss_streak,req.trades_today,req.daily_loss_limit,req.max_loss_streak,req.max_trades)
    except ValueError as exc:raise HTTPException(422,str(exc))

@app.post("/journal/trades")
def journal_add_endpoint(req: JournalTradeRequest):
    try:return add_trade(req.model_dump())
    except ValueError as exc:raise HTTPException(422,str(exc))

@app.get("/journal/trades")
def journal_list_endpoint(limit: int=500, symbol: Optional[str]=None, timeframe: Optional[str]=None, otc: Optional[bool]=None):
    try:return {"trades":list_trades(limit,symbol,timeframe,otc),"execution":"paper_only"}
    except ValueError as exc:raise HTTPException(422,str(exc))

@app.get("/journal/summary")
def journal_summary_endpoint(limit: int=5000):
    try:
        rows=list_trades(limit)
        return {"count":len(rows),"groups":journal_stats(rows),"execution":"paper_only"}
    except ValueError as exc:raise HTTPException(422,str(exc))

@app.get("/journal/export.csv")
def journal_export_csv_endpoint(limit: int=5000):
    try: data=journal_csv(list_trades(limit))
    except ValueError as exc:raise HTTPException(422,str(exc))
    return Response(content=data,media_type="text/csv; charset=utf-8",headers={"Content-Disposition":"attachment; filename=trade_signal_lab_journal.csv"})

@app.put("/journal/trades/{trade_id}/outcome")
def journal_update_outcome_endpoint(trade_id: int, payload: Dict[str, Any]):
    try: return update_trade_outcome(trade_id, str(payload.get("outcome", "")), float(payload.get("pnl", 0)))
    except (ValueError, TypeError) as exc: raise HTTPException(422, str(exc))

@app.get("/journal/export.pdf")
def journal_export_pdf_endpoint(limit: int=500):
    try: data=journal_pdf(list_trades(limit))
    except ValueError as exc: raise HTTPException(422, str(exc))
    return Response(content=data,media_type="application/pdf",headers={"Content-Disposition":"attachment; filename=trade_signal_lab_journal.pdf"})

@app.post("/research/monte-carlo-risk")
def monte_carlo_risk_endpoint(req: MonteCarloRiskRequest):
    try:return monte_carlo_risk(req.trade_returns,req.starting_balance,req.simulations,req.trades_per_path,req.seed)
    except ValueError as exc:raise HTTPException(422,str(exc))

@app.get("/models/registry")
def models_registry_endpoint():
    """Report integrated vs research-only model components without loading weights."""
    return model_registry(ai_provider_status())


@app.get("/research/ai-integration-audit")
def ai_integration_audit_endpoint():
    """Offline audit of AI adapters, optional packages, weights and provider configuration."""
    return ai_integration_audit()


@app.post("/research/ai-runtime-validation")
def ai_runtime_validation_endpoint():
    """Run local smoke tests using synthetic candles and cached weights only; no downloads."""
    from ai_runtime_validation import run_ai_runtime_validation
    return run_ai_runtime_validation()


@app.post("/research/ml-ensemble")
def ml_ensemble_endpoint(req: AnalyzeRequest):
    """Optional local ML experiment with a strict chronological holdout; never emits a trade order."""
    try:
        from ml_research import run_ml_research
        report=run_ml_research(req.candles)
        return {"symbol":req.symbol,"timeframe":req.timeframe,"mode":req.mode,
                "execution":"paper_only","research":report}
    except RuntimeError as exc:
        raise HTTPException(503,str(exc))
    except ValueError as exc:
        raise HTTPException(422,str(exc))


@app.post("/research/walk-forward")
def walk_forward_research_endpoint(req: AnalyzeRequest):
    """Expanding-window model benchmark; informational only and paper-only."""
    try:
        from ml_research import run_walk_forward_research
        report=run_walk_forward_research(req.candles)
        return {"symbol":req.symbol,"timeframe":req.timeframe,"mode":req.mode,
                "execution":"paper_only","research":report}
    except RuntimeError as exc:
        raise HTTPException(503,str(exc))
    except ValueError as exc:
        raise HTTPException(422,str(exc))


class OptunaTuneRequest(AnalyzeRequest):
    trials: int = Field(default=12, ge=5, le=30)


@app.post("/research/optuna-tune")
def optuna_tune_endpoint(req: OptunaTuneRequest):
    """Nested chronological hyperparameter tuning; research-only and paper-only."""
    try:
        from ml_research import run_optuna_tuning
        report=run_optuna_tuning(req.candles, trials=req.trials)
        return {"symbol":req.symbol,"timeframe":req.timeframe,"mode":req.mode,
                "execution":"paper_only","research":report}
    except RuntimeError as exc:
        raise HTTPException(503,str(exc))
    except ValueError as exc:
        raise HTTPException(422,str(exc))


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
        market_regime=regime)


class FoundationForecastRequest(AnalyzeRequest):
    model_id: str
    prediction_length: int = Field(default=3, ge=1, le=12)
    record_observation: bool = False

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
                "execution":"paper_only","research":report,"observation":observation}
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
            "execution":"paper_only","signal_generation":False,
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
                "execution":"paper_only","research":report,"observation":observation}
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
                "execution":"paper_only","research":report,"observation":observation}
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
                "execution": "paper_only", "research": report, "observation": observation}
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
    """Reconstruct candidate OHLC from a user-calibrated screenshot; paper-only."""
    try:
        from candle_vision import reconstruct_candles
        return reconstruct_candles(**req.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except ImportError as exc:
        raise HTTPException(503, "Screenshot vision dependencies are unavailable") from exc


class ForecastEvaluationRequest(AnalyzeRequest):
    horizon: int = Field(default=1, ge=1, le=12)
    max_origins: int = Field(default=8, ge=3, le=20)
    include_foundation_models: bool = False

    @model_validator(mode="after")
    def validate_evaluation_history(self):
        minimum = 512 if self.include_foundation_models else 40
        if len(self.candles) < minimum + self.horizon + 3:
            raise ValueError(f"At least {minimum + self.horizon + 3} candles are required")
        return self


class OOSValidationRequest(AnalyzeRequest):
    horizon: int = Field(default=1, ge=1, le=12)
    train_fraction: float = Field(default=0.70, ge=0.60, le=0.85)
    max_origins: int = Field(default=20, ge=3, le=30)

    @model_validator(mode="after")
    def validate_oos_history(self):
        if len(self.candles) < 60 + self.horizon:
            raise ValueError(f"At least {60 + self.horizon} candles are required")
        return self


@app.post("/research/forecast-oos-validation")
def forecast_oos_validation_endpoint(req: OOSValidationRequest):
    """Chronological untouched-holdout validation; never promotes or executes models."""
    try:
        from oos_validation import run_oos_validation
        report = run_oos_validation(req.candles, req.timeframe, req.horizon,
                                    req.train_fraction, req.max_origins)
        return {"symbol": req.symbol, "timeframe": req.timeframe, "mode": req.mode,
                "execution": "paper_only", "research": report}
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.post("/research/forecast-evaluation")
def forecast_evaluation_endpoint(req: ForecastEvaluationRequest):
    """Score rolling-origin forecasts against subsequently observed candles."""
    try:
        from forecast_evaluation import run_forecast_evaluation
        report = run_forecast_evaluation(req.candles, req.timeframe, req.horizon,
                                         req.max_origins, req.include_foundation_models)
        return {"symbol": req.symbol, "timeframe": req.timeframe, "mode": req.mode,
                "execution": "paper_only", "research": report}
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))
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
    """Persist a paper forecast for later scoring against its observed close."""
    try:
        from forecast_monitor import record_forecast
        row = record_forecast(**req.model_dump())
        return {"observation": row, "execution": "paper_only"}
    except (ValueError, OSError) as exc:
        raise HTTPException(422, str(exc))


@app.put("/research/forecast-observations/{forecast_id}/actual")
def resolve_forecast_observation(forecast_id: int, req: ForecastActualRequest):
    """Attach the subsequently observed close; each observation resolves once."""
    try:
        from forecast_monitor import resolve_forecast
        return {"observation": resolve_forecast(forecast_id, req.actual_close),
                "execution": "paper_only"}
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
                         recent_window: int = 20):
    """Return forecast accuracy, regime breakdowns, and UTC daily/weekly reports."""
    if timeframe is not None and timeframe not in INTERVALS:
        raise HTTPException(422, "Unsupported timeframe")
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
                                  limit=limit,
                                  minimum_samples=minimum_samples, recent_window=recent_window)
    except (ValueError, OSError) as exc:
        raise HTTPException(503, str(exc))


class UnifiedModelComparisonRequest(AnalyzeRequest):
    trials: int = Field(default=5, ge=5, le=10)
    prediction_length: int = Field(default=3, ge=1, le=12)

    @model_validator(mode="after")
    def validate_comparison_history(self):
        if len(self.candles) < 520:
            raise ValueError("Unified comparison requires at least 520 chronological candles")
        return self


@app.post("/research/model-comparison")
def unified_model_comparison_endpoint(req: UnifiedModelComparisonRequest):
    """Run chronological classification research and optional price forecasts side by side.

    Classification scores and price forecast errors are different tasks and are
    intentionally reported in separate sections rather than ranked together.
    """
    from ml_research import run_ml_research, run_walk_forward_research, run_optuna_tuning
    result = {"symbol":req.symbol,"timeframe":req.timeframe,"mode":req.mode,
              "execution":"paper_only","classification_track":{},"price_forecast_track":{},
              "comparison_policy":"Never rank classification probabilities against price-forecast errors; no live model promotion."}
    for key, runner in (
        ("holdout", lambda: run_ml_research(req.candles)),
        ("walk_forward", lambda: run_walk_forward_research(req.candles)),
        ("optuna", lambda: run_optuna_tuning(req.candles, trials=req.trials)),
    ):
        try:
            result["classification_track"][key] = {"availability":"available", "report":runner()}
        except RuntimeError as exc:
            result["classification_track"][key] = {"availability":"not_available", "reason":str(exc)}
        except ValueError as exc:
            result["classification_track"][key] = {"availability":"not_evaluated", "reason":str(exc)}

    forecast = result["price_forecast_track"]
    forecast["naive_baselines"] = {
        "last_value": {"method":"repeat_last_close","forecast":float(req.candles[-1].close)},
        "recent_drift": {"method":"repeat_last_one_candle_change",
            "forecast":float(req.candles[-1].close + (req.candles[-1].close-req.candles[-2].close)*req.prediction_length)},
        "note":"Snapshot baselines only; true out-of-sample error needs future observed candles."}
    for key, module_name, function_name in (
        ("damped_holt", "holt_forecast", "run_holt_forecast"),
        ("ttm", "ttm_research", "run_ttm_forecast"),
        ("chronos2", "chronos2_research", "run_chronos2_forecast"),
    ):
        try:
            module = __import__(module_name, fromlist=[function_name])
            forecast[key] = getattr(module, function_name)(req.candles, req.timeframe, req.prediction_length)
            forecast[key]["availability"] = "available"
        except RuntimeError as exc:
            forecast[key] = {"availability":"not_available", "reason":str(exc), "execution":"paper_only"}
        except ValueError as exc:
            forecast[key] = {"availability":"not_evaluated", "reason":str(exc), "execution":"paper_only"}
    forecast["dependency_free_baselines"] = {
        "last_value": float(req.candles[-1].close),
        "recent_drift": float(req.candles[-1].close + (req.candles[-1].close-req.candles[-2].close)*req.prediction_length),
        "median_return_drift": "available_in_rolling_origin_evaluation",
        "damped_trend": "available_in_rolling_origin_evaluation",
        "ema_momentum": "available_in_rolling_origin_evaluation",
    }
    forecast["evaluation_note"] = "Forecast model outputs are snapshots, not scored forecasts. Score MAE/sMAPE/directional accuracy only after future candles arrive; no fabricated ground truth is used."
    return result


def _persist_provider_key(provider: str, api_key: str, model: str | None = None) -> None:
    """Persist a provider key/model in backend/.env without returning or logging secrets."""
    env_path = Path(__file__).with_name(".env")
    env_path.parent.mkdir(parents=True, exist_ok=True)
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    provider_settings = {
        "openai": ("OPENAI_API_KEY", "OPENAI_MODEL", "gpt-6.2-astra"),
        "gemini": ("GEMINI_API_KEY", "GEMINI_MODEL", "gemini-3.8-flash"),
        "anthropic": ("ANTHROPIC_API_KEY", "ANTHROPIC_MODEL", "claude-sonnet-4-6"),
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


@app.get("/ai/providers")
def ai_providers_endpoint():
    """Show optional AI providers without exposing API keys."""
    return {"providers": ai_provider_status(), "role": "independent_advisory_review_only",
            "keys_location": "backend/.env", "keys_exposed": False,
            "configuration_available": len(os.getenv("APP_CONFIG_TOKEN", "").strip()) >= 32,
            "note": "LLM reviews cannot create, modify, or override a trading signal."}


@app.post("/ai/configure")
async def ai_configure_endpoint(request: Request, x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """Configure a provider from the mobile app; requires a server-side admin token.
    Parse the secret manually so validation errors never echo an API key back to the client.
    """
    expected = os.getenv("APP_CONFIG_TOKEN", "").strip()
    if len(expected) < 32:
        raise HTTPException(503, "In-app key setup is disabled. Set a random APP_CONFIG_TOKEN of at least 32 characters in backend/.env.")
    if not hmac.compare_digest(x_admin_token, expected):
        raise HTTPException(403, "Invalid app configuration token")
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(400, "Invalid configuration request")
    provider = payload.get("provider") if isinstance(payload, dict) else None
    api_key = payload.get("api_key") if isinstance(payload, dict) else None
    if provider not in {"openai", "gemini", "anthropic"} or not isinstance(api_key, str):
        raise HTTPException(422, "Choose OpenAI, Gemini, or Anthropic and provide a valid API key")
    if not 20 <= len(api_key) <= 512 or api_key != api_key.strip() or any(ch.isspace() for ch in api_key):
        raise HTTPException(422, "API key format is invalid; the submitted value is not echoed for safety")
    model = payload.get("model")
    if model is None:
        model = {"openai": "gpt-6.2-astra", "gemini": "gemini-3.8-flash", "anthropic": "claude-sonnet-4-6"}[provider]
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
    probe = {"symbol": "CONNECTION_TEST", "timeframe": "1m", "mode": "test",
             "engine_direction": "WAIT", "engine_score": 0, "quality": "test",
             "regime": "unknown", "indicators": {}, "risk_notes": ["Connectivity test only"],
             "data_source": "synthetic_test", "is_live_data": False}
    try:
        result = await review_with_provider(req.provider, probe)
    except Exception as exc:
        return {"provider": req.provider, "connected": False, "status": "connection_failed",
                "message": "Provider request failed. Check key, model, quota and server network."}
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
    reviews=[]
    for provider in req.providers:
        try:
            reviews.append(await review_with_provider(provider,snapshot))
        except (ValueError, httpx.HTTPError, json.JSONDecodeError):
            reviews.append({"provider":provider,"status":"unavailable_or_invalid_response"})
    valid=[x.get("review") for x in reviews if x.get("status")=="ok" and x.get("review")]
    # A disagreement or a high-risk assessment can only make the result more conservative.
    high_risk=any(x.get("risk_level")=="high" for x in valid)
    biases={x.get("bias") for x in valid}
    disagreement=len(biases)>1
    expected_bias = "bullish" if result.direction in {"CALL", "BUY"} else "bearish" if result.direction in {"PUT", "SELL"} else "neutral"
    engine_disagreement = any(x.get("bias") not in {"neutral", expected_bias} for x in valid)
    advisory_stop=high_risk or disagreement or engine_disagreement or any(x.get("bias")=="neutral" for x in valid)
    return {"engine_analysis":result.model_dump(),"ai_reviews":reviews,
            "ai_consensus":{"available_reviews":len(valid),"biases":sorted(biases),
                            "disagreement":disagreement,"engine_disagreement":engine_disagreement,
                            "advisory_stop":advisory_stop,
                            "effect":"may recommend WAIT only; never upgrades or overrides engine signal"},
            "raw_candles_sent_to_ai":False,"execution":"paper_only",
            "disclaimer":"LLMs can hallucinate and are not calibrated trading predictors. AI output is advisory, not a probability of profit."}


class ModelBenchmarkRequest(AnalyzeRequest):
    horizon: int = Field(default=1, ge=1, le=12)
    windows: int = Field(default=5, ge=1, le=20)
    enable_foundation_models: bool = False


@app.post("/research/model-benchmark")
def model_benchmark_endpoint(req: ModelBenchmarkRequest):
    """Leakage-aware rolling-origin benchmark; foundation models require explicit opt-in."""
    try:
        from model_benchmark import run_rolling_origin_benchmark
        report = run_rolling_origin_benchmark(
            req.candles, req.timeframe, req.horizon, req.windows, req.enable_foundation_models)
        return {"symbol": req.symbol, "timeframe": req.timeframe, "mode": req.mode,
                "execution": "paper_only", "research": report}
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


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


@app.post("/research/data-validation/csv")
async def validate_market_data_csv(request: Request, symbol: str, timeframe: str,
                                   source: str, timezone_name: str = "UTC"):
    """Validate caller-supplied OHLC CSV; never treats it as a verified broker feed."""
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in {"text/csv", "text/plain", "application/octet-stream"}:
        raise HTTPException(status_code=415, detail="Send the CSV body with Content-Type: text/csv")
    raw = await request.body()
    if len(raw) > 8 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="CSV exceeds the 8 MiB validation limit")
    try:
        csv_text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="CSV must be UTF-8 encoded")
    try:
        report = validate_ohlc_csv(csv_text, symbol=symbol, timeframe=timeframe,
                                   source=source, timezone_name=timezone_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"validation": report, "execution": "paper_only"}


@app.get("/research/methods")
def research_methods():
    return {
        "implemented_signal_families": [
            "EMA/SMA/WMA trend alignment", "MACD momentum", "RSI and Stochastic oscillators",
            "Bollinger mean context", "ADX regime filter", "ATR volatility filter",
            "Pin Bar and Engulfing candle patterns", "20-candle breakout and liquidity-sweep heuristics",
            "Ichimoku cloud context", "Supertrend approximation", "Aroon trend",
            "CCI, ROC, Momentum, DeMarker and Williams %R", "Awesome Oscillator",
            "Donchian and Keltner channel breakouts", "Bulls/Bears Power", "volume confirmation when supplied"
        ],
        "research_methods": ["chronological expanding-window backtest", "70/30 chronological holdout", "three-fold walk-forward replay", "nested Optuna chronological tuning", "Chronos-2 zero-shot price forecasting (optional research-only)", "IBM Granite TinyTimeMixer zero-shot forecasting (optional research-only)", "unified classification/forecast research comparison", "rolling-origin forecast evaluation with MAE/sMAPE/directional accuracy", "chronological untouched-holdout forecast validation with directional bias diagnostics", "multi-horizon signal robustness with regime, false/late signal and abstention diagnostics", "holdout trade bootstrap Monte Carlo for Fixed Time", "payout break-even and expectancy", "market regime classification", "multi-timeframe conflict gate", "daily loss, loss-streak and max-trades stop", "local SQLite paper journal", "CSV journal export", "OHLC CSV provenance and data-quality validation", "multi-expiry signal robustness and market-regime stress diagnostics", "Monte Carlo return-path stress test", "fixed-stake paper PnL for Fixed Time", "drawdown, consecutive-loss and profit-factor reporting"],
        "not_implemented_or_not_claimed": [
            "guaranteed-profit strategy", "martingale or loss-doubling", "unverified arbitrage", 
            "Moon Phase as predictive edge", "confirmed ZigZag signals", "verified broker OTC feed", "automated news blackout without a licensed, timestamped news feed", "chart-image OHLC reconstruction without calibrated chart geometry",
            "broker account automation or order placement"
        ],
        "execution": "paper_only"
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
        "execution": "paper_only",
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
            raise ValueError("Supported timeframes: 1m, 5m, 15m, 1h")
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

@app.get("/research/optimized-engine-settings")
def optimized_engine_settings_endpoint():
    """Return the latest versioned, paper-only historical optimizer settings for the Android client."""
    path = Path("/app/data/tsl-ml-runtime/engine-state/optimized-settings/optimized-engine-settings.json")
    if not path.is_file():
        return {"status": "NOT_AVAILABLE", "version": 0, "timeframes": {},
                "fallback": {"paper_only": True, "live_trading_enabled": False}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        data["live_trading_enabled"] = False
        return data
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(503, "Optimized engine settings are unavailable: " + str(exc))

