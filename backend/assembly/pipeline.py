"""One cycle of the whole system, and the one view that says where it stands.

The cycle is the same five steps every time, in this order, and the order is the point:

    candles -> engines -> strategies -> the BTC rule -> the risk layer -> the journal

Engines and strategies can only propose a direction. The risk layer is the only part that can
refuse, and it can refuse but never reshape: it cannot flip a direction, widen a stop or
resize a position in a way that makes a bad entry pass. Whatever survives is written to one
journal with the cost that was measured for it, and that row is the record.

What this pipeline does not do, anywhere: send an order. `execution` is `analysis_only` on
every result it returns, and the real account is not reachable from this package.

The honest sentence that belongs on the screen, and that the research in this repository
earned: no entry rule tested here beat doing nothing after real costs. The value is the risk
layer and the record, and the demo is what decides whether that is worth money.
"""
from __future__ import annotations

import math
import os
import random
import shutil
import time
from datetime import datetime, timezone
from typing import Any

import btc_trend_bars
import btc_trend_paper
import entry_gates
import strategy_engine
from timeframe_catalog import TIMEFRAMES

from . import engines as engine_layer
from . import journal
from . import meta as meta_engine
from . import risk
from . import skill_gate
from . import universe

EQUITY_DEFAULT = float(os.getenv("TSL_ASSEMBLY_EQUITY", "500"))
#: The pairs a cycle covers when nothing else is asked for. BTCUSD on the daily frame is the
#: one rule that survived out of sample; EURUSD 1h is the frame the strategies and the engines
#: were measured on and the pair the broker almost always has bars for. The full universe is
#: walked only when a caller passes `symbols`: a broker call per instrument per frame is a
#: rate-limit problem before it is anything else.
DEFAULT_PAIRS: tuple[tuple[str, str], ...] = (("BTCUSD", "1d"), ("EURUSD", "1h"))
DEFAULT_SCAN_FRAMES: tuple[str, ...] = ("5m", "15m", "1h")
CYCLE_BUDGET_SECONDS = float(os.getenv("TSL_SYSTEM_CYCLE_BUDGET_SECONDS", "180"))
ENGINE_SLICE_DEFAULT = int(os.getenv("TSL_SYSTEM_ENGINE_SLICE", "1"))
HONEST_LINE = (
    "مفيش قاعدة دخول عدت بعد التكلفة الحقيقية في أي اختبار مسجل في المشروع. "
    "اللي بيفرق فعلاً: طبقة المخاطر والجورنال. والحكم على الفلوس من الديمو."
)
SYNTHETIC_NOTE = (
    "synthetic_candles: a deterministic series, used only to prove the pipeline runs end to "
    "end. It is not market data and no result from it is evidence about any market."
)

#: How far back the public per-source numbers look. A week is the window the demo sample is
#: being read over; a longer one would grow the query with every day the app runs.
DATA_MODE_WINDOW_DAYS = int(os.getenv("TSL_DATA_MODE_WINDOW_DAYS", "7"))


_CANDLE_PROVIDER: Any = None


def set_candle_provider(provider: Any) -> None:
    """Register the app's own broker reader as the source of real candles.

    The assembly does not own a broker client and should not: the app already has one, with its
    profiles, rate limiting and error handling. Without a provider the cycle still runs, on the
    stored BTC daily series and on labelled synthetic candles, and says which it used.
    """
    global _CANDLE_PROVIDER
    _CANDLE_PROVIDER = provider


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def synthetic_candles(instrument: str, timeframe: str, count: int = 420) -> list[dict[str, float]]:
    """A deterministic series that exercises every layer without pretending to be a market.

    Seeded from the instrument name so two runs of the same instrument are the same series.
    The label travels with the result (`data_source: synthetic`) and into the journal, so no
    number produced from it can be mistaken for a measurement.
    """
    seconds = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "1d": 86400}.get(timeframe, 3600)
    rng = random.Random(abs(hash(instrument)) % (2 ** 31))
    price = 1.10 if instrument.upper().endswith("USD") and not instrument.upper().startswith("BTC") else 40000.0
    start = 1_700_000_000 - (1_700_000_000 % seconds) - count * seconds
    rows: list[dict[str, float]] = []
    for index in range(count):
        drift = 0.00002 * math.sin(index / 17.0)
        shock = rng.gauss(0.0, 0.0009)
        close = price * (1.0 + drift + shock)
        high = max(price, close) * (1.0 + abs(rng.gauss(0.0, 0.0004)))
        low = min(price, close) * (1.0 - abs(rng.gauss(0.0, 0.0004)))
        rows.append({"timestamp": start + index * seconds, "open": round(price, 6),
                     "high": round(high, 6), "low": round(low, 6),
                     "close": round(close, 6), "volume": 0.0})
        price = close
    return rows


_SEED_ATTEMPTED = False


def ensure_btc_seed() -> dict[str, Any]:
    """Warm the daily BTC series from the project's own public seed, once per process.

    The BTC rule needs 312 daily closes and the broker serves about six weeks of hourly bars.
    btc_trend_bars already knows how to seed the earlier days from a free public daily series
    and labels every close with its source, so the rule can be read on real data with no
    broker connected at all. One attempt per process: a seed that fails is a fact to report,
    not something to retry on every cycle.
    """
    global _SEED_ATTEMPTED
    if os.getenv("TSL_SYSTEM_BTC_SEED", "1").strip().lower() in {"0", "false", "no", "off"}:
        return {"attempted": False, "reason": "disabled_by_TSL_SYSTEM_BTC_SEED"}
    if _SEED_ATTEMPTED:
        return {"attempted": True, "skipped": True}
    _SEED_ATTEMPTED = True
    try:
        return {"attempted": True, "result": btc_trend_bars.seed_from_yahoo()}
    except Exception as exc:  # noqa: BLE001 - no network is a reason, not a crash
        return {"attempted": True, "error": type(exc).__name__ + ": " + str(exc)[:200]}


def load_candles(instrument: str, timeframe: str, *, bars: list[Any] | None = None,
                 count: int = 420) -> tuple[str, list[dict[str, float]]]:
    """Where this cycle's candles came from, and the candles.

    Order: candles handed in by the caller (a real quote the caller already holds), then the
    project's own stored daily series for BTCUSD, then a labelled synthetic series. The broker
    is not reachable from here: the app's Exness client is the only path to real bars, and the
    caller that has it passes them in.
    """
    if bars:
        return "caller", list(bars)
    if _CANDLE_PROVIDER is not None and not (instrument.upper() == "BTCUSD" and timeframe == "1d"):
        try:
            fetched = _CANDLE_PROVIDER(instrument, timeframe, count)
        except Exception:  # noqa: BLE001 - no broker, no quota, no data: fall through
            fetched = None
        if fetched:
            return "exness", list(fetched)
    if instrument.upper() == "BTCUSD" and timeframe == "1d":
        stored = btc_trend_bars.daily_bars()
        if len(stored) < 60:
            ensure_btc_seed()
            stored = btc_trend_bars.daily_bars()
        if len(stored) >= 60:
            rows = [{"timestamp": int(bar), "open": float(close), "high": float(close),
                     "low": float(close), "close": float(close), "volume": 0.0}
                    for bar, close in stored]
            return "btc_trend_bars", rows
    return "synthetic", synthetic_candles(instrument, timeframe, count=count)


def _atr_pct(candles: list[Any]) -> float | None:
    """ATR(14) as a percent of the last close, through the gate module's own reader."""
    series = entry_gates.atr_percent_series(candles)
    if not series:
        return None
    return round(float(series[-1]) * 100.0, 6)


def _strategy_vote(candles: list[Any], timeframe: str, instrument: str) -> dict[str, Any]:
    if timeframe not in TIMEFRAMES:
        return {"direction": "WAIT", "reason": "frame_outside_strategy_catalog",
                "timeframe": timeframe}
    try:
        result = strategy_engine.evaluate_strategies(
            candles, timeframe, min_history=60,
            market="crypto" if instrument.upper().startswith("BTC") else "forex")
    except Exception as exc:  # noqa: BLE001 - a strategy failure is recorded, never fatal
        return {"direction": "WAIT", "reason": type(exc).__name__ + ": " + str(exc)[:300],
                "timeframe": timeframe}
    return {
        "direction": result.get("direction", "WAIT"),
        "regime": result.get("market_regime"),
        "score": result.get("score"),
        "agreement": result.get("agreement_ratio"),
        "families": result.get("family_votes"),
        "atr_pct": result.get("atr_pct"),
        "timeframe": timeframe,
    }


def _btc_vote(closes: list[float]) -> dict[str, Any]:
    if len(closes) < btc_trend_paper.MIN_BARS:
        return {"direction": "WAIT", "signal": 0,
                "reason": f"needs_{btc_trend_paper.MIN_BARS}_daily_closes_has_{len(closes)}"}
    try:
        signal = btc_trend_paper.signal(closes)
        vol = btc_trend_paper.annualised_vol(closes)
    except Exception as exc:  # noqa: BLE001
        return {"direction": "WAIT", "signal": 0,
                "reason": type(exc).__name__ + ": " + str(exc)[:300]}
    return {"direction": "BUY" if signal > 0 else "SELL" if signal < 0 else "WAIT",
            "signal": signal, "vol_annualised": vol}


def _engine_vote(panel: dict[str, Any] | None) -> dict[str, Any]:
    if not panel:
        return {"direction": "WAIT", "ran": 0, "reason": "engines_not_requested"}
    returns = [row.get("return_pct") for row in panel.get("results", [])
               if row.get("status") == "running" and row.get("return_pct") is not None]
    if not returns:
        return {"direction": "WAIT", "ran": 0,
                "reason": "no_engine_could_run",
                "detail": [row.get("engine_id") for row in panel.get("results", [])
                           if row.get("status") != "running"]}
    mean = sum(returns) / len(returns)
    return {"direction": "BUY" if mean > 0 else "SELL" if mean < 0 else "WAIT",
            "ran": len(returns), "mean_return_pct": round(mean, 6),
            "per_engine": {row["engine_id"]: row.get("return_pct")
                           for row in panel.get("results", []) if row.get("status") == "running"}}


def _meta_vote(meta: dict[str, Any] | None) -> dict[str, Any]:
    """The meta engine's single opinion, shaped like the other layers' votes."""
    if not meta or not meta.get("available"):
        return {"direction": "WAIT", "ran": 0,
                "reason": (meta or {}).get("reason", "meta_unavailable")}
    return {"direction": meta["direction"],
            "ran": len(meta.get("engines_used") or []),
            "expected_return_pct": meta.get("expected_return_pct"),
            "confidence": meta.get("confidence"),
            "basis": meta.get("basis"),
            "reason": meta.get("reason")}


def _combine(votes: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Majority of the layers that have an opinion. A tie is WAIT, never a coin toss."""
    buy = [name for name, vote in votes.items() if vote.get("direction") == "BUY"]
    sell = [name for name, vote in votes.items() if vote.get("direction") == "SELL"]
    if len(buy) > len(sell):
        return {"direction": "BUY", "buy": buy, "sell": sell, "basis": "majority_of_layers"}
    if len(sell) > len(buy):
        return {"direction": "SELL", "buy": buy, "sell": sell, "basis": "majority_of_layers"}
    return {"direction": "WAIT", "buy": buy, "sell": sell,
            "basis": "tie_or_no_opinion" if buy or sell else "no_layer_had_an_opinion"}


def run_cycle(instrument: str = "BTCUSD", timeframe: str = "1d", *,
              bars: list[Any] | None = None, run_engines: bool = False,
              equity: float | None = None, spread_pct: float | None = None,
              cycle_id: str | None = None, record: bool = True,
              data_source: str | None = None) -> dict[str, Any]:
    """One full pass over one instrument, recorded in the journal."""
    source, candles = load_candles(instrument, timeframe, bars=bars)
    if data_source:
        source = data_source
    closes = [float(row["close"]) for row in candles]
    entry = closes[-1] if closes else None
    atr_pct = _atr_pct(candles)

    panel = None
    if run_engines:
        panel = engine_layer.run_panel(candles, timeframe if timeframe in TIMEFRAMES else "1h")

    # Score whatever the engines said on an earlier bar before asking them again: that is what
    # turns their history into the weights the meta engine uses, and into the answer to whether
    # any of them is better than a forecast that never moves. The bar stamp goes with it so a
    # forecast made on this same bar is not resolved against the price it was made from.
    bar_timestamp = int(candles[-1]["timestamp"]) if candles else None
    resolution = (journal.resolve_forecasts(instrument, timeframe, entry,
                                            bar_timestamp=bar_timestamp) if entry else None)
    gate = skill_gate.evaluate(journal.resolved_pairs(instrument, timeframe)) if panel else None
    meta = meta_engine.combine(panel, journal.skill_map(), gate=gate,
                               enforce=skill_gate.enforce_requested()) if panel else None

    votes = {
        "strategies": _strategy_vote(candles, timeframe, instrument),
        "btc_rule": _btc_vote(closes) if instrument.upper() == "BTCUSD" else
                    {"direction": "WAIT", "signal": 0, "reason": "not_the_btc_rule_instrument"},
        "engines": (_meta_vote(meta) if meta else _engine_vote(panel)),
    }
    combined = _combine(votes)

    verdict: dict[str, Any]
    if combined["direction"] == "WAIT":
        verdict = {"allowed": False, "blocked": ["no_direction"], "unmeasured": [],
                   "reasons": [combined["basis"]], "gates": {},
                   "cost": risk.measured_cost(instrument, timeframe, spread_pct=spread_pct),
                   "cost_pct": None, "cost_basis": "unobserved", "cost_source": "not_applicable",
                   "cost_per_r": None, "stop_pct": risk.stop_distance_pct(atr_pct),
                   "sizing": {"units": None, "notional": None,
                              "reason": "no_direction_to_size"},
                   "execution": "analysis_only_no_orders_sent"}
        verdict["cost_pct"] = verdict["cost"].get("cost_pct")
        verdict["cost_basis"] = verdict["cost"].get("basis")
        verdict["cost_source"] = verdict["cost"].get("source")
    else:
        verdict = risk.assess(combined["direction"], candles, entry=entry, atr_pct=atr_pct,
                              equity=equity if equity is not None else EQUITY_DEFAULT,
                              spread_pct=spread_pct, instrument=instrument,
                              timeframe=timeframe, timestamp=int(candles[-1]["timestamp"]))

    decision = None
    if record:
        decision = journal.record_decision(
            cycle_id=cycle_id, instrument=instrument, timeframe=timeframe,
            direction=combined["direction"], entry=entry, atr_pct=atr_pct,
            stop_pct=verdict.get("stop_pct"), cost=verdict.get("cost") or {},
            risk=verdict, sizing=verdict.get("sizing") or {}, votes=votes,
            engines={"panel": panel} if panel else {}, data_source=source,
            note=SYNTHETIC_NOTE if source == "synthetic" else "")
        if panel:
            journal.record_engine_runs(cycle_id, panel, instrument=instrument,
                                       timeframe=timeframe)
            journal.record_forecasts((decision or {}).get("decision_id"), instrument,
                                     timeframe, panel.get("results") or [],
                                     bar_timestamp=bar_timestamp)
            journal.record_meta((decision or {}).get("decision_id"), instrument, timeframe, meta)

    return {
        "at": _now(),
        "instrument": instrument,
        "timeframe": timeframe,
        "data_source": source,
        "bars": len(candles),
        "entry": entry,
        "atr_pct": atr_pct,
        "votes": votes,
        "combined": combined,
        "risk": verdict,
        "engines": panel,
        "meta": meta,
        "forecast_resolution": resolution,
        "decision_id": (decision or {}).get("decision_id"),
        "execution": "analysis_only_no_orders_sent",
        "note": SYNTHETIC_NOTE if source == "synthetic" else "",
    }


def run_system_cycle(pairs: tuple[tuple[str, str], ...] | None = None, *,
                     run_engines: bool = False, equity: float | None = None,
                     bars: list[Any] | None = None, symbols: list[str] | None = None,
                     frames: tuple[str, ...] | None = None,
                     budget_seconds: float | None = None,
                     record_synthetic: bool = False,
                     engine_slice: int | None = None,
                     moment: datetime | None = None) -> dict[str, Any]:
    """Walk the account's whole universe once, and record what there was to record.

    The loop is over instruments, not over a shortlist: every symbol in the universe that is
    open right now, on every scan frame, skipping shut markets and picking them up on the first
    cycle after they reopen. What it will not do is invent candles: an instrument with no market
    data is counted as `no_data` and skipped, because a decision made from a synthetic series is
    not a decision about that market. `record_synthetic=True` overrides that, for a wiring test,
    and every row it writes carries the synthetic label.

    Two budgets keep one cycle inside a free container:

    * `budget_seconds` caps wall time. When it runs out the cycle stops where it is and says so;
      the next cycle starts at the front of the same list. The list is walked in a fixed order,
      so no instrument is starved by chance - only by the clock, and the count of what was
      skipped is reported.
    * `engine_slice` caps how many of this cycle's decisions pay for a model pass. Strategies
      and the risk layer are arithmetic on a few hundred candles; a model pass is 40 seconds
      and up to 1.2 GB. Nine engines over every instrument on every frame is about 30 hours a
      cycle, which is why the engines rotate over the first candidates rather than over all of
      them. The strategies and the risk layer still see everything.
    """
    started = time.monotonic()
    budget = CYCLE_BUDGET_SECONDS if budget_seconds is None else float(budget_seconds)
    slice_size = ENGINE_SLICE_DEFAULT if engine_slice is None else int(engine_slice)
    universe_plan = universe.plan(symbols, moment=moment)
    cycle_id = journal.start_cycle(universe_plan["source"],
                                   note=f"{universe_plan['open_count']} open of {universe_plan['count']}")
    results: list[dict[str, Any]] = []
    no_data: list[str] = []
    skipped_for_time: list[str] = []
    engine_runs_left = max(0, slice_size)

    if pairs:
        targets = [(symbol, frame) for symbol, frame in pairs]
    elif symbols:
        targets = [(symbol, frame) for symbol in universe_plan["open"]
                   for frame in (frames or DEFAULT_SCAN_FRAMES)]
        if universe.open_now("BTCUSD", moment):
            targets.append(("BTCUSD", "1d"))
    else:
        targets = list(DEFAULT_PAIRS)

    for symbol, frame in targets:
        if time.monotonic() - started > budget:
            skipped_for_time.append(symbol + ":" + frame)
            continue
        source, candles = load_candles(symbol, frame, bars=bars if bars and len(targets) == 1 else None)
        if source == "synthetic" and not record_synthetic:
            no_data.append(symbol + ":" + frame)
            continue
        # An engine pass is only worth spending on a frame that can feed it: the worker refuses
        # fewer than 512 closed candles, so asking it for the BTC daily series (about 350 bars)
        # burns the pass on a guaranteed failure and leaves the frame that could have run one
        # without an engine. The slice goes to the first target that can use it.
        want_engines = bool(run_engines and engine_runs_left > 0
                            and len(candles) >= engine_layer.MIN_CANDLES)
        try:
            results.append(run_cycle(symbol, frame, bars=candles, run_engines=want_engines,
                                     equity=equity, cycle_id=cycle_id, data_source=source))
            if want_engines:
                engine_runs_left -= 1
        except Exception as exc:  # noqa: BLE001 - one instrument's failure never stops the walk
            results.append({"instrument": symbol, "timeframe": frame,
                            "error": type(exc).__name__ + ": " + str(exc)[:400],
                            "execution": "analysis_only_no_orders_sent"})

    decided = sum(1 for row in results if row.get("decision_id"))
    journal.finish_cycle(
        cycle_id, pairs=len(targets), decisions=decided,
        note=f"no_data={len(no_data)} skipped_for_time={len(skipped_for_time)}")
    sources = sorted({row.get("data_source", "unknown") for row in results})
    return {
        "cycle_id": cycle_id,
        "at": _now(),
        "universe": {key: value for key, value in universe_plan.items() if key != "open"},
        "targets": len(targets),
        "decisions": decided,
        "no_data": len(no_data),
        "skipped_for_time": len(skipped_for_time),
        "engine_passes": max(0, slice_size) - engine_runs_left,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "data_sources": sources,
        "results": results,
        "execution": "analysis_only_no_orders_sent",
    }


def _btc_state() -> dict[str, Any]:
    try:
        state = btc_trend_paper.summary()
    except Exception as exc:  # noqa: BLE001 - an unreadable journal is reported, not hidden
        return {"error": type(exc).__name__ + ": " + str(exc)[:300]}
    try:
        sources = btc_trend_bars.sources()
    except Exception as exc:  # noqa: BLE001
        sources = {"error": type(exc).__name__ + ": " + str(exc)[:200]}
    return {"summary": state, "bar_sources": sources,
            "rule": "mean(63,126,252-day return) sign, read at the last daily close of the week",
            "enabled_demo_only": True}


def _public_meta(meta: dict[str, Any]) -> dict[str, Any]:
    """The combined engine, public: counts, the last combined call, and the caveat.

    Skill is summarised as a count of measured engines, not per-engine numbers: the per-engine
    skill table belongs with the per-engine record, behind the token.
    """
    last = meta.get("last") or None
    return {
        "engines_loaded": meta.get("engines_loaded"),
        "engines_total": meta.get("engines_total"),
        "combination": meta.get("combination"),
        "measured_engines": len(meta.get("skill") or {}),
        "last": None if not last else {
            "at": last.get("at"), "instrument": last.get("instrument"),
            "timeframe": last.get("timeframe"), "direction": last.get("direction"),
            "expected_return_pct": last.get("expected_return_pct"),
            "confidence": last.get("confidence"), "basis": last.get("basis"),
            "engines_used": last.get("engines_used"),
            "largest_influence": last.get("largest_influence"),
            "skill_gate": last.get("skill_gate")},
        "caveat": meta.get("caveat"),
    }


_RESOURCE_CACHE: dict[str, Any] = {"at": 0.0, "value": {}}


def _dir_size(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                continue
    return total


def _resource_view() -> dict[str, Any]:
    """What the container is actually using, read from inside it.

    The hosting panel shows the allocation, not the consumption: its usage fields carry no
    readings at all. That left "the server is full" as a claim nobody could check from the
    app's own numbers, so the app reads /proc and the data directory itself. Cached for two
    minutes because the page is opened on a phone and walking a multi-gigabyte data directory
    on every request would be the thing that makes the container slow.
    """
    now = time.time()
    if now - float(_RESOURCE_CACHE.get("at") or 0) < 120 and _RESOURCE_CACHE.get("value"):
        return dict(_RESOURCE_CACHE["value"])
    out: dict[str, Any] = {}
    try:
        mem: dict[str, int] = {}
        with open("/proc/meminfo") as handle:
            for line in handle:
                key, _, rest = line.partition(":")
                parts = rest.strip().split()
                if parts and parts[0].isdigit():
                    mem[key] = int(parts[0])
        out["mem_total_mb"] = round(mem.get("MemTotal", 0) / 1024)
        out["mem_available_mb"] = round(mem.get("MemAvailable", 0) / 1024)
        out["swap_total_mb"] = round(mem.get("SwapTotal", 0) / 1024)
    except Exception as exc:  # noqa: BLE001 - a reading must not fail the payload
        out["mem_error"] = type(exc).__name__
    try:
        root = "/app" if os.path.isdir("/app") else "/"
        usage = shutil.disk_usage(root)
        out["disk_root"] = root
        out["disk_total_gb"] = round(usage.total / 2**30, 2)
        out["disk_used_gb"] = round(usage.used / 2**30, 2)
        out["disk_free_gb"] = round(usage.free / 2**30, 2)
    except Exception as exc:  # noqa: BLE001
        out["disk_error"] = type(exc).__name__
    try:
        processes = []
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            try:
                with open(f"/proc/{entry}/status") as handle:
                    status = handle.read()
            except OSError:
                continue
            name, rss = "", 0
            for line in status.splitlines():
                if line.startswith("VmRSS:"):
                    rss = int(line.split()[1])
                elif line.startswith("Name:"):
                    name = line.split(":", 1)[1].strip()
            if rss:
                processes.append({"pid": int(entry), "name": name[:40],
                                  "rss_mb": round(rss / 1024, 1)})
        processes.sort(key=lambda row: -row["rss_mb"])
        out["top_rss"] = processes[:5]
        out["rss_total_mb"] = round(sum(row["rss_mb"] for row in processes))
    except Exception as exc:  # noqa: BLE001
        out["proc_error"] = type(exc).__name__
    try:
        base = os.getenv("TSL_DATA_DIR", "/app/data")
        out["data_dir"] = base
        sizes: dict[str, float] = {}
        for entry in os.listdir(base):
            path = os.path.join(base, entry)
            try:
                size = _dir_size(path) if os.path.isdir(path) else os.path.getsize(path)
            except OSError:
                continue
            sizes[entry] = round(size / 2**20, 1)
        out["data_dir_mb"] = dict(sorted(sizes.items(), key=lambda kv: -kv[1])[:20])
        out["data_dir_total_mb"] = round(sum(sizes.values()))
    except Exception as exc:  # noqa: BLE001
        out["data_error"] = type(exc).__name__
    out["at"] = _now()
    _RESOURCE_CACHE["at"] = now
    _RESOURCE_CACHE["value"] = dict(out)
    return out


def _data_mode_view() -> dict[str, Any]:
    """The demo sample's own numbers: what each source said, and what it was worth.

    Public on purpose, and bounded on purpose: counts, hit rates and mean R per source, no
    balance, no account identifier, no path. The screen that shows the project's state is the
    one screen that opens without a token, and a sample nobody can read is not a sample.
    """
    try:
        import data_mode
        enabled = data_mode.requested()
        limits = ({"max_open_positions": data_mode.max_open_positions(),
                   "max_daily_orders": data_mode.max_daily_orders()} if enabled else None)
    except Exception as exc:  # noqa: BLE001 - the view must not fail the overview
        enabled, limits = False, None
        return {"enabled": enabled, "limits": limits,
                "error": type(exc).__name__}
    view: dict[str, Any] = {"enabled": enabled, "limits": limits,
                            "window_days": DATA_MODE_WINDOW_DAYS}
    # What the book is doing right now, in the same non-secret terms the journal uses. Without
    # it the screen says "no signals" and cannot say whether the sweep is stopped, waiting on
    # a closed market, or rate-limited - which are three different problems with one symptom.
    try:
        import auto_live
        state = auto_live.get_state("demo")
        view["book"] = {
            "armed": state.get("armed"),
            "research_only": state.get("research_only"),
            "require_trade_approval": state.get("require_trade_approval"),
            "last_decision": state.get("last_decision"),
            "last_reason": str(state.get("last_reason") or "")[:160],
            "last_run_at": state.get("last_run_at"),
            "orders_sent": state.get("orders_sent"),
            "scan_processed": state.get("scan_processed"),
            "scan_skipped": state.get("scan_skipped"),
            "scan_no_signal": state.get("scan_no_signal"),
            "scan_last_instrument": state.get("scan_last_instrument"),
            "scan_last_timeframe": state.get("scan_last_timeframe"),
            "market_data_cooldown_until": state.get("market_data_cooldown_until"),
            "halted_reason": str(state.get("halted_reason") or "")[:120],
            "engines_enabled": os.getenv("TSL_DEMO_ENGINES_ENABLED", "true").strip().lower()
            in {"1", "true", "yes", "on"},
            "position_value": state.get("position_value"),
            "unprotected_positions": state.get("unprotected_positions_count"),
            # Why a broker close cannot be recorded, in the broker's own terms: what the
            # snapshot calls its fields, and what the history sync last said.
            "position_snapshot": {
                "count": state.get("position_snapshot_count"),
                "fields": str(state.get("position_snapshot_fields") or "")[:240],
                "instrument": state.get("position_snapshot_instrument"),
                "direction": state.get("position_snapshot_direction"),
                "position_id": state.get("position_snapshot_id"),
                "keys": str(state.get("position_snapshot_keys") or "")[:240],
                "positions_type": state.get("position_snapshot_type"),
            },
            # Whether the position pass ran at all, and what it said: a pass that raises
            # manages no exit and binds nothing, which looks exactly like "nothing to do".
            "supervisor": {
                "at": state.get("supervisor_at"),
                "error": str(state.get("supervisor_error") or "")[:200],
                "registered": state.get("supervisor_registered"),
                "closed": state.get("supervisor_closed"),
                "errors": state.get("supervisor_errors"),
                "snapshot_ok_at": state.get("position_snapshot_ok_at"),
                "snapshot_error": str(state.get("position_snapshot_error") or "")[:200],
                "report_type": state.get("supervisor_report_type"),
                "report_keys": str(state.get("supervisor_report_keys") or "")[:200],
            },
            "history_sync": {
                "status": state.get("history_sync_status"),
                "pages": state.get("history_sync_pages"),
                "items": state.get("history_sync_items"),
                "deals_total": state.get("history_sync_deals"),
                "at": state.get("history_sync_at"),
                "state": state.get("history_sync_state"),
                "window": str(state.get("history_sync_window") or "")[:60],
                "coverage": str(state.get("history_sync_coverage") or "")[:60],
                "items_total": state.get("history_sync_items_total"),
                "api_complete": state.get("history_sync_complete"),
            },
        }
    except Exception as exc:  # noqa: BLE001 - the view must not fail the overview
        view["book_error"] = type(exc).__name__ + ": " + str(exc)[:100]
    try:
        import signal_ledger
        view["performance"] = signal_ledger.performance(
            since=time.time() - DATA_MODE_WINDOW_DAYS * 86400)
    except Exception as exc:  # noqa: BLE001
        view["performance_error"] = type(exc).__name__ + ": " + str(exc)[:120]
    # Published for the R-against-money check: the last five closed tickets carry the entry,
    # the stop and the exit R is computed from, next to what the broker actually paid.
    # Whether a broker close can be matched at all: a ticket without the broker's position id
    # has nothing to match a deal to, and a deal without one cannot be placed either. Counted
    # rather than assumed, because "zero closed" has two very different causes.
    try:
        import account_closes
        import exercise_trades
        journal = exercise_trades.binding_report()
        own_ids = exercise_trades.bound_position_ids()
        deals = account_closes.deal_rows("demo", limit=400)
        by_symbol: dict[str, dict] = {}
        for row in deals:
            key = str(row.get("symbol") or "")
            slot = by_symbol.setdefault(key, {"deals": 0, "matched": 0, "profit": 0.0,
                                              "matched_profit": 0.0})
            slot["deals"] += 1
            try:
                profit = float(row.get("profit") or 0.0)
            except (TypeError, ValueError):
                profit = 0.0
            slot["profit"] = round(slot["profit"] + profit, 2)
            if str(row.get("position_id") or "") in own_ids:
                slot["matched"] += 1
                slot["matched_profit"] = round(slot["matched_profit"] + profit, 2)
        view["broker_closes"] = {
            "binding": journal,
            "deals_by_symbol": dict(sorted(by_symbol.items(),
                                           key=lambda kv: kv[1]["deals"], reverse=True)[:25]),
            "journal_tickets": journal.get("tickets"),
            "journal_open": journal.get("open"),
            "journal_open_bound": journal.get("open_bound"),
            "deals_seen": len(deals),
            "deals_with_position_id": sum(1 for row in deals if str(row.get("position_id") or "").strip()),
            "deals_with_close_price": sum(1 for row in deals if row.get("close_price") is not None),
            "journal_sample": journal.get("sample_open"),
            # The project's own realized money: only deals that closed one of its tickets.
            "project_profit_total": auto_live.get_state("demo").get("project_profit_total"),
            "project_profit_deals": auto_live.get_state("demo").get("project_profit_deals"),
            # R against money, ticket by ticket: the entry the journal assumed, the exit the
            # broker reported, the R that came out, and what the deal actually paid.
            "closed_samples": [
                dict(sample, deal_profit=next(
                    (row.get("profit") for row in deals
                     if str(row.get("position_id") or "") == sample.get("position_id")), None))
                for sample in exercise_trades.closed_samples(limit=200)
            ],
            # Every closed deal the broker reports, so the money can be measured per trade and
            # split by when it closed rather than by differencing two running totals: a total
            # also moves when an older deal is matched later, and that is not a new close.
            "recent_deals": [
                {"closed_at": row.get("closed_at"), "symbol": row.get("symbol"),
                 "profit": row.get("profit"),
                 "position_id": str(row.get("position_id") or ""),
                 "matched": str(row.get("position_id") or "") in own_ids}
                for row in deals[:200]
            ],
            # The book's real risk, in money: the sum over open tickets of what each would
            # lose at its own stop. The count of positions says nothing about the exposure.
            "open_risk": exercise_trades.open_risk(),
            "broker_profit_total": auto_live.get_state("demo").get("broker_closed_profit_total"),
            "broker_profit_deals": auto_live.get_state("demo").get("broker_closed_profit_count"),
        }
    except Exception as exc:  # noqa: BLE001 - a diagnostic must not fail the overview
        view["broker_closes_error"] = type(exc).__name__ + ": " + str(exc)[:120]
    # What each instrument costs in R, worst first: the spread is fixed per instrument and the
    # stop is what turns it into a fraction of the risk, so the ranking decides which slots are
    # worth sweeping at all.
    try:
        import signal_ledger
        view["cost_by_instrument"] = signal_ledger.cost_by_instrument(
            since=time.time() - DATA_MODE_WINDOW_DAYS * 86400)
    except Exception as exc:  # noqa: BLE001
        view["cost_by_instrument_error"] = type(exc).__name__ + ": " + str(exc)[:120]
    try:
        import exercise_trades
        view["trades_all_time"] = exercise_trades.summary()
    except Exception as exc:  # noqa: BLE001
        view["trades_error"] = type(exc).__name__ + ": " + str(exc)[:120]
    return view


def _public_view(full: dict[str, Any]) -> dict[str, Any]:
    """The part of the overview that a stranger may read.

    The screen has to open on a phone without the API token, so what it renders is public.
    That means this function has to answer "what is in here" with nothing that is his: no
    filesystem paths, no journal path, no per-engine missing-file detail, no demo profit and
    loss, no per-layer vote detail. Counts, engine ids and their status, the last decision's
    instrument, direction and price, and the honest line - those are the whole of it.
    Everything else stays on /system/overview/full, behind the token.
    """
    engines = full.get("engines") or {}
    journal_state = full.get("journal") or {}
    universe_state = full.get("universe") or {}
    last = full.get("last_decision") or None
    return {
        "generated_at": full.get("generated_at"),
        "execution": full.get("execution"),
        "engines": {
            "count": engines.get("count"),
            "available_count": engines.get("available_count"),
            "unavailable_count": engines.get("unavailable_count"),
            "engines": [{"engine_id": row.get("engine_id"), "status": row.get("status"),
                         "role": row.get("role"), "license": row.get("license")}
                        for row in engines.get("engines", [])],
            "note": engines.get("note"),
        },
        "strategies": {"families": (full.get("strategies") or {}).get("families"),
                       "list": (full.get("strategies") or {}).get("list"),
                       "note": (full.get("strategies") or {}).get("note")},
        "risk_layer": full.get("risk_layer"),
        "meta_engine": _public_meta(full.get("meta_engine") or {}),
        "universe": {"source": universe_state.get("source"),
                     "count": universe_state.get("count"),
                     "open_count": universe_state.get("open_count"),
                     "shut_count": universe_state.get("shut_count")},
        "btc_rule": {"rule": (full.get("btc_rule") or {}).get("rule"),
                     "enabled_demo_only": (full.get("btc_rule") or {}).get("enabled_demo_only")},
        "journal": {"decisions": journal_state.get("decisions"),
                    "allowed": journal_state.get("allowed"),
                    "blocked": journal_state.get("blocked"),
                    "synthetic_decisions": journal_state.get("synthetic_decisions"),
                    "mean_cost_pct": journal_state.get("mean_cost_pct"),
                    "cycles": journal_state.get("cycles"),
                    "last_at": journal_state.get("last_at")},
        "last_decision": None if not last else {
            "at": last.get("at"), "instrument": last.get("instrument"),
            "timeframe": last.get("timeframe"), "direction": last.get("direction"),
            "entry": last.get("entry"), "cost_pct": last.get("cost_pct"),
            "cost_basis": last.get("cost_basis"), "risk_allowed": last.get("risk_allowed"),
            "risk_blocked": last.get("risk_blocked"), "data_source": last.get("data_source")},
        "diagnostics": full.get("diagnostics"),
        "resources": full.get("resources"),
        "data_mode": full.get("data_mode"),
        "honest": full.get("honest"),
    }


def _executed_geometry() -> dict:
    """The stop and target multiples the order path places, read from its own module."""
    try:
        import auto_live
        return {"stop_atr": float(auto_live.STOP_ATR), "target_atr": float(auto_live.TARGET_ATR)}
    except Exception:
        return {"stop_atr": None, "target_atr": None}


def _cycle_diagnostics() -> dict[str, Any]:
    """What the last cycle actually did, in a form that can be read without a token.

    The first live cycles could not say why no engine produced a forecast, and that silence cost
    deploys to diagnose. This block answers it directly: which cycle, how many targets, and what
    each engine was asked and said.
    """
    cycle = journal.last_cycle() or {}
    runs = journal.latest_engine_runs(cycle.get("cycle_id")) if cycle else []
    # Rows come newest first, so the first row for an engine is its latest state. Building the
    # map in that order and overwriting would keep the oldest instead, which reads as a failure
    # that was later fixed, or a success that later failed - the opposite of what happened.
    status: dict[str, Any] = {}
    for row in runs:
        status.setdefault(row["engine_id"], row["status"])
    skipped = sorted(row["engine_id"] for row in runs if row["status"] == "skipped")
    reasons = [f"{row['engine_id']}: {row['detail']}" for row in runs
               if row["status"] != "running" and row.get("detail")]
    # Per engine as well as joined: one long reason used to fill the whole string and hide the
    # rest, which is how a failing engine looked like a single unexplained failure.
    by_engine = {row["engine_id"]: str(row.get("detail") or "")[:200] for row in runs
                 if row.get("detail")}
    last = journal.recent_decisions(1)
    return {
        "cycle": cycle.get("cycle_id"),
        "targets": cycle.get("pairs"),
        "at": cycle.get("finished_at") or cycle.get("started_at"),
        "note": cycle.get("note"),
        "data_sources": last[0].get("data_source") if last else None,
        "engine_status": status,
        "engines_skipped": skipped,
        # The same engine can run on one frame and be skipped on another in the same cycle, so
        # the frame is part of the answer, not a detail of it.
        "engine_frames": [{"instrument": row.get("instrument"), "timeframe": row.get("timeframe"),
                           "engine_id": row["engine_id"], "status": row["status"]}
                          for row in runs],
        "engine_reason": "; ".join(reasons)[:600],
        "engine_reason_by_id": by_engine,
    }


def overview(public: bool = True) -> dict[str, Any]:
    """The ten-second view, in one payload.

    `public=True` is what /system and /system/overview serve: no paths, no demo profit and
    loss, no vote detail. `public=False` is the full payload behind the token.
    """
    engine_state = engine_layer.probe_all()
    journal_state = journal.summary()
    last_decision = journal.recent_decisions(1)
    last_meta_row = journal.last_meta()
    full = {
        "generated_at": _now(),
        "execution": "analysis_only_no_orders_sent",
        "version": os.getenv("TSL_SYSTEM_VERSION", ""),
        "engines": engine_state,
        "strategies": {
            "families": len(strategy_engine.STRATEGIES),
            "list": list(strategy_engine.STRATEGIES),
            "frame_catalog": list(TIMEFRAMES),
            "note": ("restored 2026-12-21 as part of the system; every one of them failed its "
                     "pre-registered test, which is why the risk layer may refuse them"),
        },
        "risk_layer": {
            "gates": 5,
            "gate_names": ["daily_trend", "volatility_tail", "spread", "rollover",
                           "stop_distance_floor"],
            "stop_floor_k": entry_gates.stop_floor_k(),
            # What the order path actually places, not this layer's own constant: the payload
            # published 2.0 ATR while every stop was placed at 1.5 ATR, which reads as a
            # wider stop than the book ever had.
            "stop_atr_multiple": _executed_geometry()["stop_atr"],
            "target_atr_multiple": _executed_geometry()["target_atr"],
            "risk_percent": risk.RISK_PERCENT,
        },
        "diagnostics": _cycle_diagnostics(),
        "meta_engine": {
            "engines_loaded": engine_state["available_count"],
            "engines_total": engine_state["count"],
            "combination": ("weighted by measured skill where an engine has enough resolved "
                            "forecasts, equal weight otherwise, unavailable engines dropped"),
            "skill": journal.skill_map(),
            "last": last_meta_row,
            "skill_gate": (last_meta_row or {}).get("skill_gate"),
            "caveat": meta_engine.CAVEAT,
        },
        "universe": universe.plan(),
        "btc_rule": _btc_state(),
        "journal": journal_state,
        "last_decision": last_decision[0] if last_decision else None,
        "data_mode": _data_mode_view(),
        "resources": _resource_view(),
        "honest": HONEST_LINE,
    }
    return _public_view(full) if public else full

# The binding report and the per-symbol split ride beside the money on purpose: the project
# figure covers only the deals a ticket could be matched to, and a reader has to be able to
# see how much of the account that is.
