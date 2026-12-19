"""Shadow-track every signal candidate without placing an order.

A candidate is recorded the moment the cycle builds it, then followed forward on
closed candles: which level it reached first, stop or target, and how long it took.
This is research evidence only. It never sends anything, never touches the approval
gate, and never reads or writes the execution journal.

The record lives in the data directory next to the other stores, so it survives a
sleep and a restart.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable

OPEN = "open"
TARGET = "target"
STOP = "stop"
EXPIRED = "expired_untouched"
# The stated time limit for a shadow candidate, in bars of its own frame. It used to be
# whatever `created_at + 2 x interval` happened to be, which made the settlement a two-bar
# drift measurement rather than the outcome of the trade the system would place. Twenty-four
# bars is long enough for a bracket to be reached on every frame we scan, and it is a policy
# someone chose rather than an artefact of how the expiry was computed.
SHADOW_TIME_LIMIT_BARS = 24
# Rows settled before the stated limit existed are marked, so they cannot be mixed with the
# corrected ones.
SETTLEMENT_RULE = "bracket_v1_stated_time_limit"
LEGACY_SETTLEMENT_RULE = "two_bar_drift_v0"


def _path() -> Path:
    base = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    return base / "candidate_shadow.sqlite3"


def _connect(path: Path | None = None) -> sqlite3.Connection:
    target = path or _path()
    target.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(target, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=10000")
    db.execute("""CREATE TABLE IF NOT EXISTS shadow_candidates (
        candidate_id TEXT PRIMARY KEY,
        account_mode TEXT NOT NULL,
        instrument TEXT NOT NULL,
        timeframe TEXT NOT NULL,
        direction TEXT NOT NULL,
        entry TEXT NOT NULL,
        stop_loss TEXT NOT NULL,
        take_profit TEXT NOT NULL,
        volume TEXT,
        notional TEXT,
        strategy_score REAL,
        strategy_agreement REAL,
        market_regime TEXT,
        candle_timestamp INTEGER NOT NULL,
        created_at INTEGER NOT NULL,
        expires_at INTEGER,
        status TEXT NOT NULL,
        resolved_at INTEGER,
        resolved_candle_ts INTEGER,
        resolved_price TEXT,
        bars_to_resolution INTEGER,
        move_pct REAL,
        result_pct REAL,
        spread_pct REAL,
        commission_pct REAL,
        cost_pct REAL,
        cost_basis TEXT,
        net_result_pct REAL,
        resolution_note TEXT,
        settlement_rule TEXT,
        veto_verdict TEXT,
        veto_provider TEXT,
        veto_reason TEXT,
        veto_status TEXT,
        local_verdict TEXT,
        local_model TEXT,
        local_reason TEXT,
        local_status TEXT,
        local_view TEXT,
        risk_reward REAL,
        dominant_strategy TEXT,
        conviction REAL
    )""")
    # The live ledger already exists, so new columns are added rather than assumed.
    existing = {row[1] for row in db.execute("PRAGMA table_info(shadow_candidates)")}
    for column in ("veto_verdict", "veto_provider", "veto_reason", "veto_status",
                   "veto_attempts",
                   "local_verdict", "local_model", "local_reason", "local_status",
                   "local_view"):
        if column not in existing:
            db.execute(f"ALTER TABLE shadow_candidates ADD COLUMN {column} TEXT")
    if "result_pct" not in existing:
        db.execute("ALTER TABLE shadow_candidates ADD COLUMN result_pct REAL")
    for column in ("spread_pct", "commission_pct", "cost_pct", "net_result_pct"):
        if column not in existing:
            db.execute(f"ALTER TABLE shadow_candidates ADD COLUMN {column} REAL")
    if "cost_basis" not in existing:
        db.execute("ALTER TABLE shadow_candidates ADD COLUMN cost_basis TEXT")
    # The planned payoff and the family that fired, so the settled sample can be split by
    # both without recomputing them from levels that only exist in another database.
    if "risk_reward" not in existing:
        db.execute("ALTER TABLE shadow_candidates ADD COLUMN risk_reward REAL")
    if "dominant_strategy" not in existing:
        db.execute("ALTER TABLE shadow_candidates ADD COLUMN dominant_strategy TEXT")
    if "settlement_rule" not in existing:
        db.execute("ALTER TABLE shadow_candidates ADD COLUMN settlement_rule TEXT")
        # Everything already settled under the old expiry rule was a drift measurement. Mark
        # it rather than deleting it: it is history, and history that cannot be told apart
        # from the corrected rows would poison every later comparison.
        db.execute("UPDATE shadow_candidates SET settlement_rule = ? WHERE status != ?",
                   (LEGACY_SETTLEMENT_RULE, OPEN))
    if "conviction" not in existing:
        db.execute("ALTER TABLE shadow_candidates ADD COLUMN conviction REAL")
    # Cost per R and the eligibility verdict it produces, stored on the row itself so the
    # flow the rule removes stays visible: an ineligible candidate is evidence, not noise.
    if "cost_per_r" not in existing:
        db.execute("ALTER TABLE shadow_candidates ADD COLUMN cost_per_r REAL")
    if "eligible" not in existing:
        db.execute("ALTER TABLE shadow_candidates ADD COLUMN eligible INTEGER")
    if "ineligible_reason" not in existing:
        db.execute("ALTER TABLE shadow_candidates ADD COLUMN ineligible_reason TEXT")
    # Backfill from the levels and the spread already on each row: the rule is a function of
    # what the row itself observed, so old rows can be scored without guessing anything.
    import trade_cost
    for row in db.execute("SELECT candidate_id, entry, stop_loss, spread_pct FROM "
                          "shadow_candidates WHERE cost_per_r IS NULL").fetchall():
        value = trade_cost.cost_per_r(row[3], row[1], row[2])
        if value is None:
            continue
        db.execute("UPDATE shadow_candidates SET cost_per_r = ?, eligible = ?, "
                   "ineligible_reason = ? WHERE candidate_id = ?",
                   (value, int(value <= trade_cost.MAX_COST_PER_R),
                    "" if value <= trade_cost.MAX_COST_PER_R else "cost_per_r_above_ceiling",
                    row[0]))
    # Rows settled before result_pct existed carry the raw price move only. It is
    # recoverable exactly from the levels, so fill it in rather than leaving a column
    # that means something different for the old half of the ledger.
    for row in db.execute("SELECT candidate_id, direction, entry, resolved_price FROM "
                          "shadow_candidates WHERE result_pct IS NULL AND resolved_price IS NOT NULL"
                          ).fetchall():
        result = _result_pct(row["direction"], _number(row["entry"]), _number(row["resolved_price"]))
        if result is not None:
            db.execute("UPDATE shadow_candidates SET result_pct = ? WHERE candidate_id = ?",
                       (result, row["candidate_id"]))
    return db


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _ohlc(candle: Any) -> tuple[int, float, float, float]:
    get = (lambda key: candle.get(key)) if isinstance(candle, dict) else (lambda key: getattr(candle, key))
    return (int(get("timestamp")), float(get("high")), float(get("low")), float(get("close")))


def record(candidate: dict[str, Any], *, created_at: int | None = None,
           market_regime: str = "", veto: dict[str, Any] | None = None,
           local_veto: dict[str, Any] | None = None,
           cost: dict[str, Any] | None = None,
           dominant_strategy: str = "",
           conviction_score: float | None = None,
           path: Path | None = None) -> dict[str, Any]:
    """Store one built candidate. Recording the same candidate twice changes nothing."""
    candidate_id = str(candidate.get("candidate_id") or "").strip()
    if not candidate_id:
        raise ValueError("shadow_candidate_id_required")
    direction = str(candidate.get("direction") or "").upper()
    if direction not in {"BUY", "SELL"}:
        raise ValueError("shadow_candidate_direction_required")
    entry = _number(candidate.get("entry"))
    stop = _number(candidate.get("stop_loss"))
    target = _number(candidate.get("take_profit"))
    if entry is None or stop is None or target is None:
        raise ValueError("shadow_candidate_levels_required")
    # The planned payoff, from the levels themselves: reward distance over risk distance.
    risk_distance = abs(entry - stop)
    planned_risk_reward = (round(abs(target - entry) / risk_distance, 6)
                           if risk_distance else None)
    # Cost per R from this row's own spread and its own stop distance. The ledger scores it
    # itself rather than trusting a caller, so a candidate recorded from any path carries the
    # same verdict the scan applies.
    import trade_cost
    # All-in first: when a commission, swap or slippage observation is present the cost per R
    # must include it, and the spread alone is only the fallback for a caller that carries no
    # other component.
    all_in = (cost or {}).get("cost_pct")
    cost_per_r = trade_cost.cost_per_r(
        all_in if all_in is not None else (cost or {}).get("spread_pct"), entry, stop)
    db = _connect(path)
    try:
        db.execute(
            """INSERT OR IGNORE INTO shadow_candidates
               (candidate_id, account_mode, instrument, timeframe, direction, entry,
                stop_loss, take_profit, volume, notional, strategy_score,
                strategy_agreement, market_regime, candle_timestamp, created_at,
                expires_at, status, veto_verdict, veto_provider, veto_reason, veto_status,
                veto_attempts,
                local_verdict, local_model, local_reason, local_status, local_view,
                spread_pct, commission_pct, cost_pct, cost_basis,
                risk_reward, dominant_strategy, conviction,
                cost_per_r, eligible, ineligible_reason)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (candidate_id, str(candidate.get("account_mode") or "demo"),
             str(candidate.get("instrument") or ""), str(candidate.get("timeframe") or ""),
             direction, str(candidate.get("entry")), str(candidate.get("stop_loss")),
             str(candidate.get("take_profit")), str(candidate.get("volume") or ""),
             str(candidate.get("notional") or ""), _number(candidate.get("strategy_score")),
             _number(candidate.get("strategy_agreement_ratio")), market_regime,
             int(candidate.get("candle_timestamp") or 0), int(created_at or time.time()),
             int(candidate.get("expires_at") or 0), OPEN,
             str((veto or {}).get("verdict", "") or ""), str((veto or {}).get("provider", "") or ""),
             str((veto or {}).get("reason", "") or "")[:200], str((veto or {}).get("status", "") or ""),
             _attempts_summary(veto),
             str((local_veto or {}).get("verdict", "") or ""), str((local_veto or {}).get("model", "") or ""),
             str((local_veto or {}).get("reason", "") or "")[:200],
             str((local_veto or {}).get("status", "") or ""),
             str((local_veto or {}).get("view", "") or "")[:200],
             _number((cost or {}).get("spread_pct")), _number((cost or {}).get("commission_pct")),
             _number((cost or {}).get("cost_pct")), str((cost or {}).get("basis", "") or "")[:40],
             planned_risk_reward, str(dominant_strategy or "").strip()[:64],
             _number(conviction_score),
             cost_per_r, (None if cost_per_r is None
                          else int(cost_per_r <= trade_cost.MAX_COST_PER_R)),
             str(candidate.get("ineligible_reason") or "")[:64]),
        )
        row = db.execute("SELECT * FROM shadow_candidates WHERE candidate_id = ?",
                         (candidate_id,)).fetchone()
        return dict(row)
    finally:
        db.close()


def _attempts_summary(veto: dict[str, Any] | None) -> str:
    """What each provider said when a veto came back unavailable, in one short string.

    Without this a row reads "veto_unavailable" and nothing else, so "all providers were
    cooling" and "one answered with text we could not parse" look identical in the ledger.
    """
    attempts = (veto or {}).get("attempts")
    if not isinstance(attempts, list):
        return ""
    rows = []
    for item in attempts[:6]:
        if not isinstance(item, dict):
            continue
        provider = str(item.get("provider", "") or "")[:20]
        status = str(item.get("status", "") or "")[:24]
        http_status = item.get("http_status")
        rows.append(f"{provider}:{status}" + (f":{http_status}" if http_status else ""))
    return ",".join(rows)[:300]


def cost_stats_by_instrument(*, path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Scored rows per instrument: how many carry an observed cost per R, and the median.

    Only rows whose spread was observed are counted, so an instrument that cannot be measured
    is absent rather than assumed cheap.
    """
    db = _connect(path)
    try:
        rows = db.execute("SELECT instrument, cost_per_r FROM shadow_candidates "
                          "WHERE cost_per_r IS NOT NULL").fetchall()
    finally:
        db.close()
    grouped: dict[str, list[float]] = {}
    for row in rows:
        name = str(row["instrument"] or "").strip().upper()
        if not name:
            continue
        grouped.setdefault(name, []).append(float(row["cost_per_r"]))
    out: dict[str, dict[str, Any]] = {}
    for name, values in grouped.items():
        values.sort()
        middle = len(values) // 2
        median = (values[middle] if len(values) % 2
                  else (values[middle - 1] + values[middle]) / 2.0)
        out[name] = {"scored": len(values), "median_cost_per_r": round(median, 4),
                     # What the instrument actually cost, averaged over its scored rows. The
                     # median stays beside it as a diagnostic of the distribution; the decision
                     # is taken on the realised figure, because the account pays every row.
                     "realised_cost_per_r": round(sum(values) / len(values), 4),
                     "min_cost_per_r": round(values[0], 4),
                     "max_cost_per_r": round(values[-1], 4)}
    return out


def cost_stats_by_slot(*, path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Scored rows per slot - instrument and frame - with the median cost per R."""
    db = _connect(path)
    try:
        rows = db.execute("SELECT instrument, timeframe, cost_per_r FROM shadow_candidates "
                          "WHERE cost_per_r IS NOT NULL").fetchall()
    finally:
        db.close()
    grouped: dict[str, list[float]] = {}
    for row in rows:
        name = str(row["instrument"] or "").strip().upper()
        frame = str(row["timeframe"] or "").strip()
        if not name or not frame:
            continue
        grouped.setdefault(f"{name}|{frame}", []).append(float(row["cost_per_r"]))
    out: dict[str, dict[str, Any]] = {}
    for key, values in grouped.items():
        values.sort()
        middle = len(values) // 2
        median = (values[middle] if len(values) % 2
                  else (values[middle - 1] + values[middle]) / 2.0)
        name, frame = key.split("|", 1)
        out[key] = {"instrument": name, "timeframe": frame, "scored": len(values),
                    "median_cost_per_r": round(median, 4),
                    "min_cost_per_r": round(values[0], 4),
                    "max_cost_per_r": round(values[-1], 4)}
    return out


def _net_of_cost(result_pct: Any, cost_pct: Any) -> float | None:
    """The result after cost. An unknown cost leaves the net unknown, never equal to gross."""
    import trade_cost
    return trade_cost.net_result(result_pct, cost_pct)


def _result_pct(direction: Any, entry: float | None, price: float | None) -> float | None:
    """The trade's outcome in percent: positive when the move was in its favour.

    move_pct is the raw price change, which reads backwards on a SELL: a stopped SELL
    shows a positive move and a SELL that reached its target shows a negative one. Any
    column used to compare outcomes has to be signed by the trade's own direction.
    """
    if not entry or price is None:
        return None
    move = (price - entry) / entry * 100.0
    if str(direction).upper() == "SELL":
        move = -move
    return round(move, 6)


def _resolve_row(row: sqlite3.Row, candles: Iterable[Any], now_epoch: int) -> dict[str, Any] | None:
    """Which level this candidate reached first, walking the candles after its own."""
    entry = float(row["entry"])
    stop = float(row["stop_loss"])
    target = float(row["take_profit"])
    direction = str(row["direction"]).upper()
    bars = sorted((_ohlc(candle) for candle in candles), key=lambda bar: bar[0])
    bars = [bar for bar in bars if bar[0] > int(row["candle_timestamp"])]
    for index, (stamp, high, low, close) in enumerate(bars, start=1):
        stop_hit = high >= stop if direction == "SELL" else low <= stop
        target_hit = low <= target if direction == "SELL" else high >= target
        if stop_hit or target_hit:
            # Both inside one candle is genuinely ambiguous, so it counts against the
            # candidate: a shadow record must never flatter the system it measures.
            status = STOP if stop_hit else TARGET
            price = stop if stop_hit else target
            return {"status": status, "resolved_at": now_epoch, "resolved_candle_ts": stamp,
                    "resolved_price": price, "bars_to_resolution": index,
                    "move_pct": round((price - entry) / entry * 100.0, 6) if entry else None,
                    "result_pct": _result_pct(direction, entry, price),
                    "resolution_note": "both_levels_in_one_candle" if (stop_hit and target_hit) else "",
                    "settlement_rule": SETTLEMENT_RULE}
    # The stated limit, counted in bars of this candidate's own frame, not whatever the
    # expiry field implied.
    if len(bars) >= SHADOW_TIME_LIMIT_BARS:
        stamp, _high, _low, close = bars[SHADOW_TIME_LIMIT_BARS - 1]
        return {"status": EXPIRED, "resolved_at": now_epoch, "resolved_candle_ts": stamp,
                "resolved_price": close, "bars_to_resolution": SHADOW_TIME_LIMIT_BARS,
                "move_pct": round((close - entry) / entry * 100.0, 6) if entry else None,
                "result_pct": _result_pct(row["direction"], entry, close),
                "resolution_note": "time_limit_reached_without_touching_a_level",
                "settlement_rule": SETTLEMENT_RULE}
    # The old expiry field is deliberately no longer consulted: it made the settlement a
    # two-bar drift measurement. The stated bar limit above is the only time rule now.
    return None


def resolve(*, instrument: str, timeframe: str, candles: Iterable[Any],
            now_epoch: int | None = None, path: Path | None = None) -> list[dict[str, Any]]:
    """Settle every open candidate for this instrument and frame that the candles decide."""
    moment = int(now_epoch if now_epoch is not None else time.time())
    candle_list = list(candles)
    if not candle_list:
        return []
    db = _connect(path)
    try:
        rows = db.execute(
            "SELECT * FROM shadow_candidates WHERE status = ? AND instrument = ? AND timeframe = ?",
            (OPEN, instrument, timeframe)).fetchall()
        settled: list[dict[str, Any]] = []
        for row in rows:
            outcome = _resolve_row(row, candle_list, moment)
            if not outcome:
                continue
            db.execute(
                """UPDATE shadow_candidates SET status = ?, resolved_at = ?,
                   resolved_candle_ts = ?, resolved_price = ?, bars_to_resolution = ?,
                   move_pct = ?, result_pct = ?, net_result_pct = ?, resolution_note = ?,
                   settlement_rule = ?
                   WHERE candidate_id = ? AND status = ?""",
                (outcome["status"], outcome["resolved_at"], outcome["resolved_candle_ts"],
                 str(outcome["resolved_price"]), outcome["bars_to_resolution"],
                 outcome["move_pct"], outcome.get("result_pct"),
                 _net_of_cost(outcome.get("result_pct"), row["cost_pct"]),
                 outcome["resolution_note"], outcome.get("settlement_rule", SETTLEMENT_RULE),
                 row["candidate_id"], OPEN))
            settled.append({"candidate_id": row["candidate_id"], "instrument": instrument,
                            "timeframe": timeframe, **outcome})
        return settled
    finally:
        db.close()


# How many settled trades before a result means anything. Six proves nothing either way,
# and a win rate printed over six rows invites a conclusion the sample cannot carry.
SAMPLE_FOR_A_FIRST_READ = 50
SAMPLE_FOR_A_FIRM_READ = 100


def sample_verdict(settled: int, *, first_read: int = SAMPLE_FOR_A_FIRST_READ,
                   firm_read: int = SAMPLE_FOR_A_FIRM_READ) -> dict[str, Any]:
    """What the sample can and cannot support, in words that do not overstate it."""
    count = max(0, int(settled or 0))
    if count < first_read:
        return {
            "settled": count, "required": first_read, "verdict": "no_conclusion_yet",
            "statement": (f"{count} of {first_read} settled trades. Too few to say whether the "
                          "system works: a run of wins or losses this short is noise."),
        }
    if count < firm_read:
        return {
            "settled": count, "required": first_read, "verdict": "provisional",
            "statement": (f"{count} settled trades. Enough for a first reading and no more; the "
                          "number can still swing either way."),
        }
    return {
        "settled": count, "required": first_read, "verdict": "readable",
        "statement": (f"{count} settled trades. The sample is large enough to read, and still "
                      "covers one market regime."),
    }


def recent_closes(*, limit: int = 50, path: Path | None = None) -> list[dict[str, Any]]:
    """The book's settled rows, newest first, in the shape the loss brakes read."""
    db = _connect(path)
    try:
        rows = db.execute(
            "SELECT instrument, timeframe, status, resolved_at, result_pct, net_result_pct"
            " FROM shadow_candidates WHERE status != ?"
            " ORDER BY resolved_at DESC LIMIT ?",
            (OPEN, max(1, int(limit)))).fetchall()
    except sqlite3.OperationalError:
        rows = []
    finally:
        db.close()
    out = []
    for row in rows:
        item = dict(row)
        out.append({"symbol": item.get("instrument", ""), "timeframe": item.get("timeframe", ""),
                    "status": item.get("status", ""),
                    "closed_at": float(item.get("resolved_at") or 0),
                    "result_pct": item.get("result_pct"),
                    "net_result_pct": item.get("net_result_pct")})
    return out


def summary(path: Path | None = None) -> dict[str, Any]:
    """The running tally: how many candidates, how many targets, how many stops.

    Two different numbers, and they are not interchangeable. move_pct is the raw price
    change, which is what the levels did. result_pct is the same move signed by the
    candidate's own direction, which is what the trade did: positive when it went the
    candidate's way. Only result_pct may be read as performance, and it is the only one
    averaged into average_result_pct.
    """
    db = _connect(path)
    try:
        rows = [dict(row) for row in db.execute(
            "SELECT status, move_pct, result_pct, net_result_pct, cost_pct, cost_basis, "
            "bars_to_resolution, veto_verdict, local_verdict, local_status "
            "FROM shadow_candidates")]
    finally:
        db.close()
    counts = {OPEN: 0, TARGET: 0, STOP: 0, EXPIRED: 0}
    moves: list[float] = []
    results: list[float] = []
    nets: list[float] = []
    cost_basis: dict[str, int] = {}
    by_opinion: dict[str, dict[str, dict[str, Any]]] = {"local": {}, "provider": {}}
    # An absent local opinion is not an opinion and not a fault. Counting it by reason keeps
    # the sample clean and still shows why the model did not answer.
    local_absent: dict[str, int] = {}
    local_answered = 0
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
        if row["status"] != OPEN and row["move_pct"] is not None:
            moves.append(float(row["move_pct"]))
        if row["status"] != OPEN and row["result_pct"] is not None:
            results.append(float(row["result_pct"]))
        if row["status"] != OPEN and row["net_result_pct"] is not None:
            nets.append(float(row["net_result_pct"]))
        if str(row.get("local_verdict") or "").strip():
            local_answered += 1
        else:
            absence = str(row.get("local_status") or "").strip() or "not_recorded"
            local_absent[absence] = local_absent.get(absence, 0) + 1
        basis = str(row.get("cost_basis") or "") or "unobserved"
        cost_basis[basis] = cost_basis.get(basis, 0) + 1
        for opinion, column in (("local", "local_verdict"), ("provider", "veto_verdict")):
            verdict = str(row.get(column) or "").strip().lower()
            if not verdict:
                continue
            bucket = by_opinion[opinion].setdefault(verdict, {
                "candidates": 0, "settled": 0, TARGET: 0, STOP: 0, EXPIRED: 0, OPEN: 0,
                "move_pct": [], "result_pct": [], "net_result_pct": []})
            bucket["candidates"] += 1
            bucket[row["status"]] = bucket.get(row["status"], 0) + 1
            if row["status"] != OPEN:
                bucket["settled"] += 1
                if row["move_pct"] is not None:
                    bucket["move_pct"].append(float(row["move_pct"]))
                if row["result_pct"] is not None:
                    bucket["result_pct"].append(float(row["result_pct"]))
                if row["net_result_pct"] is not None:
                    bucket["net_result_pct"].append(float(row["net_result_pct"]))
    for opinion in by_opinion:
        for verdict, bucket in by_opinion[opinion].items():
            bucket["average_move_pct"] = (round(sum(bucket["move_pct"]) / len(bucket["move_pct"]), 6)
                                          if bucket["move_pct"] else None)
            bucket["average_result_pct"] = (round(sum(bucket["result_pct"]) / len(bucket["result_pct"]), 6)
                                            if bucket["result_pct"] else None)
            bucket["total_result_pct"] = (round(sum(bucket["result_pct"]), 6)
                                          if bucket["result_pct"] else None)
            bucket["average_net_result_pct"] = (round(sum(bucket["net_result_pct"]) / len(bucket["net_result_pct"]), 6)
                                                if bucket["net_result_pct"] else None)
            bucket["net_sample"] = len(bucket["net_result_pct"])
            bucket.pop("move_pct", None)
            bucket.pop("result_pct", None)
            bucket.pop("net_result_pct", None)
    settled_total = sum(counts.get(key, 0) for key in (TARGET, STOP, EXPIRED))
    return {
        "candidates": len(rows),
        "open": counts.get(OPEN, 0),
        "settled": settled_total,
        "sample": sample_verdict(settled_total),
        "targets_hit": counts.get(TARGET, 0),
        "stops_hit": counts.get(STOP, 0),
        "expired_untouched": counts.get(EXPIRED, 0),
        "average_move_pct": round(sum(moves) / len(moves), 6) if moves else None,
        "total_move_pct": round(sum(moves), 6) if moves else None,
        "average_result_pct": round(sum(results) / len(results), 6) if results else None,
        "total_result_pct": round(sum(results), 6) if results else None,
        # The money, after the spread and any commission that was actually observed.
        "average_net_result_pct": round(sum(nets) / len(nets), 6) if nets else None,
        "total_net_result_pct": round(sum(nets), 6) if nets else None,
        "net_sample": len(nets),
        "cost_basis": cost_basis,
        "by_opinion": by_opinion,
        "local_answered": local_answered,
        "local_absent": local_absent,
    }
