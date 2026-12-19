"""The pre-registered 1h momentum test.

Rule, data, split and pass bar are fixed in docs/MOMENTUM_1H_PREREGISTRATION.md, committed
before this file ran. Nothing here chooses a parameter, a cell or a window: the instrument
list is literal, the split is a date, and the strategy is the app's own
macd_roc_momentum as backend/strategy_engine.py implements it.

Out-of-sample half: Yahoo Finance hourly bars before the split date. A constant level offset
from the broker is harmless to a rule that reads changes, so R is computed inside the
Yahoo series and no cross-source price alignment is done.

Usage:
  python3 research/momentum_1h_test.py --data /tmp/tsl --out /tmp/tsl/momentum_1h_oos.json
"""
import argparse, json, math, os, sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
from strategy_engine import evaluate_strategies  # noqa: E402

# Fixed in the pre-registration, not chosen here.
FX = ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD",
      "EURJPY", "GBPJPY", "EURCHF", "EURCAD", "AUDJPY", "CADJPY", "CHFJPY", "NZDJPY"]
METALS = ["XAUUSD", "XAGUSD"]
STRATEGY = "macd_roc_momentum"
STOP_ATR = 1.5
HORIZON = 3
WINDOW = 512
STEP = 3
SPLIT = "2026-07-01"


def load_csv(path):
    bars = []
    with open(path) as fh:
        for line in fh:
            parts = line.strip().split(",")
            if len(parts) != 5:
                continue
            try:
                bars.append({"t": int(parts[0]), "o": float(parts[1]), "h": float(parts[2]),
                             "l": float(parts[3]), "c": float(parts[4])})
            except ValueError:
                continue
    bars.sort(key=lambda r: r["t"])
    return bars


def split_epoch(date_str):
    import datetime
    d = datetime.datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc)
    return int(d.timestamp())


def run_instrument(inst, bars, cost):
    rows = []
    origins = range(WINDOW, len(bars) - HORIZON, STEP)
    for origin in origins:
        window = bars[origin - WINDOW:origin]
        candles = [SimpleNamespace(timestamp=b["t"], open=b["o"], high=b["h"], low=b["l"],
                                   close=b["c"], volume=0.0) for b in window]
        try:
            result = evaluate_strategies(candles, "1h", market="forex")
        except Exception:
            continue
        side = next((s["direction"] for s in result["strategy_signals"]
                     if s["strategy"] == STRATEGY), "WAIT")
        if side not in ("BUY", "SELL"):
            continue
        atr = result.get("atr") or 0.0
        stop = STOP_ATR * atr
        entry = window[-1]["c"]
        realised = bars[origin + HORIZON - 1]["c"]
        move = realised - entry
        if stop <= 0 or move == 0:
            continue
        direction = 1 if side == "BUY" else -1
        r_mult = (move / stop) * direction
        rows.append({"inst": inst, "ts": bars[origin]["t"], "side": side,
                     "r": r_mult, "net": r_mult - cost, "atr": atr})
    return rows


def summarise(rows, cost):
    n = len(rows)
    if n == 0:
        return {"n": 0}
    nets = [r["net"] for r in rows]
    gross = [r["r"] for r in rows]
    wins = [r["r"] for r in rows if r["r"] > 0]
    losses = [abs(r["r"]) for r in rows if r["r"] < 0]
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    be = (avg_loss + cost) / (avg_win + avg_loss) if wins and losses else None
    mean_net = sum(nets) / n
    mean_gross = sum(gross) / n
    var = sum((x - mean_net) ** 2 for x in nets) / (n - 1) if n > 1 else 0.0
    se = math.sqrt(var / n) if n > 1 else None
    return {"n": n, "wins": len(wins), "losses": len(losses),
            "hit_rate_pct": round(100 * len(wins) / n, 2),
            "avg_win_r": round(avg_win, 3), "avg_loss_r": round(avg_loss, 3),
            "break_even_pct": round(100 * be, 2) if be else None,
            "avg_gross_r": round(mean_gross, 4), "avg_net_r": round(mean_net, 4),
            "net_r_stderr": round(se, 4) if se else None,
            "t_stat": round(mean_net / se, 2) if se else None,
            "cost_per_r": round(cost, 4)}


def clustered(rows):
    """Mean net R with a standard error clustered by entry timestamp."""
    n = len(rows)
    if n < 2:
        return None
    mean = sum(r["net"] for r in rows) / n
    groups = {}
    for r in rows:
        groups.setdefault(r["ts"], []).append(r["net"] - mean)
    g = len(groups)
    ss = sum(sum(v) ** 2 for v in groups.values())
    var = (g / (g - 1)) * ss / (n ** 2) if g > 1 else None
    if not var:
        return None
    se = math.sqrt(var)
    t = mean / se
    # one-sided p, normal approximation
    p = 0.5 * math.erfc(t / math.sqrt(2))
    return {"n": n, "mean_net_r": round(mean, 4), "clustered_se": round(se, 4),
            "t": round(t, 2), "p_one_sided": round(p, 4),
            "ci95_low": round(mean - 1.96 * se, 4), "ci95_high": round(mean + 1.96 * se, 4),
            "clusters": g}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="/tmp/tsl")
    ap.add_argument("--out", default="/tmp/tsl/momentum_1h_oos.json")
    ap.add_argument("--split", default=SPLIT)
    ap.add_argument("--only", default=None)
    ap.add_argument("--verified-metals", default="XAUUSD",
                    help="metals whose futures proxy passed the one-bar source check")
    args = ap.parse_args()

    costs = json.load(open(os.path.join(args.data, "costs.json")))
    cutoff = split_epoch(args.split)
    instruments = FX + METALS if not args.only else args.only.split(",")
    verified_metals = set(m.strip() for m in args.verified_metals.split(",") if m.strip())
    per_inst, all_rows, excluded = {}, [], {}
    for inst in instruments:
        path = os.path.join(args.data, f"yh_{inst}_H1.csv")
        key = f"{inst}|1h"
        if not os.path.exists(path):
            excluded[inst] = "no hourly series from the second source"
            continue
        if inst in METALS and inst not in verified_metals:
            excluded[inst] = ("second-source check not available: no broker hourly candles "
                              "to compare the futures proxy against")
            continue
        if key not in costs:
            excluded[inst] = "no measured 1h cost in the app's cost store"
            continue
        bars = [b for b in load_csv(path) if b["t"] < cutoff]
        if len(bars) < WINDOW + HORIZON + 30:
            excluded[inst] = f"only {len(bars)} bars before the split"
            continue
        cost = costs[key]["median_cost_per_r"]
        rows = run_instrument(inst, bars, cost)
        per_inst[inst] = summarise(rows, cost)
        per_inst[inst]["first_bar"] = bars[0]["t"]
        per_inst[inst]["last_bar"] = bars[-1]["t"]
        all_rows.extend(rows)
        print(json.dumps({"inst": inst, **per_inst[inst]}), flush=True)

    pooled = clustered(all_rows)
    enough = [i for i, s in per_inst.items() if s.get("n", 0) >= 100]
    positive = [i for i in enough if per_inst[i]["avg_net_r"] > 0]
    result = {"split": args.split, "strategy": STRATEGY, "per_instrument": per_inst,
              "excluded": excluded, "pooled": pooled,
              "sign_agreement": {"instruments_with_100_trades": len(enough),
                                 "positive": len(positive), "list_positive": positive}}
    if pooled:
        checks = {
            "trades_at_least_2000": pooled["n"] >= 2000,
            "mean_net_at_least_0.05": pooled["mean_net_r"] >= 0.05,
            "p_below_0.05": pooled["p_one_sided"] < 0.05,
            "sign_agreement_60pct": bool(enough) and len(positive) / len(enough) >= 0.60,
        }
        result["checks"] = checks
        result["passed"] = all(checks.values())
    json.dump(result, open(args.out, "w"), indent=1)
    print(json.dumps({"pooled": pooled, "checks": result.get("checks"),
                      "passed": result.get("passed"), "excluded": excluded}, indent=1))


if __name__ == "__main__":
    main()
