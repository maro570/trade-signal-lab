"""Auto-live Exness trading state + pure risk logic. Orders are sent by main.py through the
existing guarded open-position path; this module never talks to the broker."""
from __future__ import annotations
import math, os, sqlite3
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

INTERVALS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}
DEFAULTS = {"armed": "0", "account_mode": "demo", "instrument": "EURUSD", "timeframe": "5m",
            "min_score": "90", "volume": "0.01", "last_candle_ts": "0", "failures": "0",
            "halted_reason": "", "last_decision": "", "last_reason": "", "last_run_at": "",
            "day": "", "day_equity": "", "orders_sent": "0", "ai_provider": ""}


def _db() -> sqlite3.Connection:
    base = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    path = Path(os.getenv("TSL_AUTO_LIVE_DB_PATH", str(base / "auto_live.sqlite3")))
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=10, isolation_level=None)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE IF NOT EXISTS auto_live_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    return con


def get_state() -> dict[str, str]:
    con = _db()
    try:
        state = dict(DEFAULTS)
        state.update({k: v for k, v in con.execute("SELECT key,value FROM auto_live_state")})
        return state
    finally:
        con.close()


def set_state(**values: Any) -> None:
    con = _db()
    try:
        for key, value in values.items():
            if key not in DEFAULTS:
                raise KeyError(key)
            con.execute("INSERT INTO auto_live_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (key, str(value)))
    finally:
        con.close()


def halt(reason: str) -> None:
    set_state(armed="0", halted_reason=reason[:200])


def atr(candles: list[dict[str, float]], period: int = 14) -> float:
    rows = candles[-(period + 1):]
    trs = []
    for i, c in enumerate(rows):
        prev = float(rows[i - 1]["close"]) if i else float(c["close"])
        trs.append(max(c["high"] - c["low"], abs(c["high"] - prev), abs(c["low"] - prev)))
    return sum(trs[-period:]) / min(period, len(trs))


def compute_levels(direction: str, candles: list[dict[str, float]], digits: int) -> dict[str, str]:
    """ATR-based SL (1.5x) and TP (2.0x), quantized to the instrument's price digits."""
    if direction not in {"BUY", "SELL"}:
        raise ValueError("direction must be BUY or SELL")
    if not isinstance(digits, int) or not 0 <= digits <= 12:
        raise ValueError("invalid point_digits")
    entry = float(candles[-1]["close"])
    a = atr(candles)
    if not math.isfinite(a) or a <= 0 or not math.isfinite(entry) or entry <= 0:
        raise ValueError("invalid_atr_or_entry")
    if a / entry > 0.02:
        raise ValueError("volatility_too_high")
    sign = 1 if direction == "BUY" else -1
    q = Decimal(1).scaleb(-digits)
    def fmt(x: float) -> str:
        return str(Decimal(repr(x)).quantize(q, rounding=ROUND_HALF_UP))
    sl, tp = fmt(entry - sign * 1.5 * a), fmt(entry + sign * 2.0 * a)
    if Decimal(sl) <= 0 or Decimal(tp) <= 0 or sl == tp:
        raise ValueError("invalid_levels")
    return {"entry": fmt(entry), "stop_loss": sl, "take_profit": tp}


def signal_blockers(analysis: dict[str, Any], min_score: int) -> list[str]:
    out = []
    if str(analysis.get("direction", "WAIT")).upper() not in {"BUY", "SELL"}: out.append("no_directional_signal")
    if int(analysis.get("score", 0) or 0) < min_score: out.append("score_below_threshold")
    if str(analysis.get("quality", "rejected")) != "accepted": out.append("analysis_quality_not_accepted")
    if str(analysis.get("regime", "unknown")) != "trend": out.append("market_regime_not_trending")
    return out


def daily_loss_breached(state: dict[str, str], equity: float, max_loss_pct: float, now: datetime | None = None) -> tuple[bool, dict[str, str]]:
    """Fail closed: needs a finite positive equity. Returns (breached, state_updates)."""
    if not math.isfinite(equity) or equity <= 0:
        raise ValueError("equity_unavailable")
    today = (now or datetime.now(timezone.utc)).date().isoformat()
    updates: dict[str, str] = {}
    if state.get("day") != today or not state.get("day_equity"):
        updates = {"day": today, "day_equity": repr(equity)}
        return False, updates
    base = float(state["day_equity"])
    return equity <= base * (1 - max_loss_pct / 100.0), updates
