"""A selectable variant that trades less and wins more often, measured rather than argued.

The user asked for the mode directly: fewer trades, a smaller target, a stricter entry, so
the trade-off between win rate and payoff is settled on our own data instead of in
conversation. This module states the modes and nothing else - the balanced default is
unchanged, and the high-win-rate variant is opt-in per account.

It deliberately does not decide the outcome. A mode that wins more often and nets less is a
finding, not a success, so `report` puts win rate and net result side by side and refuses to
collapse them into one score.
"""
from __future__ import annotations

from typing import Any

BALANCED = "balanced"
HIGH_WIN_RATE = "high_win_rate"

# The candidate builder refuses any candidate whose planned ratio is below this, so a mode
# cannot quietly set a target it would then have rejected.
MINIMUM_RISK_REWARD = 1.25

MODES: dict[str, dict[str, Any]] = {
    BALANCED: {
        "target_multiple": 4.0 / 3.0,     # the shipped default: stop from volatility, target 4/3 of it
        "minimum_weighted_score": None,   # unchanged: whatever the strategy config holds
        "minimum_agreement": None,
        "description": "the shipped default",
    },
    HIGH_WIN_RATE: {
        # A nearer target is reached more often and pays less. That is the whole trade.
        "target_multiple": 1.0,
        # A stricter entry: only the strongest confluence, with near-unanimous agreement.
        "minimum_weighted_score": 4.5,
        "minimum_agreement": 0.8,
        "description": "nearer target, stricter entry",
    },
}


def mode_names() -> list[str]:
    return list(MODES)


def resolve(name: Any) -> dict[str, Any]:
    """The mode's settings, falling back to the default rather than to an invented one."""
    key = str(name or "").strip()
    return dict(MODES.get(key) or MODES[BALANCED])


def target_multiple(name: Any) -> float:
    """The multiple of the stop distance used for the target, never below the hard floor."""
    multiple = float(resolve(name).get("target_multiple") or 0.0)
    return max(MINIMUM_RISK_REWARD, multiple)


def strategy_overrides(name: Any) -> dict[str, float]:
    """The thresholds to apply for this mode, empty when the mode changes none."""
    settings = resolve(name)
    out: dict[str, float] = {}
    for key in ("minimum_weighted_score", "minimum_agreement"):
        value = settings.get(key)
        if value is not None:
            out[key] = float(value)
    return out


def report(rows: list[dict[str, Any]], *, mode: str) -> dict[str, Any]:
    """Win rate and net side by side. Neither is presented as the verdict on its own."""
    settled = [row for row in rows or []
               if isinstance(row, dict) and row.get("net_result_pct") is not None]
    wins = sum(1 for row in settled if float(row["net_result_pct"]) > 0)
    net = sum(float(row["net_result_pct"]) for row in settled)
    return {
        "mode": str(mode or BALANCED),
        "settled": len(settled),
        "wins": wins,
        "win_rate": round(wins / len(settled), 4) if settled else None,
        "total_net_result_pct": round(net, 6) if settled else None,
        "average_net_result_pct": round(net / len(settled), 6) if settled else None,
        "note": "win rate and net are reported together; a higher win rate at a lower net is a finding, not a win",
    }
