"""Score the frozen forecast-strength test. Reads the JSONL rows, applies the frozen rule.

Spec: research/FORECAST_STRENGTH_1H_PREREGISTRATION.md. This file chooses nothing.
"""
import argparse, datetime, json, math, statistics as st, sys, os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from forecast_strength_cost import all_in_price, SPEC

DEV_END = "2025-03-04"
HORIZON_BARS = 3
STOP_ATR = 1.5
PCT = 80


def epoch(d):
    return int(datetime.datetime.strptime(d, "%Y-%m-%d")
               .replace(tzinfo=datetime.timezone.utc).timestamp())


def load(paths):
    rows, seen = [], set()
    for p in paths:
        if not os.path.exists(p):
            continue
        for line in open(p):
            try:
                r = json.loads(line)
            except Exception:
                continue
            key = (r["inst"], r["origin"])
            if key in seen:
                continue
            seen.add(key)
            rows.append(r)
    rows.sort(key=lambda r: (r["inst"], r["origin"]))
    return rows


def pct(values, q):
    v = sorted(values)
    if not v:
        return None
    k = (len(v) - 1) * q / 100.0
    lo, hi = math.floor(k), math.ceil(k)
    return v[lo] if lo == hi else v[lo] + (v[hi] - v[lo]) * (k - lo)


def two_way_cluster(rows, key_a, key_b, value):
    """Cameron-Gelbach-Miller two-way cluster-robust variance of the mean."""
    n = len(rows)
    mean = sum(r[value] for r in rows) / n
    resid = [r[value] - mean for r in rows]

    def one_way(keys):
        groups = {}
        for k, e in zip(keys, resid):
            groups[k] = groups.get(k, 0.0) + e
        g = len(groups)
        if g < 2:
            return None, g
        ss = sum(v * v for v in groups.values())
        return (g / (g - 1.0)) * ss / (n * n), g

    va, ga = one_way([r[key_a] for r in rows])
    vb, gb = one_way([r[key_b] for r in rows])
    vab, gab = one_way([(r[key_a], r[key_b]) for r in rows])
    if None in (va, vb, vab):
        return None
    var = va + vb - vab
    return {"mean": mean, "se": math.sqrt(var) if var > 0 else None,
            "var": var, "clusters_a": ga, "clusters_b": gb, "clusters_ab": gab}


def one_way_cluster(rows, key, value):
    """Mean with a one-way cluster-robust standard error."""
    n = len(rows)
    if n < 2:
        return None
    mean = sum(r[value] for r in rows) / n
    groups = {}
    for r in rows:
        groups[r[key]] = groups.get(r[key], 0.0) + (r[value] - mean)
    g = len(groups)
    if g < 2:
        return None
    ss = sum(v * v for v in groups.values())
    var = (g / (g - 1.0)) * ss / (n * n)
    se = math.sqrt(var) if var > 0 else None
    return {"mean": mean, "se": se, "var": var, "clusters_b": g}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", nargs="+", required=True)
    ap.add_argument("--out", default="/tmp/tsl/data/forecast_strength_result.json")
    args = ap.parse_args()

    rows = load(args.rows)
    cutoff = epoch(DEV_END)
    for r in rows:
        r["strength"] = abs(r["forecast"] - r["entry"]) / r["atr14"] if r["atr14"] > 0 else None
    rows = [r for r in rows if r["strength"] is not None]

    dev = [r for r in rows if r["ts"] < cutoff]
    conf_all = [r for r in rows if r["ts"] >= cutoff]
    threshold = pct([r["strength"] for r in dev], PCT)

    taken = [r for r in conf_all if r["strength"] > threshold]

    for r in taken:
        move = r["realised"] - r["entry"]
        sign = 1 if r["forecast"] > r["entry"] else (-1 if r["forecast"] < r["entry"] else 0)
        r["side"] = "BUY" if sign > 0 else "SELL"
        stop = STOP_ATR * r["atr14"]
        r["gross_r"] = sign * move / stop
        exit_ts = r["ts"] + HORIZON_BARS * 3600
        c = all_in_price(r["inst"], r["side"], r["ts"], exit_ts, r["entry"])
        r["cost_price"] = c["total"]
        r["cost_r"] = c["total"] / stop
        r["spread_r"] = c["spread"] / stop
        r["slip_r"] = c["slippage"] / stop
        r["swap_r"] = c["swap"] / stop
        r["net_r"] = r["gross_r"] - r["cost_r"]
        r["net_no_slip"] = r["gross_r"] - (c["spread"] + c["swap"]) / stop
        r["week"] = datetime.datetime.fromtimestamp(
            r["ts"], datetime.timezone.utc).strftime("%G-W%V")

    per_inst = {}
    for inst in sorted({r["inst"] for r in taken}):
        sub = [r for r in taken if r["inst"] == inst]
        nets = [r["net_r"] for r in sub]
        per_inst[inst] = {
            "n": len(sub),
            "gross_r": round(sum(r["gross_r"] for r in sub) / len(sub), 4),
            "cost_r": round(sum(r["cost_r"] for r in sub) / len(sub), 4),
            "net_r": round(sum(nets) / len(nets), 4),
            "net_r_no_slip": round(sum(r["net_no_slip"] for r in sub) / len(sub), 4),
            "hit_pct": round(100 * sum(1 for x in sub if x["gross_r"] > 0) / len(sub), 2),
            "spread_r": round(sum(r["spread_r"] for r in sub) / len(sub), 4),
            "slip_r": round(sum(r["slip_r"] for r in sub) / len(sub), 4),
            "swap_r": round(sum(r["swap_r"] for r in sub) / len(sub), 4),
            "total_cost_charged_r": round(sum(r["cost_r"] for r in sub), 1),
        }

    pooled = two_way_cluster(taken, "inst", "week", "net_r")
    pooled_gross = two_way_cluster(taken, "inst", "week", "gross_r")
    # With a single instrument the instrument dimension has one cluster, so two-way
    # clustering is not defined. Fall back to week-only clustering and label the basis
    # rather than reporting no interval at all.
    cluster_basis = "instrument+week"
    if not pooled or pooled.get("se") is None:
        pool_w = one_way_cluster(taken, "week", "net_r")
        gross_w = one_way_cluster(taken, "week", "gross_r")
        if pool_w:
            pooled = pool_w
            pooled_gross = gross_w
            cluster_basis = "week only (single instrument: instrument clustering undefined)"
    result = {
        "rows_scored": len(rows),
        "dev_observations": len(dev),
        "confirmation_observations": len(conf_all),
        "frozen_threshold_p80": round(threshold, 6),
        "confirmation_trades": len(taken),
        "sample_floor_met": len(taken) >= 1500,
        "per_instrument": per_inst,
        "pooled_net": pooled,
        "pooled_gross": pooled_gross,
        "total_cost_charged_r": round(sum(r["cost_r"] for r in taken), 1),
        "cluster_basis": cluster_basis,
        "instruments_scored": sorted({r["inst"] for r in taken}),
        "mean_cost_r": round(sum(r["cost_r"] for r in taken) / len(taken), 4),
        "mean_gross_r": round(sum(r["gross_r"] for r in taken) / len(taken), 4),
        "mean_net_r": round(sum(r["net_r"] for r in taken) / len(taken), 4),
        "hit_pct": round(100 * sum(1 for r in taken if r["gross_r"] > 0) / len(taken), 2),
    }
    if pooled and pooled["se"]:
        m, se = pooled["mean"], pooled["se"]
        result["ci95_net"] = [round(m - 1.96 * se, 4), round(m + 1.96 * se, 4)]
        result["t_net"] = round(m / se, 2)
    if pooled_gross and pooled_gross["se"]:
        m, se = pooled_gross["mean"], pooled_gross["se"]
        result["ci95_gross"] = [round(m - 1.96 * se, 4), round(m + 1.96 * se, 4)]
        result["t_gross"] = round(m / se, 2)

    # supporting only, not a pass criterion
    qs = [pct([r["strength"] for r in conf_all], 100 * k / 3) for k in (1, 2)]
    for label, sub in (("tercile_1_low", [r for r in conf_all if r["strength"] <= qs[0]]),
                       ("tercile_2_mid", [r for r in conf_all if qs[0] < r["strength"] <= qs[1]]),
                       ("tercile_3_high", [r for r in conf_all if r["strength"] > qs[1]])):
        if sub:
            nets = []
            for r in sub:
                sign = 1 if r["forecast"] > r["entry"] else -1
                stop = STOP_ATR * r["atr14"]
                g = sign * (r["realised"] - r["entry"]) / stop
                c = all_in_price(r["inst"], "BUY" if sign > 0 else "SELL",
                                 r["ts"], r["ts"] + HORIZON_BARS * 3600, r["entry"])
                nets.append(g - c["total"] / stop)
            result.setdefault("terciles", {})[label] = {
                "n": len(sub), "mean_net_r": round(sum(nets) / len(nets), 4)}

    json.dump(result, open(args.out, "w"), indent=1)
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
