"""How much the evidence actually agreed, as one number, so selectivity can be measured.

The user's instruction is a principle: take fewer trades, only the ones the system is most
sure about, and let the ledger decide where that line sits rather than taste. That needs
three things and this module is the first of them - a conviction score per candidate,
computed from what the ensemble and the strategies already produce, recorded beside the
outcome so it can be checked against what happened.

The score is deliberately simple and stated: the share of engines that agreed, and the
share of strategy weight that agreed. Magnitude of the forecast is recorded separately and
not folded in, because a big forecast that half the engines disagree with is not conviction.

The threshold is inert until the settled sample can carry it. A filter that flatters us is
worse than no filter, so the score is measured first and the line is drawn from outcomes.
"""
from __future__ import annotations

from typing import Any

# The score is built on the two quantities that actually vary across our candidates. The
# agreement terms are recorded as context but are not scored: agreement is a precondition for
# a candidate existing at all, so it measured 1.0 on every recorded candidate and separated
# nothing.
MAGNITUDE_WEIGHT = 0.6
MARGIN_WEIGHT = 0.4
# A forecast as large as the instrument's own ATR is the point where magnitude stops adding
# information about conviction.
MAGNITUDE_SATURATION = 1.0
CONFLUENCE_FLOOR = 3.0
# Below this many settled rows, any threshold is taste wearing a number's clothes.
MIN_SETTLED_FOR_LEARNED_THRESHOLD = 30


def _observed_cost(cost_pct: Any) -> float:
    """The instrument's own observed cost, or zero when it was never observed."""
    try:
        value = abs(float(cost_pct))
    except (TypeError, ValueError):
        return 0.0
    return value if value == value else 0.0


def _clamp(value: float) -> float:
    return 0.0 if value < 0.0 else 1.0 if value > 1.0 else value


def score(*, forecast_pct: Any, atr_pct: Any, strategy_score: Any,
          confluence_floor: float = CONFLUENCE_FLOOR,
          cost_pct: Any = None) -> float | None:
    """0 to 1, or None when the inputs cannot support a number.

    Two terms, both measured from what the ensemble and the confluence already produce:
    how large the forecast is against the instrument's own ATR, and how far the confluence
    sat above the floor it had to clear. None is not zero: an unmeasured candidate has no
    score, and pretending it scored zero would quietly rank it last.

    `cost_pct` is what this instrument actually costs to trade, observed from its own bid
    and ask. It is subtracted from the forecast before the magnitude term, because a move
    that the spread eats is not magnitude. Passing it is not optional in the live path:
    XAGUSD observed 0.0396% on the same 1m frame where AUDJPY observed 0.0106%, so a
    single shared cost assumption is wrong for at least one of them. When it is None the
    score is the gross one and `describe` says so rather than assuming a cost.
    """
    try:
        forecast = abs(float(forecast_pct))
        atr = abs(float(atr_pct))
        confluence = float(strategy_score)
    except (TypeError, ValueError):
        return None
    if not (forecast == forecast and atr == atr and confluence == confluence):
        return None                                  # NaN
    if atr <= 0.0:
        return None
    cost = _observed_cost(cost_pct)
    magnitude = _clamp(((forecast - cost) / atr) / MAGNITUDE_SATURATION)
    margin = _clamp((confluence - float(confluence_floor)) / max(1.0, float(confluence_floor)))
    return round(MAGNITUDE_WEIGHT * magnitude + MARGIN_WEIGHT * margin, 6)


def agreement_context(*, engines_agreeing: int, engines_total: int,
                      strategy_agreement_ratio: Any) -> dict[str, Any]:
    """The agreement terms, recorded beside the score rather than scored.

    They are a precondition for a candidate existing - fusion already requires all eight
    engines and a matching strategy direction - so they measured 1.0 on every recorded
    candidate. Kept as context because a future change to that precondition would show up
    here first.
    """
    try:
        total = int(engines_total)
        agreeing = int(engines_agreeing)
    except (TypeError, ValueError):
        return {"engine_share": None, "strategy_share": None}
    return {"engine_share": round(_clamp(agreeing / total), 6) if total > 0 else None,
            "strategy_share": (round(_clamp(float(strategy_agreement_ratio)), 6)
                               if isinstance(strategy_agreement_ratio, (int, float))
                               and not isinstance(strategy_agreement_ratio, bool) else None)}


def engines_agreeing(engine_report: dict[str, Any] | None, direction: str) -> int | None:
    """How many engines leaned the candidate's way, when the report says so per engine."""
    report = engine_report if isinstance(engine_report, dict) else {}
    wanted = str(direction or "").strip().upper()
    if wanted not in {"BUY", "SELL"}:
        return None
    rows = report.get("engines")
    if not isinstance(rows, list) or not rows:
        return None
    agreeing = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("direction", "")).strip().upper() == wanted:
            agreeing += 1
    return agreeing


def engines_total(engine_report: dict[str, Any] | None) -> int:
    report = engine_report if isinstance(engine_report, dict) else {}
    rows = report.get("engines")
    if isinstance(rows, list) and rows:
        return len(rows)
    try:
        return int(report.get("engines_succeeded") or 0)
    except (TypeError, ValueError):
        return 0


def threshold_default() -> float:
    """The shipped line: zero, so nothing is filtered until the ledger draws one."""
    return 0.0


def passes(score_value: Any, threshold: Any) -> bool:
    """Whether a candidate clears the line. An unknown score never clears a real line."""
    try:
        line = float(threshold)
    except (TypeError, ValueError):
        return True                                  # no usable line means no filter
    if line <= 0.0:
        return True
    try:
        value = float(score_value)
    except (TypeError, ValueError):
        return False
    if value != value:
        return False
    return value >= line


def learned_threshold(settled: list[dict[str, Any]], *, minimum_settled: int | None = None,
                      top_share: float = 0.2) -> dict[str, Any]:
    """Where the line would sit if we only took the best fifth, and whether that is earned.

    Returns learned False with the reason until there are enough settled rows, so a record
    can never claim a number was learned from a sample that cannot carry it.
    """
    floor = MIN_SETTLED_FOR_LEARNED_THRESHOLD if minimum_settled is None else int(minimum_settled)
    rows = [row for row in settled or []
            if isinstance(row, dict) and isinstance(row.get("conviction"), (int, float))]
    if len(rows) < max(1, floor):
        return {"learned": False, "threshold": threshold_default(), "settled": len(rows),
                "required": max(1, floor),
                "reason": "sample_too_small_to_learn_a_threshold"}
    ordered = sorted(rows, key=lambda row: float(row["conviction"]), reverse=True)
    cut = max(1, int(round(len(ordered) * max(0.0, min(1.0, float(top_share))))))
    return {"learned": True, "threshold": round(float(ordered[cut - 1]["conviction"]), 6),
            "settled": len(ordered), "required": max(1, floor), "top_share": top_share,
            "reason": "learned_from_settled_rows"}


def describe(*, forecast_pct: Any, atr_pct: Any, strategy_score: Any,
             confluence_floor: float = CONFLUENCE_FLOOR,
             cost_pct: Any = None) -> dict[str, Any]:
    """The score with the inputs it was made from, so the ledger can show the arithmetic.

    Gross and net are both recorded: a candidate whose cost ate most of its forecast should
    be visible as that, not as a mysteriously low score.
    """
    score_value = score(forecast_pct=forecast_pct, atr_pct=atr_pct,
                        strategy_score=strategy_score, confluence_floor=confluence_floor,
                        cost_pct=cost_pct)
    try:
        gross = abs(float(forecast_pct))
    except (TypeError, ValueError):
        gross = None
    cost = _observed_cost(cost_pct)
    return {"score": score_value, "forecast_pct": gross, "cost_pct": cost,
            "net_forecast_pct": None if gross is None else round(max(0.0, gross - cost), 6),
            "cost_applied": cost_pct is not None and cost > 0.0}
