"""Every signal this system saw, and what happened to it, kept per source.

The trade journal answers "what did the book do". This answers a different question: of all
the signals each engine and each strategy family produced, which ones were right, and by how
much after cost. Without it a week of trading gives one number for the whole stack, and a
stack of seven engines and six strategy families cannot be improved from one number.

Two properties make the record usable rather than decorative:

* A signal is written whether or not it became a trade. A signal that a gate refused is
  evidence about the gate and about the signal, and dropping it would leave the sources that
  are refused most often with no record at all - which is exactly the sample needed to judge
  whether refusing them was right.
* A signal is resolved against the candles that came after it, not against a later opinion.
  The stop and target are fixed when the row is written (1.5 and 2.0 ATR, the same geometry
  the order path uses), so the outcome cannot be re-drawn once the price is known.

The result is in R, net of the measured round-trip cost, so a 5m signal on a wide-spread
instrument is not compared to an hourly one as if they were the same bet.

Nothing here places, sizes, approves or blocks anything. It is a record.
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable

# The stop and target the order path uses (auto_live.compute_levels): a 1.5 ATR stop and a
# 1.5 ATR target, which is 1.0R. Kept here as the same numbers rather than imported, so a
# change to the execution geometry is a visible change to this record as well. The target
# used to be 2.0 ATR (1.33R); the cost study of 24 December (47k trades) measured the
# average move the market actually delivers at 0.96R, so a 1.33R target was asking for more
# than the market gives and the winners were being scored as losses by geometry alone.
STOP_ATR = 3.0
TARGET_ATR = 3.0
HORIZON_BARS = 3

ENGINE = "engine"
STRATEGY = "strategy"

SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    signal_id INTEGER PRIMARY KEY AUTOINCREMENT,
    at INTEGER NOT NULL,
    bar_timestamp INTEGER NOT NULL,
    instrument TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    direction TEXT NOT NULL,
    expected_return_pct REAL,
    entry REAL NOT NULL,
    atr REAL,
    stop_price REAL,
    target_price REAL,
    risk_price REAL,
    horizon_bars INTEGER NOT NULL DEFAULT 3,
    cost_pct REAL,
    cost_per_r REAL,
    market_regime TEXT,
    gate_state TEXT,
    decision TEXT NOT NULL DEFAULT 'not_taken',
    reason TEXT,
    trade_request_id TEXT,
    resolved_at INTEGER,
    resolved_bar_timestamp INTEGER,
    exit_price REAL,
    gross_r REAL,
    net_r REAL,
    outcome TEXT
);
CREATE INDEX IF NOT EXISTS idx_signals_open ON signals(instrument, timeframe, resolved_at);
CREATE INDEX IF NOT EXISTS idx_signals_source ON signals(source, source_id, at);
CREATE INDEX IF NOT EXISTS idx_signals_trade ON signals(trade_request_id);
-- One row per source per bar. A cycle can look at the same slot twice (a held candidate, a
-- retry), and a signal counted twice is a sample that says it is bigger than it is.
CREATE UNIQUE INDEX IF NOT EXISTS idx_signals_unique
    ON signals(instrument, timeframe, source, source_id, bar_timestamp, direction);
"""


def _path() -> Path:
    root = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    return Path(os.getenv("TSL_SIGNAL_LEDGER_PATH", str(root / "signal_ledger.sqlite3")))


def connect(path: Path | None = None) -> sqlite3.Connection:
    target = path or _path()
    target.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(target, timeout=5.0, isolation_level=None)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=5000")
    db.executescript(SCHEMA)
    return db


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _bar(candle: Any) -> tuple[int, float, float, float] | None:
    """(timestamp, high, low, close) from a candle object or dict, or None if unreadable."""
    get = (lambda name: candle.get(name)) if isinstance(candle, dict) else (lambda name: getattr(candle, name, None))
    try:
        stamp = int(get("timestamp") or 0)
        high, low, close = float(get("high")), float(get("low")), float(get("close"))
    except (TypeError, ValueError):
        return None
    if stamp <= 0 or not all(math.isfinite(v) and v > 0 for v in (high, low, close)):
        return None
    return stamp, high, low, close


def levels(direction: str, entry: float, atr: float) -> dict[str, float] | None:
    """The stop, target and risk distance a signal is judged on."""
    side = str(direction or "").upper()
    price, atr_value = _number(entry), _number(atr)
    if side not in {"BUY", "SELL"} or price is None or atr_value is None:
        return None
    if price <= 0 or atr_value <= 0:
        return None
    sign = 1.0 if side == "BUY" else -1.0
    stop = price - sign * STOP_ATR * atr_value
    target = price + sign * TARGET_ATR * atr_value
    risk = abs(price - stop)
    if stop <= 0 or target <= 0 or risk <= 0:
        return None
    return {"stop_price": round(stop, 10), "target_price": round(target, 10),
            "risk_price": round(risk, 10)}


def record_signal(*, instrument: str, timeframe: str, source: str, source_id: str,
                  direction: str, entry: Any, atr: Any, bar_timestamp: Any,
                  expected_return_pct: Any = None, cost_pct: Any = None,
                  cost_per_r: Any = None, market_regime: Any = None,
                  gate_state: Any = None, decision: str = "not_taken",
                  reason: str = "", trade_request_id: str | None = None,
                  horizon_bars: int = HORIZON_BARS, now: float | None = None,
                  path: Path | None = None) -> int | None:
    """Write one signal row, or nothing when it cannot be judged.

    A row without a usable price or ATR cannot be resolved, so it is not written: a signal
    with no outcome would sit in the table forever and quietly inflate every count.
    """
    side = str(direction or "").upper()
    if side not in {"BUY", "SELL"}:
        return None
    price, atr_value = _number(entry), _number(atr)
    geometry = levels(side, price, atr_value)
    stamp = int(_number(bar_timestamp) or 0)
    if geometry is None or stamp <= 0:
        return None
    moment = int(now if now is not None else time.time())
    db = connect(path)
    try:
        cursor = db.execute(
            "INSERT OR IGNORE INTO signals (at, bar_timestamp, instrument, timeframe, source, source_id,"
            " direction, expected_return_pct, entry, atr, stop_price, target_price, risk_price,"
            " horizon_bars, cost_pct, cost_per_r, market_regime, gate_state, decision, reason,"
            " trade_request_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (moment, stamp, str(instrument or "").upper(), str(timeframe or ""), str(source),
             str(source_id or ""), side, _number(expected_return_pct), price, atr_value,
             geometry["stop_price"], geometry["target_price"], geometry["risk_price"],
             int(horizon_bars or HORIZON_BARS), _number(cost_pct), _number(cost_per_r),
             str(market_regime or "")[:60],
             json.dumps(gate_state, separators=(",", ":")) if isinstance(gate_state, (dict, list)) else str(gate_state or "")[:200],
             str(decision or "not_taken")[:40], str(reason or "")[:200],
             str(trade_request_id) if trade_request_id else None))
        return int(cursor.lastrowid or 0) or None
    finally:
        db.close()


def resolve_pending(instrument: str, timeframe: str, candles: Iterable[Any], *,
                    now: float | None = None, path: Path | None = None) -> int:
    """Score every open row for this slot against the candles that followed it.

    The stop is checked before the target inside the same bar. When one bar holds both
    prices, the sequence inside that bar is unknown, and reading it as a loss is the reading
    that cannot flatter a source.
    """
    moment = int(now if now is not None else time.time())
    bars = [row for row in (_bar(candle) for candle in candles or []) if row is not None]
    if not bars:
        return 0
    bars.sort(key=lambda row: row[0])
    db = connect(path)
    try:
        rows = db.execute(
            "SELECT signal_id, bar_timestamp, direction, entry, stop_price, target_price,"
            " risk_price, horizon_bars, cost_per_r FROM signals WHERE instrument = ?"
            " AND timeframe = ? AND resolved_at IS NULL ORDER BY bar_timestamp ASC LIMIT 500",
            (str(instrument or "").upper(), str(timeframe or ""))).fetchall()
        if not rows:
            return 0
        resolved = 0
        for (signal_id, bar_timestamp, direction, entry, stop_price, target_price,
             risk_price, horizon_bars, cost_per_r) in rows:
            following = [row for row in bars if row[0] > int(bar_timestamp)]
            if not following:
                continue
            window = following[:max(1, int(horizon_bars or HORIZON_BARS))]
            side = str(direction or "").upper()
            exit_price: float | None = None
            outcome: str | None = None
            exit_stamp = 0
            for stamp, high, low, close in window:
                if side == "BUY":
                    if low <= stop_price:
                        exit_price, outcome, exit_stamp = float(stop_price), "loss", stamp
                        break
                    if high >= target_price:
                        exit_price, outcome, exit_stamp = float(target_price), "win", stamp
                        break
                else:
                    if high >= stop_price:
                        exit_price, outcome, exit_stamp = float(stop_price), "loss", stamp
                        break
                    if low <= target_price:
                        exit_price, outcome, exit_stamp = float(target_price), "win", stamp
                        break
            if exit_price is None:
                # The horizon closed without touching either level: the row is scored at the
                # close of its last bar, because a signal that neither won nor lost its stop
                # still has a result and leaving it open would bias the sample to the extremes.
                exit_stamp, _, _, close = window[-1]
                exit_price, outcome = float(close), "flat"
            risk = _number(risk_price)
            entry_price = _number(entry)
            if not risk or risk <= 0 or entry_price is None:
                db.execute("UPDATE signals SET resolved_at = ?, outcome = 'unmeasurable'"
                           " WHERE signal_id = ?", (moment, signal_id))
                resolved += 1
                continue
            sign = 1.0 if side == "BUY" else -1.0
            gross_r = (exit_price - entry_price) * sign / risk
            cost_r = _number(cost_per_r) or 0.0
            net_r = gross_r - cost_r
            db.execute(
                "UPDATE signals SET resolved_at = ?, resolved_bar_timestamp = ?, exit_price = ?,"
                " gross_r = ?, net_r = ?, outcome = ? WHERE signal_id = ?",
                (moment, int(exit_stamp), exit_price, round(gross_r, 4), round(net_r, 4),
                 outcome, signal_id))
            resolved += 1
        return resolved
    finally:
        db.close()


def attach_trade(trade_request_id: str, *, instrument: str, timeframe: str,
                 source: str, source_id: str, bar_timestamp: Any,
                 path: Path | None = None) -> bool:
    """Mark the signal that produced a trade, so the trade and its signal are one row pair."""
    request_id = str(trade_request_id or "").strip()
    if not request_id:
        return False
    db = connect(path)
    try:
        row = db.execute(
            "SELECT signal_id FROM signals WHERE instrument = ? AND timeframe = ? AND source = ?"
            " AND source_id = ? AND bar_timestamp = ? ORDER BY signal_id DESC LIMIT 1",
            (str(instrument or "").upper(), str(timeframe or ""), str(source),
             str(source_id or ""), int(_number(bar_timestamp) or 0))).fetchone()
        if not row:
            return False
        db.execute("UPDATE signals SET decision = 'taken', trade_request_id = ?"
                   " WHERE signal_id = ?", (request_id, row[0]))
        return True
    finally:
        db.close()


def _aggregate(db: sqlite3.Connection, where: str, params: tuple) -> list[dict[str, Any]]:
    """Counts and mean net R per source, aggregated in SQL so a busy week stays cheap.

    The screen that shows these numbers refreshes every thirty seconds; loading a hundred
    thousand rows to average them would make the page slower every day it runs.
    """
    query = ("SELECT source, source_id, COUNT(*),"
             " SUM(CASE WHEN net_r IS NOT NULL THEN 1 ELSE 0 END),"
             " SUM(CASE WHEN net_r > 0 THEN 1 ELSE 0 END),"
             " SUM(CASE WHEN net_r < 0 THEN 1 ELSE 0 END),"
             " SUM(CASE WHEN decision = 'taken' THEN 1 ELSE 0 END),"
             " AVG(net_r), SUM(net_r)"
             " FROM signals" + where + " GROUP BY source, source_id ORDER BY source, source_id")
    out = []
    for row in db.execute(query, params):
        (source, source_id, count, resolved, wins, losses, taken, mean_net, sum_net) = row
        out.append({
            "source": source, "source_id": source_id, "signals": int(count or 0),
            "resolved": int(resolved or 0), "open": int(count or 0) - int(resolved or 0),
            "taken": int(taken or 0), "wins": int(wins or 0), "losses": int(losses or 0),
            "win_rate": round(int(wins or 0) / int(resolved), 4) if resolved else None,
            "mean_net_r": round(float(mean_net), 4) if mean_net is not None else None,
            "sum_net_r": round(float(sum_net), 4) if sum_net is not None else None,
        })
    return out


def inverted_outcome(*, since: float | None = None, path: Path | None = None) -> dict[str, Any]:
    """What the same signals would have scored with the direction reversed.

    Only the rows whose stop and target are the same distance from entry (1.0R) can be
    inverted from the stored result alone: with symmetric levels the reversed trade meets the
    level the original did not, so its gross R is exactly minus the original's and the round
    trip costs the same. A row with a 1.33R target is left out on purpose - reversing it needs
    the candle path, and reporting an approximation as a measurement is how a screen starts
    lying. `excluded_asymmetric` says how many rows that is.
    """
    since_value = int(since) if since is not None else None
    where = " WHERE net_r IS NOT NULL AND cost_per_r IS NOT NULL"
    params: tuple = ()
    if since_value is not None:
        where += " AND at >= ?"
        params = (since_value,)
    db = connect(path)
    try:
        rows = db.execute(
            "SELECT direction, entry, stop_price, target_price, net_r, cost_per_r, outcome"
            " FROM signals" + where, params).fetchall()
    finally:
        db.close()
    symmetric = []
    asymmetric = 0
    for direction, entry, stop_price, target_price, net_r, cost_per_r, outcome in rows:
        try:
            risk = abs(float(entry) - float(stop_price))
            reward = abs(float(target_price) - float(entry))
        except (TypeError, ValueError):
            asymmetric += 1
            continue
        if risk <= 0 or abs(reward - risk) > risk * 0.02:
            asymmetric += 1
            continue
        symmetric.append((float(net_r), float(cost_per_r), str(outcome or "")))
    if not symmetric:
        return {"signals": 0, "mean_net_r": None, "excluded_asymmetric": asymmetric,
                "note": "no symmetric rows yet"}
    inverted_sum = sum(-net - 2 * cost for net, cost, _ in symmetric)
    wins = sum(1 for net, _, _ in symmetric if net < 0)   # the original lost, the reverse wins
    return {
        "signals": len(symmetric),
        "wins": wins,
        "losses": len(symmetric) - wins,
        "win_rate": round(wins / len(symmetric), 4),
        "mean_net_r": round(inverted_sum / len(symmetric), 4),
        "sum_net_r": round(inverted_sum, 4),
        "original_mean_net_r": round(sum(net for net, _, _ in symmetric) / len(symmetric), 4),
        "excluded_asymmetric": asymmetric,
        "basis": "symmetric_1r_rows_only",
    }


def _total(rows: list[dict[str, Any]]) -> dict[str, Any]:
    resolved = sum(row["resolved"] for row in rows)
    wins = sum(row["wins"] for row in rows)
    net_sum = sum(row["sum_net_r"] or 0.0 for row in rows)
    return {
        "signals": sum(row["signals"] for row in rows),
        "resolved": resolved,
        "open": sum(row["open"] for row in rows),
        "taken": sum(row["taken"] for row in rows),
        "wins": wins,
        "losses": sum(row["losses"] for row in rows),
        "win_rate": round(wins / resolved, 4) if resolved else None,
        "mean_net_r": round(net_sum / resolved, 4) if resolved else None,
        "sum_net_r": round(net_sum, 4) if resolved else None,
    }


def stats(*, since: float | None = None, path: Path | None = None) -> dict[str, Any]:
    """Counts, hit rate and mean net R for every source, and the total."""
    since_value = int(since) if since is not None else None
    where = " WHERE at >= ?" if since_value is not None else ""
    params = (since_value,) if since_value is not None else ()
    db = connect(path)
    try:
        sources = _aggregate(db, where, params)
    finally:
        db.close()
    total = _total(sources)
    total["sources"] = sources
    return total


def trade_attribution(path: Path | None = None) -> dict[str, Any]:
    """Closed demo trades grouped by the engine that produced them."""
    from exercise_trades import attribution
    return attribution(path=path)


def cost_by_instrument(*, since: float | None = None,
                       path: Path | None = None) -> list[dict[str, Any]]:
    """What each instrument's cost is worth in R, ranked worst first.

    The cost of a trade in R is the spread divided by the stop distance, so the same spread
    costs a tight-stop instrument several times what it costs a wide one. This ranks the
    recorded slots by that ratio so the expensive ones can be left out of the sweep instead of
    being paid for on every trade.
    """
    db = _connect(path)
    try:
        query = ("SELECT instrument, COUNT(*), AVG(cost_per_r), AVG(atr), AVG(risk_price)"
                 + (" FROM signals WHERE cost_per_r IS NOT NULL AND at >= ?"
                    if since is not None else " FROM signals WHERE cost_per_r IS NOT NULL")
                 + " GROUP BY instrument")
        params = (int(since),) if since is not None else ()
        rows = db.execute(query, params).fetchall()
    finally:
        db.close()
    out = []
    for instrument, count, cost_r, atr, risk in rows:
        mean_cost = float(cost_r or 0.0)
        out.append({
            "instrument": str(instrument),
            "signals": int(count),
            "mean_cost_r": round(mean_cost, 4),
            # spread as a fraction of ATR: cost_per_r x (risk / atr), which is the stop multiple
            "spread_atr_ratio": round(mean_cost * (float(risk) / float(atr)), 4)
            if atr and risk else None,
        })
    out.sort(key=lambda row: (row["spread_atr_ratio"] is None, -(row["spread_atr_ratio"] or 0)))
    return out


def performance(*, since: float | None = None, path: Path | None = None,
                trades_path: Path | None = None) -> dict[str, Any]:
    """Per source and per engine: how many, how often right, and the mean result in R.

    Two halves, deliberately kept apart:

    * the signal half is every signal written, whether or not it was traded, resolved from the
      candles that followed it. It is the large sample, and the only one that can compare a
      source that never got to trade with one that did;
    * the trade half is the demo orders themselves, with the result the broker gave. A trade
      whose close the app never recorded (a broker-side stop, or a restart between the fill and
      the close) is scored from the signal it is linked to, and says so, rather than being
      dropped - dropping the rows that failed to reconcile would quietly flatter the sample.
    """
    from exercise_trades import _connect as trades_connect

    since_value = int(since) if since is not None else None
    where = " WHERE at >= ?" if since_value is not None else ""
    params = (since_value,) if since_value is not None else ()
    db = connect(path)
    try:
        sources = _aggregate(db, where, params)
        link_rows = db.execute(
            "SELECT trade_request_id, net_r FROM signals WHERE trade_request_id IS NOT NULL"
            + (" AND at >= ?" if since_value is not None else ""), params).fetchall()
    finally:
        db.close()
    linked = {row[0]: row[1] for row in link_rows}

    trade_db = trades_connect(trades_path)
    try:
        trade_rows = trade_db.execute(
            "SELECT client_request_id, engine_id, status, net_result_r FROM exercise_trades"
            + (" WHERE opened_at >= ?" if since_value is not None else ""), params).fetchall()
    finally:
        trade_db.close()

    engines: dict[str, dict[str, Any]] = {}
    for client_request_id, engine_id, _status, net_result_r in trade_rows:
        bucket = engines.setdefault(str(engine_id or "unattributed"),
                                    {"tickets": 0, "net": [], "from_signal": 0,
                                     "provisional": []})
        bucket["tickets"] += 1
        if net_result_r is None:
            # The broker's close is the source of a trade's result. A trade the app never saw
            # close is not a win or a loss yet, and its linked signal's outcome is kept apart
            # instead of counted: scoring it as the trade turned two gold orders that the
            # broker stopped out into a 3W-1L book on the dashboard.
            if linked.get(client_request_id) is not None:
                bucket["from_signal"] += 1
                bucket["provisional"].append(float(linked[client_request_id]))
            continue
        bucket["net"].append(float(net_result_r))
    by_engine = []
    for engine_id in sorted(engines):
        bucket = engines[engine_id]
        net = bucket["net"]
        wins = sum(1 for value in net if value > 0)
        by_engine.append({
            "engine_id": engine_id,
            "tickets": bucket["tickets"],
            "scored": len(net),
            # Kept, labelled, and never added to wins, losses or mean_net_r: a signal's
            # outcome is not the trade's result.
            "awaiting_broker_close": bucket["from_signal"],
            "provisional_mean_net_r": (round(sum(bucket["provisional"]) / len(bucket["provisional"]), 4)
                                       if bucket["provisional"] else None),
            "wins": wins,
            "losses": sum(1 for value in net if value < 0),
            "win_rate": round(wins / len(net), 4) if net else None,
            "mean_net_r": round(sum(net) / len(net), 4) if net else None,
            "sum_net_r": round(sum(net), 4) if net else None,
        })

    signals = _total(sources)
    signals["sources"] = sources
    return {"signals": signals,
            "inverted": inverted_outcome(since=since, path=path),
            "trades": {"tickets": len(trade_rows), "result_source": "broker_close",
                       "by_engine": by_engine}}
