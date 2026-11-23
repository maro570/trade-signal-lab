"""Automatic Exness-fed paper execution simulator. Never sends broker orders."""
from __future__ import annotations
import json, math, os, sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DB_PATH = Path(os.getenv("TSL_AUTO_PAPER_DB_PATH", str(Path(__file__).parent / "data" / "auto_paper.sqlite3")))
INTERVALS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("""CREATE TABLE IF NOT EXISTS paper_positions (
      id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, timeframe TEXT NOT NULL,
      direction TEXT NOT NULL, entry REAL NOT NULL, stop_loss REAL NOT NULL, take_profit REAL NOT NULL,
      stake REAL NOT NULL, status TEXT NOT NULL, opened_at TEXT NOT NULL,
      opened_candle_ts INTEGER NOT NULL, closed_at TEXT, exit_price REAL, pnl REAL NOT NULL DEFAULT 0,
      close_reason TEXT, closed_candle_ts INTEGER, fingerprint TEXT NOT NULL UNIQUE)""")
    # Forward-compatible migration for databases created by earlier app builds.
    columns = {row["name"] for row in con.execute("PRAGMA table_info(paper_positions)").fetchall()}
    if "closed_candle_ts" not in columns:
        con.execute("ALTER TABLE paper_positions ADD COLUMN closed_candle_ts INTEGER")
    con.execute("""CREATE TABLE IF NOT EXISTS auto_paper_state (
      key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS paper_decisions (
      id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, timeframe TEXT NOT NULL,
      candle_ts INTEGER NOT NULL, decision TEXT NOT NULL, reason TEXT NOT NULL,
      created_at TEXT NOT NULL, UNIQUE(symbol,timeframe,candle_ts))""")
    con.commit()
    return con


def _atr(candles: list[dict[str, Any]], period: int = 14) -> float:
    rows = candles[-(period + 1):]
    trs = []
    for i, c in enumerate(rows):
        prev = float(rows[i-1]["close"]) if i else float(c["close"])
        trs.append(max(float(c["high"])-float(c["low"]), abs(float(c["high"])-prev), abs(float(c["low"])-prev)))
    return sum(trs[-period:]) / min(period, len(trs))


def _risk_stats(con, now: datetime):
    day = now.date().isoformat()
    opened = con.execute("SELECT COUNT(*) n FROM paper_positions WHERE substr(opened_at,1,10)=?", (day,)).fetchone()["n"]
    pnl = con.execute("SELECT COALESCE(SUM(pnl),0) p FROM paper_positions WHERE substr(closed_at,1,10)=?", (day,)).fetchone()["p"]
    recent = con.execute("SELECT pnl FROM paper_positions WHERE status='closed' ORDER BY closed_at DESC,id DESC LIMIT 20").fetchall()
    streak = 0
    for row in recent:
        if float(row["pnl"]) < 0: streak += 1
        else: break
    open_count = con.execute("SELECT COUNT(*) n FROM paper_positions WHERE status='open'").fetchone()["n"]
    return {"trades_today": int(opened), "pnl_today_units": float(pnl), "loss_streak": streak, "open_positions": int(open_count)}


def run_step(*, symbol: str, timeframe: str, analysis: dict[str, Any], candles: list[dict[str, Any]], now_ts: int,
             min_score: int = 90, stake_units: float = 1.0, daily_loss_limit_units: float = 3.0,
             max_trades_per_day: int = 3, max_loss_streak: int = 2,
             session_started_at: int | None = None, session_duration_minutes: int = 240,
             loss_action: str = "stop_session") -> dict[str, Any]:
    if timeframe not in INTERVALS: raise ValueError("unsupported timeframe")
    if not symbol or len(candles) < 60: raise ValueError("symbol and at least 60 candles are required")
    if not isinstance(min_score, int) or not 50 <= min_score <= 100 or not math.isfinite(stake_units) or not 0 < stake_units <= 10:
        raise ValueError("invalid paper execution settings")
    if not math.isfinite(daily_loss_limit_units) or not 0 < daily_loss_limit_units <= 100:
        raise ValueError("invalid daily loss limit")
    if not isinstance(max_trades_per_day, int) or not 1 <= max_trades_per_day <= 100:
        raise ValueError("max trades per session must be between 1 and 100")
    if not isinstance(session_duration_minutes, int) or not 1 <= session_duration_minutes <= 1440:
        raise ValueError("session duration must be between 1 and 1440 minutes")
    if loss_action not in {"stop_session", "pause_one_candle", "half_stake"}:
        raise ValueError("unsupported loss action")
    last = candles[-1]
    ts = int(last["timestamp"])
    interval = INTERVALS[timeframe]
    age = int(now_ts) - ts
    if age < interval:
        return {"decision": "WAIT", "reason": "latest_candle_not_confirmed_closed", "execution": "paper_only"}
    if age > interval * 2:
        return {"decision": "STOP", "reason": "stale_market_data", "execution": "paper_only"}
    direction = str(analysis.get("direction", "WAIT")).upper()
    score = int(analysis.get("score", 0) or 0)
    quality = str(analysis.get("quality", "rejected"))
    regime = str(analysis.get("regime", "unknown"))
    fingerprint = f"{symbol.upper()}:{timeframe}:{ts}:{direction}"
    now = datetime.now(timezone.utc)
    session_start = datetime.fromtimestamp(session_started_at, timezone.utc) if session_started_at else now
    session_end_ts = int(session_start.timestamp()) + session_duration_minutes * 60
    con = _connect()
    try:
        # Manage an existing paper position first. If both SL and TP are touched in one
        # OHLC candle, assume the adverse stop was hit first (conservative simulation).
        open_rows = con.execute("SELECT * FROM paper_positions WHERE status='open' ORDER BY id").fetchall()
        closed = []
        for pos in open_rows:
            if ts <= int(pos["opened_candle_ts"]): continue
            high, low = float(last["high"]), float(last["low"])
            long_side = pos["direction"] == "BUY"
            sl_hit = low <= float(pos["stop_loss"]) if long_side else high >= float(pos["stop_loss"])
            tp_hit = high >= float(pos["take_profit"]) if long_side else low <= float(pos["take_profit"])
            if sl_hit or tp_hit:
                won = bool(tp_hit and not sl_hit)
                pnl = float(pos["stake"]) * (2.0 / 1.5 if won else -1.0)
                exit_price = float(pos["take_profit"] if won else pos["stop_loss"])
                con.execute("UPDATE paper_positions SET status='closed',closed_at=?,exit_price=?,pnl=?,close_reason=?,closed_candle_ts=? WHERE id=?",
                    (now.isoformat(), exit_price, pnl, "take_profit" if won else "stop_loss_or_ambiguous_bar", ts, pos["id"]))
                closed.append({"id": int(pos["id"]), "outcome": "win" if won else "loss", "pnl_units": pnl,
                               "reason": "take_profit" if won else "stop_loss_or_ambiguous_bar"})
        stats = _risk_stats(con, now)
        session_start_iso = session_start.isoformat()
        session_trades = int(con.execute(
            "SELECT COUNT(*) n FROM paper_positions WHERE opened_at>=?", (session_start_iso,)
        ).fetchone()["n"])
        latest_session_close = con.execute(
            "SELECT pnl,opened_candle_ts,closed_candle_ts FROM paper_positions WHERE status='closed' AND closed_at>=? ORDER BY closed_at DESC,id DESC LIMIT 1",
            (session_start_iso,)
        ).fetchone()
        # One decision per fully closed candle prevents repeated polls from creating duplicates.
        prior = con.execute("SELECT decision,reason FROM paper_decisions WHERE symbol=? AND timeframe=? AND candle_ts=?",
                             (symbol.upper(), timeframe, ts)).fetchone()
        if prior:
            con.commit()
            return {"decision": "DUPLICATE_SKIPPED", "reason": "candle_already_processed", "closed_positions": closed,
                    "risk": stats, "execution": "paper_only"}
        reasons = []
        if int(now_ts) >= session_end_ts: reasons.append("session_time_expired")
        if session_trades >= max_trades_per_day: reasons.append("max_trades_per_session_reached")
        if latest_session_close is not None and float(latest_session_close["pnl"]) < 0:
            if loss_action == "stop_session": reasons.append("session_stopped_after_loss")
            elif loss_action == "pause_one_candle" and ts <= int(latest_session_close["closed_candle_ts"] or latest_session_close["opened_candle_ts"]) + interval:
                reasons.append("cooldown_after_loss")
        if direction not in {"BUY", "SELL"}: reasons.append("no_directional_signal")
        if score < min_score: reasons.append("score_below_threshold")
        if quality != "accepted": reasons.append("analysis_quality_not_accepted")
        if regime != "trend": reasons.append("market_regime_not_trending")
        if stats["open_positions"]: reasons.append("max_open_positions_reached")
        if stats["pnl_today_units"] <= -abs(daily_loss_limit_units): reasons.append("daily_loss_limit_reached")
        if stats["loss_streak"] >= max_loss_streak: reasons.append("max_consecutive_losses_reached")
        atr = _atr(candles)
        entry = float(last["close"])
        if not math.isfinite(atr) or atr <= 0 or not math.isfinite(entry) or entry <= 0:
            reasons.append("invalid_atr_or_entry")
        elif atr / entry > 0.02:
            reasons.append("volatility_too_high")
        decision = "BLOCKED" if reasons else "PAPER_OPENED"
        effective_stake = stake_units
        if latest_session_close is not None and float(latest_session_close["pnl"]) < 0 and loss_action == "half_stake":
            effective_stake = max(0.01, stake_units / 2.0)
        if not reasons:
            sl_distance = 1.5 * atr
            tp_distance = 2.0 * atr
            stop = entry - sl_distance if direction == "BUY" else entry + sl_distance
            target = entry + tp_distance if direction == "BUY" else entry - tp_distance
            cur = con.execute("""INSERT INTO paper_positions(symbol,timeframe,direction,entry,stop_loss,take_profit,stake,status,opened_at,opened_candle_ts,fingerprint)
                VALUES(?,?,?,?,?,?,?,'open',?,?,?)""",
                (symbol.upper(), timeframe, direction, entry, stop, target, effective_stake, now.isoformat(), ts, fingerprint))
            position_id = int(cur.lastrowid)
            reason_text = "signal_accepted_and_risk_limits_passed"
        else:
            position_id = None
            reason_text = ",".join(reasons)
        con.execute("INSERT INTO paper_decisions(symbol,timeframe,candle_ts,decision,reason,created_at) VALUES(?,?,?,?,?,?)",
                    (symbol.upper(), timeframe, ts, decision, reason_text, now.isoformat()))
        con.commit()
        stats = _risk_stats(con, now)
        if position_id is not None: session_trades += 1
        return {"decision": decision, "reason": reason_text, "position_id": position_id,
                "signal": {"direction": direction, "score": score, "quality": quality, "regime": regime},
                "entry": entry if position_id else None,
                "stop_loss": stop if position_id else None, "take_profit": target if position_id else None,
                "closed_positions": closed, "risk": {**stats, "trades_this_session": session_trades, "session_remaining_minutes": max(0, (session_end_ts-int(now_ts))//60)},
                "limits": {"min_score": min_score, "stake_units": effective_stake,
                           "daily_loss_limit_units": daily_loss_limit_units, "max_trades_per_session": max_trades_per_day,
                           "session_started_at": int(session_start.timestamp()), "session_duration_minutes": session_duration_minutes,
                           "session_end_at": session_end_ts, "loss_action": loss_action,
                           "max_loss_streak": max_loss_streak, "max_open_positions": 1},
                "execution": "paper_only", "broker_orders_sent": False,
                "simulation_caveat": "OHLC simulation excludes spread, commission, slippage and execution latency; not a profitability estimate."}
    finally:
        con.close()


def status() -> dict[str, Any]:
    con = _connect()
    try:
        rows = con.execute("SELECT * FROM paper_positions ORDER BY id DESC LIMIT 30").fetchall()
        now = datetime.now(timezone.utc)
        return {"execution": "paper_only", "broker_orders_sent": False,
                "risk": _risk_stats(con, now),
                "positions": [dict(r) for r in rows]}
    finally:
        con.close()
