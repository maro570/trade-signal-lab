"""One system: every engine, every strategy, one risk layer, one journal.

The project built a stack in December and then took most of it apart, because every part
measured worse than doing nothing. On 2026-12-21 the owner asked for all of it assembled
again in one place, on the new server, with the honest parts left honest. That is what this
package is:

    engines.py    all nine approved engines, each either running, available, or unavailable
                  with the exact missing piece named
    pipeline.py   one cycle: candles -> engines -> strategies -> the BTC rule -> risk -> journal
    risk.py       the stop floor, the volatility size, the all-in cost
    journal.py    one append-only record of every decision and what it cost
    page.py       the one screen, readable in ten seconds
    routes.py     /system, /system/overview, /system/journal, /system/cycle

Nothing here sends an order. Every result carries `execution: analysis_only_no_orders_sent`,
and the real account is not reachable from this package.
"""
from .pipeline import HONEST_LINE, overview, run_cycle, run_system_cycle  # noqa: F401

__all__ = ["overview", "run_cycle", "run_system_cycle", "HONEST_LINE"]
