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

# The feed measurement is the primary source: the spread is observable whether or not a
# candidate appears, so it answers in one sweep what the ledger answers in a week. A pass is
# one hour's opinion, so an instrument is only cut once it has been measured across several
# distinct session hours - a spread at 3am Cairo is not a spread at the London open.
MIN_SESSION_HOURS = 3


def profile(path=None) -> dict[str, dict[str, Any]]:
    """Per instrument: scored rows, realised cost per R, and the pruning verdict.

    The verdict is taken on the realised figure - the mean of what the instrument's scored
    rows actually paid - because the account pays every row, not the middle one. The median
    is still reported beside it: it says whether a wide print or the whole distribution is
    what put the instrument over the ceiling, and that difference is worth reading even
    though it is not the number the decision uses.
    """
    import candidate_shadow
    import trade_cost

    stats = candidate_shadow.cost_stats_by_instrument(path=path)
    out: dict[str, dict[str, Any]] = {}
    for instrument, row in stats.items():
        enough = row["scored"] >= MIN_SCORED_ROWS
        decision_value = row.get("realised_cost_per_r", row["median_cost_per_r"])
        pruned = bool(enough and decision_value > trade_cost.MAX_COST_PER_R)
        out[instrument] = {
            **row,
            "pruned": pruned,
            "enough_rows": enough,
            "threshold_rows": MIN_SCORED_ROWS,
            "ceiling": trade_cost.MAX_COST_PER_R,
            "decision_value": "realised_cost_per_r",
            "reason": ("realised_cost_per_r_above_ceiling" if pruned
                       else "insufficient_rows" if not enough else "within_ceiling"),
        }
    return out




def feed_and_ledger(path=None) -> dict[str, dict[str, Any]]:
    """Both measurements side by side, per instrument, with their agreement stated.

    The ledger stays as the cross-check rather than the source: where both exist they should
    agree, and where they disagree the difference is reported instead of one silently winning.
    """
    import candidate_shadow
    import cost_probe
    import trade_cost

    ceiling = trade_cost.MAX_COST_PER_R
    feed = cost_probe.feed_profile()
    ledger = candidate_shadow.cost_stats_by_instrument(path=path)
    out: dict[str, dict[str, Any]] = {}
    for instrument in sorted(set(feed) | set(ledger)):
        feed_row = feed.get(instrument)
        ledger_row = ledger.get(instrument)
        pruned_by_feed = bool(feed_row and feed_row["enough_hours"]
                              and feed_row["median_cost_per_r"] > ceiling)
        pruned_by_ledger = bool(ledger_row and ledger_row["scored"] >= MIN_SCORED_ROWS
                                and ledger_row["median_cost_per_r"] > ceiling)
        agreement = None
        if feed_row and ledger_row:
            feed_side = feed_row["median_cost_per_r"] > ceiling
            ledger_side = ledger_row["median_cost_per_r"] > ceiling
            agreement = "agree" if feed_side == ledger_side else "disagree"
        out[instrument] = {
            "ceiling": ceiling,
            "feed": feed_row,
            "ledger": ledger_row,
            "pruned": pruned_by_feed or pruned_by_ledger,
            "pruned_by": ("feed" if pruned_by_feed else "") + ("ledger" if pruned_by_ledger else ""),
            "agreement": agreement,
            "thresholds": {"feed_session_hours": MIN_SESSION_HOURS,
                           "ledger_scored_rows": MIN_SCORED_ROWS},
        }
    return out


def pruned_instruments(path=None) -> dict[str, dict[str, Any]]:
    """Instruments the measurement has cut, with the numbers behind each decision."""
    return {name: row for name, row in feed_and_ledger(path=path).items() if row["pruned"]}


def slot_verdicts(path=None) -> dict[str, dict[str, Any]]:
    """Per slot: both measurements, the pruning verdict, and which source produced it.

    The slot is the unit that can pay or not. The same instrument is cheap on the hour and
    expensive on five minutes, because the stop shrinks with the frame and the spread does
    not, so pruning an instrument across every frame would throw away the frame it can pay on.
    """
    import candidate_shadow
    import cost_probe
    import trade_cost

    ceiling = trade_cost.MAX_COST_PER_R
    feed = cost_probe.feed_slot_profile()
    ledger = candidate_shadow.cost_stats_by_slot(path=path)
    out: dict[str, dict[str, Any]] = {}
    for key in sorted(set(feed) | set(ledger)):
        feed_row = feed.get(key)
        ledger_row = ledger.get(key)
        pruned_by_feed = bool(feed_row and feed_row["enough_hours"]
                              and feed_row["median_cost_per_r"] > ceiling)
        pruned_by_ledger = bool(ledger_row and ledger_row["scored"] >= MIN_SCORED_ROWS
                                and ledger_row["median_cost_per_r"] > ceiling)
        agreement = None
        if feed_row and ledger_row:
            feed_side = feed_row["median_cost_per_r"] > ceiling
            ledger_side = ledger_row["median_cost_per_r"] > ceiling
            agreement = "agree" if feed_side == ledger_side else "disagree"
        instrument, frame = key.split("|", 1)
        out[key] = {
            "instrument": instrument,
            "timeframe": frame,
            "ceiling": ceiling,
            "feed": feed_row,
            "ledger": ledger_row,
            "pruned": pruned_by_feed or pruned_by_ledger,
            "pruned_by": ("feed" if pruned_by_feed else "") + ("ledger" if pruned_by_ledger else ""),
            "agreement": agreement,
            "thresholds": {"feed_session_hours": MIN_SESSION_HOURS,
                           "ledger_scored_rows": MIN_SCORED_ROWS},
        }
    return out


def pruned_slots(path=None) -> dict[str, dict[str, Any]]:
    """The slots the measurement has cut, with the numbers behind each decision."""
    return {key: row for key, row in slot_verdicts(path=path).items() if row["pruned"]}
