"""Data mode: let the demo book trade enough to be measured, and label every record it makes.

Why it exists. The demo book made one closed trade in eight days. Every gate that refused a
trade was doing its documented job - the calibration gate wants 1,314 non-overlapping
observations before an engine may trade a cell, and the cost ceiling refuses a candidate whose
spread is a fifth of its risk - but the result is a book with no sample, and a book with no
sample cannot answer the only question left: which of these engines and strategies is worth
anything after cost.

So this mode widens the entry path on the demo book and records what each layer said while it
does. It is a measurement mode, not a profitability claim, and its label travels on every row
it produces.

What it changes, demo only:

* the calibration gate stops refusing entries, but its verdict is written on every signal it
  would have refused, so the gate's own prediction can be scored against the outcomes later;
* the cost-per-R ceiling and the paper loss brake stop refusing entries, with the measured
  cost still recorded on every trade and every signal;
* the weekday session filter is replaced by the broker's own calendar, which the scan already
  uses to skip shut instruments;
* the ceilings rise to the data-mode numbers below, which are bounded here and cannot be
  raised past them by configuration;
* the daily realised-loss guard records its verdict instead of halting the day (owner's
  decision, 2026-12-29: the book should open through the day). The breach is written on the
  state and on the candidate, so the day's loss stays visible rather than disappearing.

What it never touches: the demo/real split, the daily realised-loss guard, the stop/target
geometry, per-trade risk sizing, the lifecycle-healthy requirement, the confirmation secret,
and every gate on the real book. `active()` requires the broker itself to say the profile is a
trial account, so no environment value can point this at real.
"""
from __future__ import annotations

import os

MODE_ENV = "TSL_DEMO_DATA_MODE"
# Bounds the deployment cannot exceed. Five to ten entries a day is the sample this mode
# exists for; a hundred would be a different experiment with the same name.
# The defaults are the ceilings, by the owner's decision of 2026-12-29: the book should be
# able to open through the day rather than spend it at four positions. The ceilings still
# bound the deployment, and configuration can only lower the numbers, never raise them.
MAX_OPEN_DEFAULT = 8
MAX_OPEN_CEILING = 8
MAX_DAILY_DEFAULT = 20
MAX_DAILY_CEILING = 20


def requested() -> bool:
    """Whether data mode is switched on. On by default; the setting can only turn it off.

    It started as an opt-in environment value, and that was the wrong default: the mode exists
    to produce the sample the demo book is for, and a switch that lives in a hosting panel is a
    switch that is never flipped. So the demo book runs it unless someone explicitly turns it
    off, and `active()` still refuses anything that is not a broker-confirmed trial account.
    """
    return os.getenv(MODE_ENV, "true").strip().lower() == "true"


def active(account_mode: str, broker_says_demo: bool | None) -> bool:
    """Whether this cycle may run data mode: the demo book, the broker's word, and not switched off."""
    if str(account_mode or "").strip().lower() != "demo":
        return False
    if broker_says_demo is not True:
        return False
    return requested()


def max_open_positions() -> int:
    """How many demo positions a data run may hold at once."""
    return _bounded(MODE_ENV + "_MAX_OPEN_POSITIONS", MAX_OPEN_DEFAULT, 1, MAX_OPEN_CEILING)


def max_daily_orders() -> int:
    """How many demo orders a data run may send in a UTC day."""
    return _bounded(MODE_ENV + "_MAX_DAILY_ORDERS", MAX_DAILY_DEFAULT, 1, MAX_DAILY_CEILING)


def label() -> str:
    """The marker written on every record this mode produces."""
    return "demo_data_mode_no_edge_claim"


def _bounded(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))
