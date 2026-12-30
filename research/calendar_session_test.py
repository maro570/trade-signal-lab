"""Pre-registered test: calendar timing (A1-A7) and session opens (B1-B4).
Rules, cells, splits, cost model and pass bar are fixed in PREREGISTRATION.md (written first).
"""
import json, os, math, datetime as dt, urllib.request
import numpy as np, pandas as pd
from zoneinfo import ZoneInfo

OUT = "/workspace/calendar_session_study"
DATA = os.path.join(OUT, "data"); os.makedirs(DATA, exist_ok=True)

SYMS = {"EURUSD":"EURUSD=X","GBPUSD":"GBPUSD=X","USDJPY":"JPY=X","USDCHF":"CHF=X",
        "AUDUSD":"AUDUSD=X","USDCAD":"CAD=X","NZDUSD":"NZDUSD=X","XAUUSD":"GC=F"}
SPREAD = {"EURUSD":0.00485,"GBPUSD":0.00483,"USDJPY":0.00803,"USDCHF":0.01593,
          "AUDUSD":0.01468,"USDCAD":0.01560,"NZDUSD":0.02367,"XAUUSD":0.00648}
NONUSD_LONG = {"EURUSD":1,"GBPUSD":1,"AUDUSD":1,"NZDUSD":1,"XAUUSD":1,
               "USDJPY":-1,"USDCHF":-1,"USDCAD":-1}
INSTR = list(SYMS)

def fetch(sym, interval):
    path = os.path.join(DATA, f"{sym.replace('=','_')}_{interval}.csv")
    if os.path.exists(path) and os.path.getsize(path) > 1000:
        df = pd.read_csv(path)
    else:
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
               f"?interval={interval}&includePrePost=false&range=730d")
        if interval == "1d":
            p1 = 1104537600; p2 = int(dt.datetime.now(dt.timezone.utc).timestamp())
            url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
                   f"?interval=1d&includePrePost=false&period1={p1}&period2={p2}")
        req = urllib.request.Request(url, headers={"User-Agent":"Mozilla/5.0"})
        d = json.loads(urllib.request.urlopen(req, timeout=60).read())
        r = d["chart"]["result"][0]; q = r["indicators"]["quote"][0]
        df = pd.DataFrame({"ts": r["timestamp"], "o": q["open"], "h": q["high"],
                           "l": q["low"], "c": q["close"]}).dropna()
        df.to_csv(path, index=False)
    return df

def atr14(df):
    pc = df["c"].shift(1)
    tr = pd.concat([df["h"]-df["l"], (df["h"]-pc).abs(), (df["l"]-pc).abs()], axis=1).max(axis=1)
    return tr.rolling(14, min_periods=14).mean()

def daily_frames():
    out = {}
    for name, sym in SYMS.items():
        df = fetch(sym, "1d").copy()
        df["date"] = pd.to_datetime(df["ts"], unit="s", utc=True).dt.tz_localize(None).dt.normalize()
        df = df.drop_duplicates("date").sort_values("date").reset_index(drop=True)
        df = df[df["date"].dt.weekday < 5]            # drop Saturday/Sunday bars
        df["atr"] = atr14(df)
        out[name] = df
    return out

def hourly_frames():
    out = {}
    for name, sym in SYMS.items():
        df = fetch(sym, "1h").copy()
        df["ts"] = pd.to_datetime(df["ts"], unit="s", utc=True)
        df = df.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
        df["atr"] = atr14(df)
        out[name] = df.set_index("ts")
    return out

def make_trade(name, row_date, entry, exit_, dirn, hold, atr, mean_bar_ret):
    """dirn is the LONG direction gross (+1 = long the instrument). Cost is always paid."""
    r_pct = 1.5 * atr / entry
    if not np.isfinite(r_pct) or r_pct <= 0: return None
    gross = dirn * (exit_/entry - 1.0)
    return dict(inst=name, date=row_date, dir=dirn, hold=hold,
                grossR=gross/r_pct, costR=(SPREAD[name]/100.0)/r_pct,
                mbrR=mean_bar_ret*hold/r_pct)

def family_a(daily):
    rows = []
    for name, df in daily.items():
        d = df.dropna(subset=["atr"]).reset_index(drop=True)
        d["ym"] = d["date"].dt.to_period("M")
        d["wd"] = d["date"].dt.weekday
        mbr = float(np.log(d["c"]).diff().mean())        # unconditional mean bar log-return
        months = {}
        for ym, g in d.groupby("ym"):
            months[ym] = g.reset_index(drop=True)
        keys = sorted(months)
        # A1 month-end / A2 turn-of-month
        for i, ym in enumerate(keys[:-1]):
            cur, nxt = months[ym], months[keys[i+1]]
            dirn = NONUSD_LONG[name]
            if len(cur) >= 1:
                e = cur.iloc[-1]; x = nxt.iloc[0]
                t = make_trade(name, e["date"], e["c"], x["c"], dirn, 1, e["atr"], mbr)
                if t: t["cell"] = "A1"; rows.append(t)
            if len(cur) >= 2 and len(nxt) >= 3:
                e = cur.iloc[-2]; x = nxt.iloc[2]
                t = make_trade(name, e["date"], e["c"], x["c"], dirn, 4, e["atr"], mbr)
                if t: t["cell"] = "A2"; rows.append(t)
        # A3-A7 weekday, long direction (sign chosen on train later)
        for i in range(len(d)-1):
            e = d.iloc[i]; x = d.iloc[i+1]
            t = make_trade(name, e["date"], e["c"], x["c"], 1, 1, e["atr"], mbr)
            if t:
                t["cell"] = "A" + str(3 + int(e["wd"])); rows.append(t)
    return pd.DataFrame(rows)

def family_b(hourly):
    rows = []
    specs = [("B1","Europe/London",8,2), ("B2","Europe/London",8,6),
             ("B3","America/New_York",9,2), ("B4","America/New_York",9,6)]
    for name, df in hourly.items():
        d = df.dropna(subset=["atr"])
        mbr = float(np.log(d["c"]).diff().mean())
        local = d.index.tz_convert(  # placeholder, replaced per spec below
            "UTC")
        idx = d.index
        for cell, tz, hour, H in specs:
            loc = idx.tz_convert(tz)
            mask = (loc.hour == hour) & (loc.weekday < 5) & (loc.minute == 0)
            for ts in idx[mask]:
                if ts + pd.Timedelta(hours=H) not in d.index: continue
                e = d.loc[ts]; x = d.loc[ts + pd.Timedelta(hours=H)]
                move = e["c"] - e["o"]
                if move == 0 or not np.isfinite(e["atr"]): continue
                dirn = 1 if move > 0 else -1
                t = make_trade(name, ts.tz_convert(tz).date(), e["c"], x["c"], dirn, H, e["atr"], mbr)
                if t: t["cell"] = cell; rows.append(t)
    return pd.DataFrame(rows)

def settle(df, sign):
    """sign = +1 keeps the trade as built, -1 reverses it. Cost is paid either way."""
    out = df.copy()
    out["sign"] = sign
    out["netR"] = out["sign"]*out["grossR"] - out["costR"]
    out["driftR"] = out["sign"]*out["mbrR"] - out["costR"]
    return out

def date_series(trades):
    """per-event-date mean net R and drift R -> the clustered series the bar is judged on"""
    g = trades.groupby("date").agg(netR=("netR","mean"), driftR=("driftR","mean"),
                                   n=("netR","size"), grossR=("grossR","mean"),
                                   costR=("costR","mean"))
    return g.sort_index()

def tstat(x):
    x = np.asarray(x, float)
    if len(x) < 3: return 0.0, float(np.mean(x)) if len(x) else float("nan")
    sd = x.std(ddof=1)
    if sd == 0: return 0.0, float(x.mean())
    return float(x.mean()/(sd/math.sqrt(len(x)))), float(x.mean())

def evaluate(trades, label):
    s = date_series(trades)
    dates = s.index.to_numpy()
    n = len(dates)
    i60, i80 = int(n*0.6), int(n*0.8)
    seg = {"train": s.iloc[:i60], "confirm": s.iloc[i60:i80], "validate": s.iloc[i80:]}
    res = {"cell": label, "events": int(n), "trades": int(len(trades)),
           "start": str(pd.Timestamp(dates[0]).date()), "end": str(pd.Timestamp(dates[-1]).date())}
    for k, v in seg.items():
        t, m = tstat(v["netR"].to_numpy())
        res[k] = {"events": int(len(v)), "trades": int(v["n"].sum()), "meanR": m, "t": t}
    t_all, m_all = tstat(s["netR"].to_numpy())
    tg, mg = tstat(date_series(trades)["grossR"].to_numpy())
    res["all"] = {"events": n, "trades": int(s["n"].sum()), "meanR": m_all, "t": t_all,
                  "gross_meanR": mg, "gross_t": tg,
                  "trade_weighted_meanR": float(trades["netR"].mean()),
                  "grossR": float(trades["grossR"].mean()),
                  "costR": float(trades["costR"].mean()),
                  "driftR": float(s["driftR"].mean())}
    per = trades.groupby("inst")["netR"].agg(["mean","size"]).sort_values("mean", ascending=False)
    res["per_instrument"] = {k: {"meanR": float(v["mean"]), "n": int(v["size"])} for k, v in per.iterrows()}
    res["positive_instruments"] = int(sum(1 for k, v in res["per_instrument"].items()
                                          if v["meanR"] > 0 and v["n"] >= 50))
    res["_series"] = s["netR"].to_numpy()
    return res

def passes(r):
    c = []
    c.append(("trades", r["train"]["trades"] >= 300 and r["confirm"]["trades"] >= 100
              and r["validate"]["trades"] >= 100))
    c.append(("train", r["train"]["meanR"] > 0 and r["train"]["t"] >= 2.0))
    c.append(("confirm", r["confirm"]["meanR"] > 0 and r["confirm"]["t"] >= 1.0))
    c.append(("validate", r["validate"]["meanR"] > 0 and r["validate"]["t"] >= 1.0))
    c.append(("whole", r["all"]["meanR"] >= 0.05 and abs(r["all"]["t"]) >= 2.95))
    c.append(("breadth", r["positive_instruments"] >= 5))
    c.append(("drift", r["all"]["meanR"] - r["all"]["driftR"] > 0))
    return c

def boot_max_t(series_list, B=5000, block=20, seed=20261230):
    rng = np.random.default_rng(seed)
    stats = np.zeros((B, len(series_list)))
    centered = [np.asarray(s, float) - np.mean(s) for s in series_list]
    for j, arr in enumerate(centered):
        n = len(arr); nb = math.ceil(n/block)
        for b in range(B):
            st = rng.integers(0, n, size=nb)
            idx = (st[:, None] + np.arange(block)[None, :]).ravel()[:n] % n
            samp = arr[idx]
            sd = samp.std(ddof=1)
            stats[b, j] = 0.0 if sd == 0 else abs(samp.mean()/(sd/math.sqrt(n)))
    return np.percentile(stats.max(axis=1), 95)

SIGNS = {}

def main():
    daily, hourly = daily_frames(), hourly_frames()
    A, B = family_a(daily), family_b(hourly)
    # weekday direction chosen on train only
    for cell in ["A3","A4","A5","A6","A7"]:
        sub = settle(A[A["cell"] == cell], 1)
        s = date_series(sub); i60 = int(len(s)*0.6)
        train_mean = float(s["netR"].iloc[:i60].mean())
        sign = 1 if train_mean >= 0 else -1
        SIGNS[cell] = sign
        print(f"{cell}: train mean as long {train_mean:+.4f}R -> direction {'long' if sign>0 else 'short'}")
    results = []
    for cell in ["A1","A2","A3","A4","A5","A6","A7","B1","B2","B3","B4"]:
        raw = A[A["cell"] == cell] if cell.startswith("A") else B[B["cell"] == cell]
        sign = SIGNS.get(cell, 1)
        sub = settle(raw, sign)
        if cell.startswith("B"):   # first-hour direction already sets the sign per trade
            sub = settle(raw, 1)
            rev = settle(raw, -1)
            r = evaluate(sub, cell)
            r["reversal_netR"] = float(rev["netR"].mean())
            r["reversal_t"] = tstat(date_series(rev)["netR"].to_numpy())[0]
        else:
            r = evaluate(sub, cell)
        results.append(r)
    # multiplicity: A3-A7 counted twice (both signs were available)
    series_for_boot = [r["_series"] for r in results]
    for r in results:
        if r["cell"] in ("A3","A4","A5","A6","A7"):
            series_for_boot.append(-r["_series"])
    crit = float(boot_max_t(series_for_boot))
    out = {"bootstrap_max_t_95": crit, "cells": []}
    for r in results:
        checks = passes(r); ok = all(v for _, v in checks)
        r["checks"] = {k: bool(v) for k, v in checks}
        r["passed_cell_bars"] = ok
        r["passed_reality_check"] = ok and abs(r["all"]["t"]) >= crit
        r.pop("_series")
        out["cells"].append(r)
        print(f"\n=== {r['cell']}  events={r['events']} trades={r['trades']} {r['start']}->{r['end']}")
        for k in ("train","confirm","validate"):
            print(f"  {k:9s} n={r[k]['trades']:6d} mean={r[k]['meanR']:+.4f}R t={r[k]['t']:+.2f}")
        a = r["all"]
        print(f"  all       mean={a['meanR']:+.4f}R t={a['t']:+.2f} | trade-wtd={a['trade_weighted_meanR']:+.4f} "
              f"gross={a['gross_meanR']:+.4f} (t {a['gross_t']:+.2f}) cost={a['costR']:.4f} drift={a['driftR']:+.4f}")
        if "reversal_netR" in r:
            print(f"  reversal  net={r['reversal_netR']:+.4f}R t={r['reversal_t']:+.2f}")
        print(f"  positive instruments {r['positive_instruments']}/8  checks={r['checks']}")
        print("  per-inst:", {k: round(v['meanR'],3) for k, v in r['per_instrument'].items()})
    print(f"\nbootstrap 95th pct of max |t| over {len(series_for_boot)} tests: {crit:.2f}")
    json.dump(out, open(os.path.join(OUT,"results.json"),"w"), indent=1, default=str)
    A.to_csv(os.path.join(OUT,"trades_A.csv"), index=False); B.to_csv(os.path.join(OUT,"trades_B.csv"), index=False)

main()
