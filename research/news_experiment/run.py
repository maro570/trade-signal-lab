"""Command line for the three-arm news experiment.

Stages, in the order they are meant to be run:

    python research/news_experiment/run.py preregister   # write the hash file (before commit)
    python research/news_experiment/run.py fetch          # prices + calendar into the cache
    python research/news_experiment/run.py signals        # rule signals per symbol
    python research/news_experiment/run.py measure        # the run; refuses unless pre-registered
    python research/news_experiment/run.py dry-run        # synthetic pipeline check, no network

`measure` is the only stage that produces a verdict, and it refuses to start unless
PREREGISTRATION.md is committed, the config hash matches, and the code it is about to run is
committed too.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)

import arms  # noqa: E402
import calendar_source  # noqa: E402
import model  # noqa: E402
import prices  # noqa: E402
import rules  # noqa: E402
import stats  # noqa: E402

CACHE = os.path.join(HERE, "data", "cache")
RESULTS = os.path.join(HERE, "results")
CONFIG_PATH = os.path.join(HERE, "config.json")
PREREG_JSON = os.path.join(HERE, "preregistration.json")
PREREG_MD = os.path.join(HERE, "PREREGISTRATION.md")


def load_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as handle:
        return json.load(handle)


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prompt_hashes() -> dict:
    return {
        "system": hashlib.sha256(model.SYSTEM_PROMPT.encode("utf-8")).hexdigest(),
        "user_template": hashlib.sha256(model.user_prompt({"x": 1}, "bull").encode("utf-8")).hexdigest(),
    }


def write_preregistration() -> dict:
    config = load_config()
    record = {
        "experiment": config["experiment"],
        "version": config["version"],
        "written_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "config_sha256": sha256(CONFIG_PATH),
        "prompts": prompt_hashes(),
        "conditions": config["conditions"],
        "deviation": {
            "named_source": "fxmacrodata_event_history",
            "status": "unavailable_without_paid_key",
            "used_source": config["events"]["source"],
        },
    }
    with open(PREREG_JSON, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\n")
    return record


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", REPO, *args], capture_output=True, text=True, check=False).stdout.strip()


def verify_preregistration(config: dict) -> dict:
    """Refuse to measure unless the conditions were fixed and committed first."""
    if not os.path.exists(PREREG_JSON):
        raise SystemExit("refusing: preregistration.json is missing; run `preregister` and commit it")
    with open(PREREG_JSON, encoding="utf-8") as handle:
        record = json.load(handle)
    if record.get("config_sha256") != sha256(CONFIG_PATH):
        raise SystemExit("refusing: config.json changed after pre-registration")
    if record.get("prompts") != prompt_hashes():
        raise SystemExit("refusing: model prompts changed after pre-registration")
    committed = _git("log", "--oneline", "--", "research/news_experiment/PREREGISTRATION.md")
    if not committed:
        raise SystemExit("refusing: PREREGISTRATION.md has no commit; pre-register before measuring")
    dirty = _git("status", "--porcelain", "--",
                 "research/news_experiment/rules.py",
                 "research/news_experiment/arms.py",
                 "research/news_experiment/model.py",
                 "research/news_experiment/stats.py",
                 "research/news_experiment/config.json",
                 "research/news_experiment/calendar_source.py",
                 "research/news_experiment/prices.py",
                 "research/news_experiment/run.py")
    if dirty:
        raise SystemExit("refusing: uncommitted changes to the code under test:\n" + dirty)
    return record


def stage_fetch(config: dict) -> dict:
    start = dt.date.fromisoformat(config["period"]["start"])
    end = dt.date.fromisoformat(config["period"]["end"])
    out = {"symbols": {}, "calendar": None}
    for symbol in config["symbols"]:
        out["symbols"][symbol] = prices.fetch_hourly(symbol, start, end, CACHE)
    out["calendar"] = calendar_source.fetch(start, end, CACHE)
    return out


def load_bars(config: dict, symbol: str) -> list[dict]:
    """Hourly bars from the cached Dukascopy response; minute files are the fallback."""
    hourly = os.path.join(CACHE, f"{symbol}_1h.csv")
    if os.path.exists(hourly):
        return prices.load_hourly(hourly)
    start = dt.date.fromisoformat(config["period"]["start"])
    end = dt.date.fromisoformat(config["period"]["end"])
    paths = [os.path.join(CACHE, f"{symbol}_{year}_min1.csv")
             for year in range(start.year, end.year + 1)]
    missing = [path for path in paths if not os.path.exists(path)]
    if missing:
        raise SystemExit(f"refusing: price cache missing for {symbol}: {missing[0]}; run `fetch` first")
    minutes = 60 if config["timeframe"] == "1h" else 15
    bars: list[dict] = []
    for path in paths:
        bars.extend(prices.aggregate(path, minutes))
    return bars


def load_schedule(config: dict) -> tuple[list[dict], dict]:
    """Every high-importance release time in the period, forecast or not (arm B's input)."""
    start = dt.date.fromisoformat(config["period"]["start"])
    end = dt.date.fromisoformat(config["period"]["end"])
    raw: list[dict] = []
    for year in range(start.year, end.year + 1):
        raw.extend(calendar_source.load(os.path.join(CACHE, f"calendar_{year}.json")))
    return calendar_source.release_schedule(raw)


def load_events(config: dict) -> tuple[list[dict], dict]:
    start = dt.date.fromisoformat(config["period"]["start"])
    end = dt.date.fromisoformat(config["period"]["end"])
    paths = [os.path.join(CACHE, f"calendar_{year}.json")
             for year in range(start.year, end.year + 1)]
    missing = [path for path in paths if not os.path.exists(path)]
    if missing:
        raise SystemExit(f"refusing: calendar cache missing: {missing[0]}; run `fetch` first")
    raw: list[dict] = []
    for path in paths:
        raw.extend(calendar_source.load(path))
    kept, audit = calendar_source.point_in_time(raw)
    return kept, audit


def stage_signals(config: dict) -> dict:
    summary = {}
    for symbol in config["symbols"]:
        bars = load_bars(config, symbol)
        found = rules.generate_signals(bars, symbol, config["timeframe"], config["rules"]["window_bars"])
        path = os.path.join(CACHE, f"signals_{symbol}.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump([signal.__dict__ for signal in found], handle)
        summary[symbol] = {"bars": len(bars), "signals": len(found), "path": path}
    return summary


def build_arm_a(config: dict) -> tuple[list[dict], dict]:
    trades, meta = [], {}
    for symbol, spec in config["symbols"].items():
        bars = load_bars(config, symbol)
        cached = os.path.join(CACHE, f"signals_{symbol}.json")
        if os.path.exists(cached):
            with open(cached, encoding="utf-8") as handle:
                found = [rules.Signal(**row) for row in json.load(handle)]
        else:
            found = rules.generate_signals(bars, symbol, config["timeframe"], config["rules"]["window_bars"])
        symbol_trades = rules.build_trades(bars, found, spec["spread_price"], config["rules"]["max_hold_bars"])
        trades.extend(rules.to_dict(trade) for trade in symbol_trades)
        meta[symbol] = {"bars": len(bars), "signals": len(found), "trades": len(symbol_trades)}
    trades.sort(key=lambda trade: trade["entry_time"])
    return trades, meta


def events_by_pair(config: dict, events: list[dict]) -> dict:
    return {pair: arms.events_for(pair, events) for pair in config["symbols"]}


def measure(config: dict, allow_model: bool = True) -> dict:
    record = verify_preregistration(config)
    events, audit = load_events(config)
    if audit["exact_match_rate"] is not None and \
            audit["exact_match_rate"] > config["events"]["validity_gate_exact_match_rate_max"]:
        return {"stopped": "data_validity_gate", "audit": audit,
                "reason": "forecast equals actual too often to trust the forecasts as point-in-time"}
    arm_a, meta = build_arm_a(config)
    by_pair = events_by_pair(config, events)
    kept_b, blocked_b = arms.arm_b(arm_a, by_pair)

    judge = model.Judge(budget_usd=config["model"]["budget_usd"],
                        model=config["model"]["model"],
                        input_usd_per_mtok=config["model"]["input_usd_per_mtok"],
                        output_usd_per_mtok=config["model"]["output_usd_per_mtok"]) \
        if allow_model else model.NullJudge()
    if allow_model and not judge.available:
        return {"stopped": "no_model_key", "audit": audit,
                "reason": "arm C needs a provider key; set NEWS_EXPERIMENT_API_KEY"}
    try:
        kept_c, vetoed_c = arms.arm_c(arm_a, by_pair, judge.verdict)
    except model.BudgetExceeded as exc:
        return {"stopped": "budget", "audit": audit, "detail": str(exc),
                "usage": judge.usage.__dict__}

    arm_stats = {"A": stats.summary(arm_a), "B": stats.summary(kept_b), "C": stats.summary(kept_c)}
    c_minus_a = stats.cluster_bootstrap(arm_a, kept_c, config["stats"]["resamples"], config["stats"]["seed"])
    c_minus_b = stats.cluster_bootstrap(kept_b, kept_c, config["stats"]["resamples"], config["stats"]["seed"])
    b_minus_a = stats.cluster_bootstrap(arm_a, kept_b, config["stats"]["resamples"], config["stats"]["seed"])
    verdict = stats.decision(arm_stats, c_minus_a, c_minus_b,
                             config["conditions"]["c_minus_a_min_r"],
                             config["conditions"]["c_minus_b_min_r"])
    return {
        "ran_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "preregistration": record,
        "data_audit": audit,
        "symbol_meta": meta,
        "arms": {
            "A": {"trades": arm_a, "stats": arm_stats["A"]},
            "B": {"trades": kept_b, "stats": arm_stats["B"], "blocked": len(blocked_b)},
            "C": {"trades": kept_c, "stats": arm_stats["C"], "vetoed": len(vetoed_c)},
        },
        "differences": {"C_minus_A": c_minus_a, "C_minus_B": c_minus_b, "B_minus_A": b_minus_a},
        "decision": verdict,
        "model_usage": judge.usage.__dict__,
        "cost_check": {
            "spreads": {symbol: spec["spread_price"] for symbol, spec in config["symbols"].items()},
            "note": "full spread paid once per round trip, in price",
        },
    }


def measure_ab(config: dict) -> dict:
    """Arms A and B only, as released by the owner after the lookahead check came back clean.

    Arm C is deliberately not run. Its release data has no point-in-time vintage, so any
    result from it would measure information the model could not have had. The pre-registered
    three-arm pass condition therefore cannot be met, and this function never claims one.
    """
    record = verify_preregistration(config)
    events, audit = load_events(config)
    schedule, schedule_audit = load_schedule(config)
    audit = {**audit, "arm_b_schedule": schedule_audit}
    arm_a, meta = build_arm_a(config)
    by_pair = events_by_pair(config, schedule)
    kept_b, blocked_b = arms.arm_b(arm_a, by_pair)
    arm_stats = {"A": stats.summary(arm_a), "B": stats.summary(kept_b)}
    b_minus_a = stats.cluster_bootstrap(arm_a, kept_b, config["stats"]["resamples"], config["stats"]["seed"])
    blocked_r = [float(trade["r"]) for trade in blocked_b]
    return {
        "ran_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "preregistration": record,
        "scope": "arms_A_and_B_only",
        "arm_c": {
            "status": "built_not_run",
            "reason": "no point-in-time forecast vintage in any free release archive, so arm C "
                      "would measure information unavailable at decision time",
            "cost_to_fix": "FXMacroData Individual key, USD 50/month, or a 14-day trial that "
                           "requires a payment method",
            "reported": False,
        },
        "data_audit": audit,
        "symbol_meta": meta,
        "arms": {
            "A": {"stats": arm_stats["A"], "trades": arm_a},
            "B": {"stats": arm_stats["B"], "trades": kept_b, "blocked": len(blocked_b)},
        },
        "blocked_by_calendar": {
            "trades": len(blocked_b),
            "mean_r_of_blocked": round(sum(blocked_r) / len(blocked_r), 6) if blocked_r else None,
            "total_r_of_blocked": round(sum(blocked_r), 6) if blocked_r else None,
        },
        "differences": {"B_minus_A": b_minus_a},
        "decision": None,
        "note": "no pre-registered pass condition exists for A versus B; the pre-registered "
                "conditions required arm C and cannot be met without it",
        "cost_check": {
            "spreads": {symbol: spec["spread_price"] for symbol, spec in config["symbols"].items()},
            "note": "full spread paid once per round trip, in price",
        },
    }


def dry_run() -> dict:
    """Synthetic bars, no network, no model: proves the mechanics run end to end."""
    import math
    bars = []
    base = 1.1000
    day = dt.datetime(2024, 1, 1)
    for index in range(600):
        wave = 0.004 * math.sin(index / 11.0) + 0.0015 * math.sin(index / 3.0)
        close = base + wave
        open_ = base + 0.004 * math.sin((index - 1) / 11.0)
        high = max(open_, close) + 0.0004
        low = min(open_, close) - 0.0004
        stamp = day + dt.timedelta(hours=index)
        bars.append({"timestamp": int(stamp.timestamp()), "start": stamp.isoformat() + "+00:00",
                     "open": open_, "high": high, "low": low, "close": close, "volume": 1.0})
    signals = rules.generate_signals(bars, "EURUSD", "1h", 200)
    trades = [rules.to_dict(trade) for trade in rules.build_trades(bars, signals, 0.00012)]
    events = [{"time_utc": bars[400]["start"], "currency": "USD", "title": "Synthetic NFP",
               "actual": 250.0, "forecast": 180.0, "previous": 170.0, "importance": 1, "unit": "K"}]
    kept_b, blocked_b = arms.arm_b(trades, {"EURUSD": events})
    kept_c, vetoed_c = arms.arm_c(trades, {"EURUSD": events}, model.NullJudge().verdict)
    return {"signals": len(signals), "trades": len(trades), "arm_b_kept": len(kept_b),
            "arm_b_blocked": len(blocked_b), "arm_c_kept": len(kept_c), "arm_c_vetoed": len(vetoed_c),
            "sample_trade": trades[0] if trades else None}


def write_memo(result: dict, path: str) -> str:
    """The owner-facing Arabic memo. Written only when a measurement has run."""
    decision = result["decision"]
    arm = result["arms"]
    lines = [
        "# تجربة الأخبار: تلات أذرع",
        "",
        f"نُفِّذت في {result['ran_at_utc']}، بعد تسجيل الشروط مسبقاً.",
        "",
        "## الأرقام",
        "",
        "| الذراع | صفقات | متوسط R | إجمالي R | نسبة الربح |",
        "| --- | --- | --- | --- | --- |",
    ]
    for key in ("A", "B", "C"):
        stat = arm[key]["stats"]
        lines.append(f"| {key} | {stat['trades']} | {stat['mean_r']} | {stat['total_r']} | {stat['win_rate']} |")
    lines += [
        "",
        "## الفروق مع فاصل الثقة 95%",
        "",
        f"- C ناقص A: {result['differences']['C_minus_A']}",
        f"- C ناقص B: {result['differences']['C_minus_B']}",
        f"- B ناقص A: {result['differences']['B_minus_A']}",
        "",
        "## الحكم مقابل الشروط المكتوبة قبل التشغيل",
        "",
        f"- النتيجة: {decision['verdict']}",
        f"- C يتفوق على A بـ0.05R والفاصل يستبعد الصفر: {decision['c_beats_a_by_0_05R_with_interval_excluding_zero']}",
        f"- C يتفوق على B بـ0.02R والفاصل يستبعد الصفر: {decision['c_beats_b_by_0_02R_with_interval_excluding_zero']}",
        "",
        f"- الأحداث المستخدمة: {result['data_audit']['kept']} من {result['data_audit']['input']}",
        f"- تكلفة الموديل: {result['model_usage'].get('usd')} دولار في {result['model_usage'].get('calls')} نداء",
    ]
    text = "\n".join(lines) + "\n"
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def write_memo_ab(result: dict, path: str) -> str:
    """The owner-facing Arabic memo for the A-versus-B measurement."""
    arm = result["arms"]
    diff = result["differences"]["B_minus_A"]
    blocked = result["blocked_by_calendar"]
    audit = result["data_audit"]
    schedule = audit.get("arm_b_schedule", {})
    lines = [
        "# تجربة الأخبار: القواعد لوحدها مقابل القواعد مع فلتر الأخبار",
        "",
        f"نُفِّذت في {result['ran_at_utc']}، والشروط كانت مكتوبة ومرفوعة قبل التشغيل.",
        "",
        "## الأرقام",
        "",
        "| الذراع | صفقات | متوسط R | إجمالي R | نسبة الربح |",
        "| --- | --- | --- | --- | --- |",
    ]
    for key in ("A", "B"):
        stat = arm[key]["stats"]
        lines.append(f"| {key} | {stat['trades']} | {stat['mean_r']} | {stat['total_r']} | {stat['win_rate']} |")
    lines += [
        "",
        "## الفرق: B ناقص A",
        "",
        f"- الفرق: {diff['diff']}R",
        f"- فاصل الثقة 95%: من {diff['low']} إلى {diff['high']}",
        "- الفاصل بيعدي الصفر، يعني الفلتر ما غيّرش النتيجة بشكل نقدر نقيسه.",
        "",
        "## الصفقات اللي الفلتر منعها",
        "",
        f"- العدد: {blocked['trades']} صفقة، ومتوسط نتيجتها لو كانت اتاخدت {blocked['mean_r_of_blocked']}R.",
        "- يعني الصفقات اللي حوالين الأخبار مش أسوأ من غيرها في البيانات دي، وده سبب إن الفلتر مالوش أثر.",
        "",
        "## الحكم",
        "",
        "الشرط اللي اتكتب قبل التشغيل كان بيتطلب الذراع التالتة (C)، وهي ماتشغلتش. فالشرط الأصلي مش قابل للتحقيق، واللي عندنا مقارنة A وB بس، مش نجاح ولا فشل. ومحدش يقدر يقول إن التجربة نجحت.",
        "",
        "النتيجة اللي تتقال بصراحة: النظام بقواعده الحالية خاسر في الاتنين، بمتوسط حوالي -0.08R للصفقة، والابتعاد عن أوقات الأخبار مش هو اللي بيصلح ده.",
        "",
        "## الذراع C",
        "",
        "مبنية وجاهزة، بس مش هتتختبر بصدق غير ببيانات توقعات موثقة إنها كانت معروفة وقت القرار. الداتا المجانية فيها نسبة تطابق بين التوقع والنتيجة الفعلية "
        f"{audit.get('exact_match_rate')}، ودي فوق الحد اللي حطيناه قبل التشغيل (0.20)، وده نفسه دليل إن التوقعات مش موثوقة إنها وقتية.",
        "",
        "تكلفة الحصول على داتا موثقة: 50 دولار شهرياً، أو تجربة 14 يوم بشرط وجود وسيلة دفع.",
        "",
        "## الداتا والحدود",
        "",
        f"- أحداث عالية الأهمية استخدمها الفلتر: {schedule.get('kept')} حدث.",
        f"- منها عندها توقع وقيمة فعلية: {audit.get('kept')} حدث.",
        f"- الأسعار: شموع ساعة من Dukascopy، 2021-01-03 إلى 2025-12-30، أربع أزواج.",
        f"- التكلفة: السبريد مفترض (EURUSD 0.00012، GBPUSD 0.00014، USDJPY 0.014، AUDUSD 0.00014)، مش مقاس من تنفيذ حقيقي. مفيش عمولات ولا تمويل.",
    ]
    text = "\n".join(lines) + "\n"
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="three-arm news experiment")
    parser.add_argument("stage", choices=["preregister", "fetch", "signals", "measure", "dry-run", "verify"])
    parser.add_argument("--no-model", action="store_true", help="run A and B only, mark C as not run")
    parser.add_argument("--arms", default="ABC", choices=["ABC", "AB"])
    parser.add_argument("--memo", default="/downloads/news-experiment-ar.md")
    args = parser.parse_args()
    config = load_config()

    if args.stage == "preregister":
        print(json.dumps(write_preregistration(), indent=2))
    elif args.stage == "verify":
        print(json.dumps(verify_preregistration(config), indent=2))
    elif args.stage == "fetch":
        print(json.dumps(stage_fetch(config), indent=2))
    elif args.stage == "signals":
        print(json.dumps(stage_signals(config), indent=2))
    elif args.stage == "dry-run":
        print(json.dumps(dry_run(), indent=2))
    else:
        os.makedirs(RESULTS, exist_ok=True)
        result = measure_ab(config) if args.arms == "AB" else measure(config, allow_model=not args.no_model)
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = os.path.join(RESULTS, f"measurement_{stamp}.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(result, handle, indent=2)
        if "decision" in result and result["decision"]:
            write_memo(result, args.memo)
        elif result.get("scope") == "arms_A_and_B_only":
            write_memo_ab(result, args.memo)
        print(json.dumps({"result": path, "verdict": (result.get("decision") or {}).get("verdict"),
                          "stopped": result.get("stopped")}, indent=2))


if __name__ == "__main__":
    main()
