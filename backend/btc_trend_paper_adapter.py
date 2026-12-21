"""Glue between the app's own stores and the BTCUSD trend paper journal.

Two facts the journal needs and the app already holds:

* the account's measured spread for BTCUSD, from the feed cost samples that `cost_probe`
  writes (the same store the 0.0136% figure came from);
* the broker's swap rate for BTCUSD, from the instrument rules `exness_universe` already
  collects (`swap_long`, `swap_short`, `swap_multipliers`).

Both adapters return `(value, source)` and return `(None, "unmeasured...")` rather than a zero
when the store has nothing. A missing cost is recorded as missing: the journal's whole purpose
is to find out what these two numbers actually are, so guessing them would defeat it.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

INSTRUMENT = "BTCUSD"
# A swap of more than this percent of notional per night is not a percent: the broker quotes
# swap per lot in account currency, and reading that as a percentage would charge the account
# hundreds of times what it pays. The bound is wide enough for any real crypto swap (a few
# tenths of a percent a night) and narrow enough to catch the unit being wrong.
MAX_PLAUSIBLE_SWAP_PCT_PER_DAY = 5.0


def _cost_db_path() -> Path | None:
    try:
        from cost_probe import _path as cost_path  # same store the probe writes
    except Exception:
        return None
    try:
        return Path(cost_path())
    except Exception:
        return None


def measured_spread(instrument: str = INSTRUMENT, *, db_path: Path | None = None,
                    max_age_hours: float = 48.0, now: int | None = None
                    ) -> tuple[float | None, str]:
    """The newest measured spread for the instrument, or None with the reason.

    A stale sample is not used: a spread from three weeks ago is not what the account pays at
    this week's close, and the journal would then be recording a fiction with a timestamp on it.
    """
    path = db_path or _cost_db_path()
    if path is None or not Path(path).exists():
        return None, "unmeasured:no_cost_store"
    stamp = int(now if now is not None else time.time())
    try:
        db = sqlite3.connect(str(path), timeout=10)
        db.row_factory = sqlite3.Row
        try:
            row = db.execute(
                "SELECT spread_pct, sampled_at FROM feed_cost_samples"
                " WHERE instrument = ? AND spread_pct IS NOT NULL"
                " ORDER BY sampled_at DESC LIMIT 1", (instrument.upper(),)).fetchone()
        finally:
            db.close()
    except sqlite3.Error as error:
        return None, f"unmeasured:cost_store_error:{type(error).__name__}"
    if row is None:
        return None, "unmeasured:no_sample_for_instrument"
    age_hours = max(0.0, (stamp - int(row["sampled_at"])) / 3600.0)
    if age_hours > max_age_hours:
        return None, f"unmeasured:stale_sample_{age_hours:.1f}h"
    return float(row["spread_pct"]), f"feed_cost_sample@{int(row['sampled_at'])}"


def swap_per_day_pct(rules: dict[str, Any] | None, direction: int) -> tuple[float | None, str]:
    """The broker's swap for one night, as a signed percent of notional: cost positive.

    Exness quotes swap per lot in the instrument's own units (`swap_long` for a long, `swap_short`
    for a short), and `swap_multipliers` says which nights are charged more than once. Until the
    unit is confirmed against a settled swap deal, the value is passed through as a percent and
    the source string carries the raw fields, so the data says what was assumed instead of
    hiding it.
    """
    if not isinstance(rules, dict):
        return None, "unmeasured:no_instrument_rules"
    key = "swap_long" if int(direction) > 0 else "swap_short"
    raw = rules.get(key)
    if raw is None:
        return None, f"unmeasured:no_{key}"
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None, f"unmeasured:{key}_not_a_number"
    if abs(value) > MAX_PLAUSIBLE_SWAP_PCT_PER_DAY:
        return None, (f"unmeasured:{key}_unit_implausible_{raw}"
                      f";limit={MAX_PLAUSIBLE_SWAP_PCT_PER_DAY}")
    multipliers = rules.get("swap_multipliers")
    source = f"exness_rules:{key}={raw}"
    if multipliers is not None:
        source += f";swap_multipliers={multipliers}"
    # A negative broker swap is a debit; the journal subtracts what it is given, so flip the sign.
    return (-value, source)
