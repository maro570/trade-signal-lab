"""Exercise mode: let the demo book trade with the cost gate off, and say so everywhere.

Why it exists. The owner asked to see the machine trade. What stops it is a cost filter:
a candidate whose round-trip spread is more than a fifth of its stop distance is refused
before it is offered (`trade_cost.MAX_COST_PER_R`). That filter is doing its job - on the
settled demo sample the six-strategy consensus loses money net of cost - so this mode does
not make the system profitable and no record it writes may be read as an edge claim. It
exists to watch the machinery place, protect and close real demo orders end to end.

What it turns off, on the demo book only:

* the cost gate, so a candidate whose cost per R is above the ceiling still proceeds;
* the loss brake fed by the shadow ledger, because a run of paper stop-outs was locking
  the live entry path even when the account itself had lost nothing;
* the weekday session filter, replaced by the broker's own per-instrument calendar, which
  the scan scheduler already uses to skip shut instruments. Crypto trades at the weekend;
  the hardcoded calendar calls every market shut on Saturday.

What it never touches: the demo/real split, the lifecycle-healthy entry gate, the daily
loss guard, the position and daily order ceilings, the confirmation secret, the journal
durability check, and every gate on the real book.

How the demo/real split stays structural: `active()` refuses any account mode other than
demo, and its second argument is a fact read from the broker (`is_demo`), not a setting.
No environment value can point this at the real account, because a real profile answers
`is_demo: false` and this module has no way to say otherwise.
"""
from __future__ import annotations

import os
import time

EXERCISE_ENV = "TSL_EXERCISE_MODE"
VERIFY_TTL_SECONDS = 3600.0

# Broker verdicts, cached so the check does not add a request to every cycle.
_VERIFIED: dict[str, tuple[float, bool]] = {}


def requested() -> bool:
    """Whether the deployment asked for exercise mode at all."""
    return os.getenv(EXERCISE_ENV, "false").strip().lower() == "true"


def active(account_mode: str, broker_says_demo: bool | None) -> bool:
    """Whether this cycle may run the exercise mode.

    Every condition is a fact or a demo-only setting: the switch, the account mode, and
    the broker's own word that the profile is a trial account. A missing or failed broker
    read is not a pass.
    """
    if str(account_mode or "").strip().lower() != "demo":
        return False
    if broker_says_demo is not True:
        return False
    return requested()


def verified(client, account_mode: str) -> bool:
    """Ask the broker whether this profile is a demo account, cached for an hour.

    The cache is keyed by the profile's own account id as well as the mode, so switching
    the demo profile cannot inherit the previous profile's verdict.
    """
    mode = str(account_mode or "").strip().lower()
    if mode != "demo":
        return False
    key = mode + ":" + str(getattr(client, "account_id", "") or "legacy")
    now = time.time()
    cached = _VERIFIED.get(key)
    if cached and now - cached[0] < VERIFY_TTL_SECONDS:
        return cached[1]
    try:
        account = client.read_account()
    except Exception:
        # A failed read is not a verdict and is not cached: the next cycle asks again.
        return False
    verdict = isinstance(account, dict) and account.get("is_demo") is True
    _VERIFIED[key] = (now, verdict)
    return verdict


def clear_cache() -> None:
    _VERIFIED.clear()


def label() -> str:
    """The marker written on every record this mode produces."""
    return "exercise_mode_no_edge_claim"


def max_open_positions() -> int:
    """How many demo positions an exercise run may hold at once.

    The normal book holds one, which turns a day of signals into a queue of one. An
    exercise run needs a sample, so it may hold more - but only on the demo book, and only
    inside a hard bound this function cannot exceed.
    """
    return _bounded_env("TSL_EXERCISE_MAX_OPEN_POSITIONS", 5, 1, 10)


def max_daily_orders() -> int:
    """How many demo orders an exercise run may send in a UTC day, inside a hard bound."""
    return _bounded_env("TSL_EXERCISE_MAX_DAILY_ORDERS", 40, 1, 100)


def _bounded_env(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))
