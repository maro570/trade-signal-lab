"""Auto-live Exness trading state + pure risk logic. Orders are sent by main.py through the
existing guarded open-position path; this module never talks to the broker."""
from __future__ import annotations
import math, os, sqlite3, threading
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any
from timeframe_catalog import TIMEFRAME_SECONDS

INTERVALS = TIMEFRAME_SECONDS
DEFAULTS = {"armed": "0", "account_mode": "demo", "instrument": "EURUSD", "timeframe": "5m",
            "min_score": "90", "position_value": "100.00", "last_candle_ts": "0", "failures": "0",
            "halted_reason": "", "last_decision": "", "last_reason": "", "last_run_at": "", "market_data_cooldown_until": "0",
            "day": "", "day_equity": "", "orders_sent": "0", "ai_provider": "",
            "pending_candidate": "", "pending_expires_at": "0", "pending_candidate_id": "",
            "require_trade_approval": "1", "scan_all": "0", "scan_cursor": "0", "scan_total": "0", "last_scan_key": "", "scan_processed": "0", "scan_skipped": "0", "scan_last_instrument": "", "scan_last_timeframe": "", "scan_candle_cursors": "{}", "scan_slot_looked_at": "{}", "scan_recent_candidates": "[]", "research_only": "0",
            # Two counters that keep a cheap skip honest: a slot evaluated with no signal is
            # an evaluation, and a slot skipped because the instrument is shut is not.
            "scan_no_signal": "0", "scan_closed_skipped": "0", "scan_wait_forecast_sampled": "0", "conviction_threshold": "0", "scan_below_conviction": "0", "scan_blocked_by_lockout": "0", "scan_lockout_check_failures": "0",
            "candidates_without_cost": "0",
            # The refusal counter beside it: a cycle that refuses an unmeasured candidate
            # writes this key, and a key the state dict does not know raises on write, which
            # took the whole cycle down instead of counting a refusal.
            "candidates_without_cost_refused": "0",
            # The veto override counter, for the same reason: data mode records a provider
            # veto instead of enforcing it, and a key the state does not know would take the
            # cycle down rather than count the override.
            "candidates_veto_overridden": "0",
            # Data mode's record of a breached daily loss limit it did not enforce.
            "daily_loss_limit_recorded": "0", "daily_loss_limit_detail": "",
            # The balance the data run started with, and the floor it reached if it did.
            "data_mode_baseline_balance": "", "data_mode_balance_floor_reached": "",
            # Submissions the journal could not tie to a broker operation id.
            "unresolved_submissions": "0",
            # Slots refused because a strategy family voted the other way. The engine enters
            # alone, so this is the only thing the strategy layer can still do to it. The
            # previous key is kept beside it: an image that pairs an older main.py with this
            # file would otherwise raise KeyError on every slot and kill the cycle, and a
            # harmless unused key is cheaper than a dead pipeline.
            "scan_engine_opposed": "0", "scan_engine_unconfirmed": "0",
            "daily_loss_guard_status": "never_run", "daily_loss_guard_day": "",
            "daily_loss_guard_last_attempt_at": "", "daily_loss_guard_last_success_at": "",
            "daily_loss_guard_reason": "", "daily_loss_guard_detail": "{}",
            "scan_last_cycle_seconds": "", "lifecycle_last_check_at": "", "lifecycle_status": "not_checked", "lifecycle_positions_count": "0", "lifecycle_last_error": "", "lifecycle_demo_last_check_at": "", "lifecycle_demo_status": "not_checked", "lifecycle_demo_positions_count": "0", "lifecycle_demo_last_error": "", "lifecycle_real_last_check_at": "", "lifecycle_real_status": "not_checked", "lifecycle_real_positions_count": "0", "lifecycle_real_last_error": "",
            # Whether the position supervisor could read the broker's own snapshot, and when.
            # The book is only known to be flat from a snapshot that actually came back.
            "unprotected_positions": "", "unprotected_positions_count": "",
            "broker_closed_profit_total": "", "broker_closed_profit_count": "",
            "project_profit_total": "", "project_profit_deals": "",
            "position_snapshot_ok_at": "", "position_snapshot_error": "",
            # The snapshot's own shape and the supervisor's verdict. A state key that is not
            # declared here raises on write, and a write inside the supervisor's try block took
            # the whole pass down with it: no registration, no binding, no exits.
            "position_snapshot_keys": "", "position_snapshot_type": "",
            "position_snapshot_count": "", "position_snapshot_fields": "",
            "position_snapshot_instrument": "", "position_snapshot_direction": "",
            "position_snapshot_id": "",
            "supervisor_at": "", "supervisor_error": "", "supervisor_registered": "",
            "supervisor_closed": "", "supervisor_errors": "",
            "supervisor_report_type": "", "supervisor_report_keys": "",
            "history_sync_status": "", "history_sync_pages": "", "history_sync_items": "",
            "history_sync_deals": "", "history_sync_at": "",
            "history_sync_started": "",
            "history_sync_state": "", "history_sync_window": "", "history_sync_coverage": "",
            "history_sync_items_total": "", "history_sync_complete": "",
            # The last measured net dollar exposure across the book, published so the cap can
            # be read from the running process rather than inferred from configuration.
            "usd_exposure_net": "", "usd_exposure_at": "",
            # The BTC trend paper journal writes its last pass here. Without the key, set_state
            # raised KeyError and the paper rule recorded nothing at all - a rule that was on the
            # books as "running" while every cycle died before it wrote a row.
            "btc_trend_paper_last": "",
            # The off-site backup runner's own record. Registered here on purpose: the BTC
            # paper journal taught us what happens when a writer's key is not in this dict -
            # it raises every cycle and nothing is written while the feature reads as on.
            "backup_last_at": "", "backup_last_ok": "", "backup_last_rows": "",
            "backup_last_error": ""}


_ACCOUNT_SCOPE = __import__("contextvars").ContextVar("tsl_auto_live_account", default=None)
_ACTIVE_ACCOUNT_LOCK = threading.RLock()


def _db() -> sqlite3.Connection:
    base = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    path = Path(os.getenv("TSL_AUTO_LIVE_DB_PATH", str(base / "auto_live.sqlite3")))
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=10, isolation_level=None)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE IF NOT EXISTS auto_live_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    # Idempotent, lossless migration of the former single-account state.
    # A marker is committed in the same SQLite transaction as every copied row:
    # an interrupted/legacy partial migration is safely completed on next open.
    rows = dict(con.execute("SELECT key,value FROM auto_live_state"))
    if rows and rows.get("__legacy_migration_complete__") != "1":
        legacy_mode = rows.get("account_mode", rows.get("__active_account__", "demo"))
        if legacy_mode not in {"demo", "real"}:
            legacy_mode = rows.get("__active_account__", "demo")
        if legacy_mode not in {"demo", "real"}:
            legacy_mode = "demo"
        con.execute("BEGIN IMMEDIATE")
        try:
            for key in DEFAULTS:
                if key in rows:
                    con.execute("INSERT OR IGNORE INTO auto_live_state(key,value) VALUES(?,?)",
                                (f"{legacy_mode}:{key}", rows[key]))
            con.execute("INSERT OR IGNORE INTO auto_live_state(key,value) VALUES('__active_account__',?)",
                        (legacy_mode,))
            con.execute("INSERT OR REPLACE INTO auto_live_state(key,value) VALUES('__legacy_migration_complete__','1')")
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
    con.execute("INSERT OR IGNORE INTO auto_live_state(key,value) VALUES('__active_account__','demo')")
    return con


def active_account() -> str:
    con = _db()
    try:
        value = con.execute("SELECT value FROM auto_live_state WHERE key='__active_account__'").fetchone()
        mode = value[0] if value else "demo"
        return mode if mode in {"demo", "real"} else "demo"
    finally:
        con.close()


def select_account(mode: str) -> None:
    if mode not in {"demo", "real"}:
        raise ValueError("account_mode must be demo or real")
    # Wait for an in-flight selected-account cycle to finish before changing
    # the active profile. A successful switch therefore cannot be followed by
    # an order from the account that was just left.
    with _ACTIVE_ACCOUNT_LOCK:
        con = _db()
        try:
            con.execute("INSERT INTO auto_live_state(key,value) VALUES('__active_account__',?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (mode,))
        finally:
            con.close()


def active_account_cycle():
    """Serialize a full broker cycle against account switches and yield its mode."""
    from contextlib import contextmanager
    @contextmanager
    def _cycle():
        with _ACTIVE_ACCOUNT_LOCK:
            mode = active_account()
            with account_scope(mode):
                yield mode
    return _cycle()


def account_scope(mode: str):
    """Context manager isolating all state reads/writes for one account."""
    from contextlib import contextmanager
    @contextmanager
    def _scope():
        if mode not in {"demo", "real"}:
            raise ValueError("account_mode must be demo or real")
        token = _ACCOUNT_SCOPE.set(mode)
        try:
            yield
        finally:
            _ACCOUNT_SCOPE.reset(token)
    return _scope()


def get_state(mode: str | None = None) -> dict[str, str]:
    selected = mode or _ACCOUNT_SCOPE.get() or active_account()
    if selected not in {"demo", "real"}:
        selected = "demo"
    con = _db()
    try:
        state = dict(DEFAULTS)
        state.update({k.split(":", 1)[1]: v for k, v in con.execute(
            "SELECT key,value FROM auto_live_state WHERE key LIKE ?", (selected + ":%",))})
        state["account_mode"] = selected
        return state
    finally:
        con.close()


def set_state(**values: Any) -> None:
    explicit_mode = values.pop("account_mode", None)
    selected = explicit_mode or _ACCOUNT_SCOPE.get() or active_account()
    if selected not in {"demo", "real"}:
        raise ValueError("account_mode must be demo or real")
    # account_mode selects the namespace for this write only. Changing the
    # globally active broker account is exclusively select_account()'s job.
    con = _db()
    try:
        for key, value in values.items():
            if key not in DEFAULTS:
                raise KeyError(key)
            con.execute("INSERT INTO auto_live_state(key,value) VALUES(?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (f"{selected}:{key}", str(value)))
    finally:
        con.close()


def halt(reason: str, mode: str | None = None) -> None:
    selected = mode or _ACCOUNT_SCOPE.get() or active_account()
    with account_scope(selected):
        set_state(armed="0", research_only="0", halted_reason=reason[:200])

def atr(candles: list[dict[str, float]], period: int = 14) -> float:
    rows = candles[-(period + 1):]
    trs = []
    for i, c in enumerate(rows):
        prev = float(rows[i - 1]["close"]) if i else float(c["close"])
        trs.append(max(c["high"] - c["low"], abs(c["high"] - prev), abs(c["low"] - prev)))
    return sum(trs[-period:]) / min(period, len(trs))


# The geometry the order path places, published from here so the payload and the orders
# cannot drift apart: a 1.5 ATR stop and a 1.0R target.
STOP_ATR = 3.0
TARGET_ATR = 3.0


def compute_levels(direction: str, candles: list[dict[str, float]], digits: int,
                   target_ratio: float = TARGET_ATR / STOP_ATR) -> dict[str, str]:
    """ATR-based SL (1.5x) and TP (target_ratio x that stop), quantized to price digits.

    The target is 1.0R by default: the 24 December cost study (47k trades) measured the
    average move the market delivers at 0.96R, so a 1.33R target was a geometry the market
    rarely reaches and it turned winners into stop-outs on the clock instead.
    """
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
    ratio = float(target_ratio)
    if not math.isfinite(ratio) or ratio <= 0:
        raise ValueError("invalid_target_ratio")
    sl, tp = fmt(entry - sign * STOP_ATR * a), fmt(entry + sign * STOP_ATR * a * ratio)
    if Decimal(sl) <= 0 or Decimal(tp) <= 0 or sl == tp:
        raise ValueError("invalid_levels")
    return {"entry": fmt(entry), "stop_loss": sl, "take_profit": tp}



def size_position(position_value: str, entry_price: str | float, conditions: dict[str, Any],
                  account_currency: str, hard_cap: str = "0.10",
                  quote_rate_to_account: str | float | None = None) -> dict[str, str]:
    """Turn a target notional into the lot the broker will accept.

    The position value is a target, not a demand: the volume is clamped into the band the
    instrument allows and the actual notional is reported back. Refusing instead of clamping
    meant a single global value could only ever satisfy one symbol, because every symbol's
    minimum lot equalled the cap, so every other candidate died on the minimum or the cap
    after the engines had already agreed.

    A quote currency that is not the account currency is sizeable when the caller supplies
    the rate between them (`quote_rate_to_account`: one unit of the quote currency in the
    account currency). Without that rate it still fails closed, because guessing a rate is
    guessing a position size.

    Still fails closed on the genuine impossibilities: a missing conversion rate, missing
    conversion metadata, and an instrument whose minimum lot is already above the
    configured cap.
    """
    from decimal import Decimal, InvalidOperation, ROUND_FLOOR
    try:
        amount = Decimal(str(position_value))
        price = Decimal(str(entry_price))
        contract = Decimal(str(conditions["contract_size"]))
        minimum = Decimal(str(conditions["volume_min"]))
        maximum = Decimal(str(conditions["volume_max"]))
        step = Decimal(str(conditions["volume_step"]))
        cap = Decimal(str(hard_cap))
    except (KeyError, InvalidOperation, TypeError, ValueError):
        raise ValueError("notional_conversion_metadata_unavailable") from None
    quote = str(conditions.get("quote_currency", "")).upper()
    currency = str(account_currency or "").upper()
    vals = (amount, price, contract, minimum, maximum, step, cap)
    if not all(v.is_finite() and v > 0 for v in vals):
        raise ValueError("notional_conversion_values_invalid")
    if not quote or not currency:
        raise ValueError("notional_currency_conversion_not_supported_for_this_instrument")
    if quote == currency:
        rate = Decimal(1)
        rate_source = "quote_is_account_currency"
    else:
        try:
            rate = Decimal(str(quote_rate_to_account))
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError("notional_currency_conversion_not_supported_for_this_instrument") from None
        if not rate.is_finite() or rate <= 0:
            raise ValueError("notional_currency_conversion_not_supported_for_this_instrument")
        rate_source = "converted_quote_currency"

    allowed_max = min(maximum, cap)
    if minimum > allowed_max:
        # Even one step cannot fit under the cap, so no clamp exists for this instrument.
        raise ValueError("instrument_minimum_volume_exceeds_configured_cap")

    # One lot is contract * price in the quote currency; the rate turns that into the
    # account currency the position value is stated in.
    target_volume = amount / (contract * price * rate)
    if target_volume < minimum:
        volume, clamped = minimum, "minimum"
    elif target_volume > allowed_max:
        volume, clamped = allowed_max, "cap"
    else:
        steps = ((target_volume - minimum) / step).to_integral_value(rounding=ROUND_FLOOR)
        volume, clamped = minimum + steps * step, "none"
        if volume > allowed_max:
            volume, clamped = allowed_max, "cap"
    notional = volume * contract * price * rate
    return {
        "volume": format(volume.normalize(), "f"),
        "notional": format(notional.quantize(Decimal("0.01")), "f"),
        "notional_quote": format((volume * contract * price).quantize(Decimal("0.01")), "f"),
        "quote_currency": quote,
        "quote_rate_to_account": format(rate.normalize(), "f"),
        "conversion": rate_source,
        "requested_notional": format(amount.quantize(Decimal("0.01")), "f"),
        "clamped": clamped,
        "volume_min": format(minimum.normalize(), "f"),
        "volume_max": format(maximum.normalize(), "f"),
        "volume_cap": format(cap.normalize(), "f"),
    }


def volume_for_notional(position_value: str, entry_price: str | float, conditions: dict[str, Any],
                        account_currency: str, hard_cap: str = "0.10") -> tuple[str, str]:
    """The (lots, notional) pair from size_position, for callers that only need those two."""
    sized = size_position(position_value, entry_price, conditions, account_currency, hard_cap=hard_cap)
    return sized["volume"], sized["notional"]


def signal_blockers(analysis: dict[str, Any], min_score: int) -> list[str]:
    out = []
    if str(analysis.get("direction", "WAIT")).upper() not in {"BUY", "SELL"}: out.append("no_directional_signal")
    if int(analysis.get("score", 0) or 0) < min_score: out.append("score_below_threshold")
    if str(analysis.get("quality", "rejected")) != "accepted": out.append("analysis_quality_not_accepted")
    if str(analysis.get("regime", "unknown")) != "trend": out.append("market_regime_not_trending")
    return out


def daily_loss_breached(state: dict[str, str], equity: float, max_loss_pct: float, now: datetime | None = None) -> tuple[bool, dict[str, str]]:
    """Legacy equity-only helper; production order gates use daily_realized_risk.py."""
    if not math.isfinite(equity) or equity <= 0:
        raise ValueError("equity_unavailable")
    today = (now or datetime.now(timezone.utc)).date().isoformat()
    updates: dict[str, str] = {}
    if state.get("day") != today or not state.get("day_equity"):
        updates = {"day": today, "day_equity": repr(equity)}
        return False, updates
    base = float(state["day_equity"])
    return equity <= base * (1 - max_loss_pct / 100.0), updates
