"""Paper-trade the pre-registered BTCUSD daily-trend rule on the demo account.

Why this exists: the crypto-trend study (docs/SLOW_TREND_CRYPTO_RESULT.md) found that the one
surviving positive number in the project's research is BTCUSD trend, and that two things the
backtest cannot answer decide whether it is tradable - what the account's overnight swap
actually costs on a multi-week hold, and whether the 2025-2026 decay is the edge fading. This
module collects both by paper-trading the exact pre-registered rule, on BTCUSD only, on demo.

The rule, unchanged from the study:

    signal = +1 when mean(r63, r126, r252) > 0, -1 when < 0
    vol    = stdev(last 60 daily log returns) x sqrt(252)
    read at the last daily close of each ISO week, held until the next read

What it records, per decision: the close it acted on, the direction, the account's measured
spread at that moment (from the feed cost store), and the swap accrued while the position was
open. When either cost is not measured it is stored as NULL with a reason, never as zero: an
unmeasured cost is the whole reason the study cannot be signed off.

What it never does: place an order, touch the approval gate, read or write the execution
journal, or run on a real account. `enabled()` refuses anything but demo.
"""
from __future__ import annotations

import math
import os
import sqlite3
import statistics
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

INSTRUMENT = "BTCUSD"
TIMEFRAME = "1d"
LOOKBACKS = (63, 126, 252)
VOL_WINDOW = 60
REBALANCE_WEEKDAY = 4  # Friday, the last weekday of an ISO week (UTC)
MIN_BARS = LOOKBACKS[-1] + VOL_WINDOW

FLAT, LONG, SHORT = 0, 1, -1

SCHEMA = """
CREATE TABLE IF NOT EXISTS btc_trend_positions (
    position_id TEXT PRIMARY KEY,
    account_mode TEXT NOT NULL,
    instrument TEXT NOT NULL,
    opened_at INTEGER NOT NULL,
    opened_bar INTEGER NOT NULL,
    direction INTEGER NOT NULL,
    entry_price REAL NOT NULL,
    entry_spread_pct REAL,
    entry_spread_source TEXT NOT NULL,
    closed_at INTEGER,
    closed_bar INTEGER,
    exit_price REAL,
    exit_spread_pct REAL,
    exit_spread_source TEXT,
    swap_pct_accrued REAL,
    swap_source TEXT NOT NULL,
    days_held INTEGER NOT NULL DEFAULT 0,
    gross_return_pct REAL,
    net_return_pct REAL,
    status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS btc_trend_reads (
    bar INTEGER PRIMARY KEY,
    read_at INTEGER NOT NULL,
    close REAL NOT NULL,
    r63 REAL, r126 REAL, r252 REAL,
    mean_return REAL,
    vol_annualised REAL,
    signal INTEGER NOT NULL,
    action TEXT NOT NULL,
    note TEXT
);
"""


def _data_dir() -> Path:
    return Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))


def _path() -> Path:
    return _data_dir() / "btc_trend_paper.sqlite3"


def _connect(path: Path | None = None) -> sqlite3.Connection:
    target = path or _path()
    target.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(target, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=10000")
    db.executescript(SCHEMA)
    return db


def account_mode() -> str:
    """The server's configured mode, used only when a caller does not pass one.

    The app's own account mode lives in `auto_live` state and changes with the profile he
    selects, so the environment is a fallback for scripts and tests, not the truth. Every
    caller inside the app passes the mode it is actually running in.
    """
    return str(os.getenv("TSL_ACCOUNT_MODE", "demo")).strip().lower()


def enabled(mode: str | None = None) -> bool:
    """Demo only, and only when switched on.

    The switch defaults to on for demo because this is the study's own follow-up; on a real
    account the module refuses regardless of the flag, and that refusal is a test.
    """
    if str(mode or account_mode()).strip().lower() != "demo":
        return False
    return str(os.getenv("TSL_BTC_TREND_PAPER", "1")).strip() not in ("0", "false", "off", "")


# ----------------------------------------------------------------------------- the rule

def _returns(closes: list[float], index: int) -> list[float]:
    return [closes[index] / closes[index - lookback] - 1.0 for lookback in LOOKBACKS]


def signal(closes: list[float], index: int | None = None) -> int:
    """The pre-registered signal at `index`, or 0 while the window is not yet full."""
    index = len(closes) - 1 if index is None else int(index)
    if index < MIN_BARS - 1 or index >= len(closes):
        return FLAT
    values = _returns(closes, index)
    average = sum(values) / len(values)
    return LONG if average > 0 else SHORT if average < 0 else FLAT


def annualised_vol(closes: list[float], index: int | None = None) -> float | None:
    index = len(closes) - 1 if index is None else int(index)
    if index < VOL_WINDOW:
        return None
    window = closes[index - VOL_WINDOW:index + 1]
    logs = [math.log(window[i] / window[i - 1]) for i in range(1, len(window))
            if window[i - 1] > 0 and window[i] > 0]
    if len(logs) < 2:
        return None
    return statistics.stdev(logs) * math.sqrt(252)


def is_weekly_close(bar_epoch: int) -> bool:
    """True on the last weekday bar of an ISO week, which is what the study rebalances on."""
    return datetime.utcfromtimestamp(int(bar_epoch)).weekday() == REBALANCE_WEEKDAY


# ----------------------------------------------------------------------------- the ledger

def open_position(db: sqlite3.Connection, *, bar: int, close: float, direction: int,
                  spread_pct: float | None, spread_source: str,
                  swap_pct_per_day: float | None, swap_source: str,
                  mode: str | None = None) -> str:
    position_id = f"btctrend-{int(bar)}"
    db.execute(
        "INSERT OR REPLACE INTO btc_trend_positions (position_id, account_mode, instrument,"
        " opened_at, opened_bar, direction, entry_price, entry_spread_pct, entry_spread_source,"
        " swap_pct_accrued, swap_source, days_held, status)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (position_id, str(mode or account_mode()).strip().lower(), INSTRUMENT, int(time.time()), int(bar), int(direction),
         float(close), spread_pct, spread_source,
         0.0 if swap_pct_per_day is not None else None, swap_source, 0, "open"))
    return position_id


def close_position(db: sqlite3.Connection, *, bar: int, close: float, days_held: int,
                   spread_pct: float | None, spread_source: str,
                   swap_pct_per_day: float | None) -> dict[str, Any] | None:
    row = db.execute("SELECT * FROM btc_trend_positions WHERE status='open'"
                     " ORDER BY opened_bar DESC LIMIT 1").fetchone()
    if row is None:
        return None
    entry, direction = float(row["entry_price"]), int(row["direction"])
    gross_pct = direction * (float(close) / entry - 1.0) * 100.0
    entry_spread = row["entry_spread_pct"]
    # A spread is paid twice, once on entry and once on exit, as a percent of price.
    cost_pct = None
    if spread_pct is not None and entry_spread is not None:
        cost_pct = float(entry_spread) + float(spread_pct)
    swap_pct = None
    if swap_pct_per_day is not None:
        swap_pct = float(swap_pct_per_day) * int(days_held)
    net_pct = None if cost_pct is None or swap_pct is None else gross_pct - cost_pct - swap_pct
    db.execute(
        "UPDATE btc_trend_positions SET closed_at=?, closed_bar=?, exit_price=?,"
        " exit_spread_pct=?, exit_spread_source=?, swap_pct_accrued=?, days_held=?,"
        " gross_return_pct=?, net_return_pct=?, status='closed' WHERE position_id=?",
        (int(time.time()), int(bar), float(close), spread_pct, spread_source, swap_pct,
         int(days_held), gross_pct, net_pct, row["position_id"]))
    return {"position_id": row["position_id"], "direction": direction, "entry": entry,
            "exit": float(close), "days_held": int(days_held), "gross_pct": round(gross_pct, 4),
            "cost_pct": None if cost_pct is None else round(cost_pct, 4),
            "swap_pct": None if swap_pct is None else round(swap_pct, 4),
            "net_pct": None if net_pct is None else round(net_pct, 4)}


def current_position(db: sqlite3.Connection) -> sqlite3.Row | None:
    return db.execute("SELECT * FROM btc_trend_positions WHERE status='open'"
                      " ORDER BY opened_bar DESC LIMIT 1").fetchone()


def tick(*, bars: Iterable[tuple[int, float]], spread_pct: float | None,
         spread_source: str, swap_pct_per_day: float | None, swap_source: str,
         now: int | None = None, path: Path | None = None,
         mode: str | None = None, swap_long_pct: float | None = None,
         swap_short_pct: float | None = None) -> dict[str, Any]:
    """One pass over closed daily bars: read the signal on the newest weekly close, act on it.

    `bars` is an iterable of (bar_epoch, close) in ascending order, closed bars only. The
    function is idempotent for a given bar: a read already recorded for that bar does nothing.
    """
    if not enabled(mode):
        return {"skipped": "disabled", "account_mode": str(mode or account_mode())}
    # The broker charges one side and pays the other, so a flip has two swap numbers: the
    # rate for the position being closed and the rate for the one being opened. Passing a
    # single value would record one of them under the other's name.
    def swap_for(direction: int) -> float | None:
        if swap_long_pct is None and swap_short_pct is None:
            return swap_pct_per_day
        return swap_long_pct if int(direction) > 0 else swap_short_pct

    rows = sorted((int(bar), float(close)) for bar, close in bars)
    if len(rows) < MIN_BARS:
        return {"skipped": "not_enough_bars", "bars": len(rows), "need": MIN_BARS}
    # The read belongs to the last weekly close in the series, not to whatever the newest bar
    # happens to be. The host sleeps, so a pass may land on Sunday with Friday's bar already
    # stored: requiring the newest bar to be the Friday one would silently skip the week.
    index = next((position for position in range(len(rows) - 1, -1, -1)
                  if is_weekly_close(rows[position][0])), None)
    if index is None:
        return {"skipped": "no_weekly_close_yet", "bars": len(rows)}
    bar, close = rows[index]
    closes = [value for _, value in rows[:index + 1]]
    db = _connect(path)
    try:
        if db.execute("SELECT 1 FROM btc_trend_reads WHERE bar=?", (bar,)).fetchone():
            return {"skipped": "already_read", "bar": bar}
        values = _returns(closes, index)
        mean_return = sum(values) / len(values)
        vol = annualised_vol(closes, index)
        target = signal(closes, index)
        open_row = current_position(db)
        current = int(open_row["direction"]) if open_row else FLAT
        action, note = "hold", None
        if target != current:
            if open_row:
                days_held = max(0, int((bar - int(open_row["opened_bar"])) // 86400))
                close_position(db, bar=bar, close=close, days_held=days_held,
                               spread_pct=spread_pct, spread_source=spread_source,
                               swap_pct_per_day=swap_for(current))
            if target != FLAT:
                open_position(db, bar=bar, close=close, direction=target,
                              spread_pct=spread_pct, spread_source=spread_source,
                              swap_pct_per_day=swap_for(target), swap_source=swap_source,
                              mode=mode)
            action = f"flip_{current}_to_{target}"
        elif open_row:
            days_held = max(0, int((bar - int(open_row["opened_bar"])) // 86400))
            db.execute("UPDATE btc_trend_positions SET days_held=? WHERE position_id=?",
                       (days_held, open_row["position_id"]))
        db.execute(
            "INSERT INTO btc_trend_reads (bar, read_at, close, r63, r126, r252, mean_return,"
            " vol_annualised, signal, action, note) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (bar, int(now or time.time()), close, values[0], values[1], values[2], mean_return,
             vol, target, action, note))
        return {"bar": bar, "close": close, "weekly_close": True,
                "bars_behind": len(rows) - 1 - index,
                "signal": target, "previous": current,
                "action": action, "vol_annualised": None if vol is None else round(vol, 4),
                "spread_pct": spread_pct, "spread_source": spread_source,
                "swap_pct_per_day": swap_pct_per_day, "swap_source": swap_source}
    finally:
        db.close()


def summary(path: Path | None = None) -> dict[str, Any]:
    """What the forward record says so far. Unmeasured costs are counted, not assumed."""
    db = _connect(path)
    try:
        closed = [dict(row) for row in db.execute(
            "SELECT * FROM btc_trend_positions WHERE status='closed' ORDER BY opened_bar")]
        open_row = current_position(db)
        reads = db.execute("SELECT COUNT(*) AS n FROM btc_trend_reads").fetchone()["n"]
        weekly = db.execute("SELECT COUNT(*) AS n FROM btc_trend_reads"
                            " WHERE action != 'not_a_weekly_close'").fetchone()["n"]
    finally:
        db.close()
    nets = [row["net_return_pct"] for row in closed if row["net_return_pct"] is not None]
    gross = [row["gross_return_pct"] for row in closed if row["gross_return_pct"] is not None]
    return {
        "instrument": INSTRUMENT,
        "reads": reads,
        "weekly_reads": weekly,
        "closed_trades": len(closed),
        "open_direction": None if open_row is None else int(open_row["direction"]),
        "open_since_bar": None if open_row is None else int(open_row["opened_bar"]),
        "gross_pct_total": round(sum(gross), 4) if gross else None,
        "net_pct_total": round(sum(nets), 4) if nets else None,
        "trades_missing_a_cost": sum(1 for row in closed if row["net_return_pct"] is None),
        "spreads_measured": sum(1 for row in closed if row["entry_spread_pct"] is not None),
        "swap_measured": sum(1 for row in closed if row["swap_pct_accrued"] is not None),
        "needs": "swap_pct_per_day from the broker's instrument spec, and a measured spread "
                 "from the feed cost store at each weekly close",
    }
