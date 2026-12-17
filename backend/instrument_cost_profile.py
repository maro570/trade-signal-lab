"""Which instruments have earned their place in the scan universe, on measured cost.

The 5m candidates that reached the ledger were MXNJPY at 1.73 R and PLNJPY at 32.46 R: exotic
crosses whose spread dwarfs the stop, picked by the strategy engine because their candles look
like anyone else's. That is not a frame problem, so no frame change fixes it, and a metals or
exotic list would be a guess that goes stale the moment the universe changes.

The profile is therefore a measurement of the ledger: per instrument, how many rows carry an
observed cost per R, and what the median is. An instrument whose median is above the eligibility
ceiling, over enough rows to mean something, is pruned from the sweep - and because the profile
is recomputed from the ledger every time rather than stored as a decision, an instrument that
improves walks back in on its own numbers.

Why eight scored rows: the median of fewer than eight is set by a single observation - one
wide-spread hour is the middle value and therefore the decision. At eight, at least four rows
sit at or above the value, so no single print can prune an instrument. Rows are only scored
when the spread was actually observed, so an instrument that cannot be measured never
accumulates them and is never pruned on missing data.
"""
from __future__ import annotations

from typing import Any

MIN_SCORED_ROWS = 8


def profile(path=None) -> dict[str, dict[str, Any]]:
    """Per instrument: scored rows, median cost per R, and the pruning verdict."""
    import candidate_shadow
    import trade_cost

    stats = candidate_shadow.cost_stats_by_instrument(path=path)
    out: dict[str, dict[str, Any]] = {}
    for instrument, row in stats.items():
        enough = row["scored"] >= MIN_SCORED_ROWS
        pruned = bool(enough and row["median_cost_per_r"] > trade_cost.MAX_COST_PER_R)
        out[instrument] = {
            **row,
            "pruned": pruned,
            "enough_rows": enough,
            "threshold_rows": MIN_SCORED_ROWS,
            "ceiling": trade_cost.MAX_COST_PER_R,
            "reason": ("median_cost_per_r_above_ceiling" if pruned
                       else "insufficient_rows" if not enough else "within_ceiling"),
        }
    return out


def pruned_instruments(path=None) -> dict[str, dict[str, Any]]:
    """Only the instruments the measurement has pruned, with the numbers behind each."""
    return {name: row for name, row in profile(path=path).items() if row["pruned"]}
