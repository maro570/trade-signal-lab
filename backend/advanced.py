"""Risk, payout economics, market regime and paper journal utilities.
All functions are broker-independent and paper-only.
"""
from __future__ import annotations
import csv, io, json, math, random, sqlite3, os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(__file__).parent / "data" / "paper_journal.sqlite3"
DB_PATH = DEFAULT_DB_PATH  # Backward-compatible override used by tests/local tooling.


def _database_url() -> str:
    # Read at call time so environment injection and dotenv loading cannot leave
    # the journal silently bound to an earlier SQLite-only configuration.
    return os.getenv("DATABASE_URL", "").strip()


def _db_path() -> Path:
    return Path(os.getenv("TSL_JOURNAL_DB_PATH", str(DB_PATH))).expanduser()


def _is_postgres() -> bool:
    return _database_url().startswith(("postgres://", "postgresql://"))


def _execute(con, sql: str, args=()):
    return con.execute(sql.replace("?", "%s") if _is_postgres() else sql, args)


def payout_economics(payout_rate: float, observed_win_rate: float | None = None, fee_rate: float = 0.0, stake: float = 1.0):
    if not math.isfinite(payout_rate) or not 0 < payout_rate <= 5: raise ValueError("payout_rate must be in (0, 5]")
    if not math.isfinite(fee_rate) or not 0 <= fee_rate < 1: raise ValueError("fee_rate must be in [0, 1)")
    if not math.isfinite(stake) or stake <= 0: raise ValueError("stake must be positive")
    win_net, loss_net = payout_rate-fee_rate, 1+fee_rate
    if win_net <= 0: raise ValueError("fees consume winning payout")
    be = loss_net/(win_net+loss_net)
    ev = None
    if observed_win_rate is not None:
        if not math.isfinite(observed_win_rate) or not 0 <= observed_win_rate <= 1: raise ValueError("observed_win_rate must be 0..1")
        ev = stake*(observed_win_rate*win_net-(1-observed_win_rate)*loss_net)
    return {"payout_rate":payout_rate,"fee_rate":fee_rate,"break_even_win_rate":be,"break_even_win_rate_pct":round(be*100,4),"expected_value_per_trade":None if ev is None else round(ev,8),"observed_win_rate":observed_win_rate,"edge_positive":None if ev is None else ev>0,"stake":stake,"warning":"Historical win rate is not a calibrated probability; require adequate out-of-sample sample size."}


def classify_regime(candles):
    closes=[float(c.close) for c in candles]
    if len(closes)<60: return {"regime":"unstable","reason":"need_at_least_60_candles"}
    def ema(vals,p):
        a=2/(p+1); out=vals[0]
        for x in vals[1:]: out=a*x+(1-a)*out
        return out
    tr=[]
    for i,c in enumerate(candles):
        prev=closes[i-1] if i else closes[i]
        tr.append(max(c.high-c.low,abs(c.high-prev),abs(c.low-prev)))
    atr=sum(tr[-14:])/14
    rel=atr/max(abs(closes[-1]),1e-12)
    # Bollinger width over the last 20 closes, normalized by mean.
    w=closes[-20:]; mean=sum(w)/20; sd=(sum((x-mean)**2 for x in w)/20)**.5
    width=4*sd/max(abs(mean),1e-12)
    trend_strength=abs(ema(closes,20)-ema(closes,50))/max(atr,1e-12)
    if rel>0.03 or width>0.12: regime="high_volatility"
    elif trend_strength>0.7: regime="trend"
    elif trend_strength<0.18 and width<0.025: regime="range"
    else: regime="unstable"
    return {"regime":regime,"atr_14":atr,"atr_relative":rel,"bollinger_width_20":width,"ema20_50_distance_atr":trend_strength}


def risk_decision(day_pnl: float, loss_streak: int, trades_today: int, daily_loss_limit: float, max_loss_streak: int, max_trades: int):
    vals=[day_pnl,daily_loss_limit]
    if not all(math.isfinite(float(x)) for x in vals): raise ValueError("risk values must be finite")
    if daily_loss_limit<=0 or min(loss_streak,trades_today,max_loss_streak,max_trades)<0: raise ValueError("invalid risk limits")
    reasons=[]
    if day_pnl <= -abs(daily_loss_limit): reasons.append("daily_loss_limit_reached")
    if max_loss_streak and loss_streak>=max_loss_streak: reasons.append("max_consecutive_losses_reached")
    if max_trades and trades_today>=max_trades: reasons.append("max_trades_reached")
    return {"trading_allowed":not reasons,"decision":"ALLOW_PAPER" if not reasons else "STOP_TRADING","reasons":reasons,"martingale":"disabled"}


def _connect():
    if _is_postgres():
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError("PostgreSQL configured but psycopg is missing; install backend requirements") from exc
        con = psycopg.connect(_database_url(), row_factory=dict_row, connect_timeout=8)
        con.execute("""CREATE TABLE IF NOT EXISTS trades (
          id BIGSERIAL PRIMARY KEY, created_at TEXT NOT NULL, symbol TEXT NOT NULL,
          timeframe TEXT NOT NULL, mode TEXT NOT NULL, otc BOOLEAN NOT NULL DEFAULT FALSE,
          direction TEXT NOT NULL, entry_price DOUBLE PRECISION, payout_rate DOUBLE PRECISION, stake DOUBLE PRECISION,
          outcome TEXT NOT NULL DEFAULT 'pending', pnl DOUBLE PRECISION NOT NULL DEFAULT 0,
          strategy TEXT NOT NULL DEFAULT '', regime TEXT NOT NULL DEFAULT '',
          accepted_reason TEXT NOT NULL DEFAULT '', rejected_reason TEXT NOT NULL DEFAULT '',
          metadata TEXT NOT NULL DEFAULT '{}')""")
        con.commit()
        return con
    db_path = _db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    con.execute("""CREATE TABLE IF NOT EXISTS trades (
      id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, symbol TEXT NOT NULL,
      timeframe TEXT NOT NULL, mode TEXT NOT NULL, otc INTEGER NOT NULL DEFAULT 0,
      direction TEXT NOT NULL, entry_price REAL, payout_rate REAL, stake REAL,
      outcome TEXT NOT NULL DEFAULT 'pending', pnl REAL NOT NULL DEFAULT 0,
      strategy TEXT NOT NULL DEFAULT '', regime TEXT NOT NULL DEFAULT '',
      accepted_reason TEXT NOT NULL DEFAULT '', rejected_reason TEXT NOT NULL DEFAULT '',
      metadata TEXT NOT NULL DEFAULT '{}')""")
    con.commit()
    return con


def add_trade(payload: dict[str,Any]):
    required=("symbol","timeframe","mode","direction")
    if any(not str(payload.get(k," ")).strip() for k in required): raise ValueError("symbol, timeframe, mode and direction are required")
    if payload["timeframe"] not in {"1m","5m","15m","1h"}: raise ValueError("unsupported timeframe")
    if payload["mode"] not in {"fixed_time","forex"}: raise ValueError("unsupported mode")
    if payload["direction"] not in {"CALL","PUT","BUY","SELL","WAIT"}: raise ValueError("unsupported direction")
    outcome=payload.get("outcome","pending")
    if outcome not in {"pending","win","loss","tie","rejected"}: raise ValueError("unsupported outcome")
    con=_connect()
    sql = """INSERT INTO trades(created_at,symbol,timeframe,mode,otc,direction,entry_price,payout_rate,stake,outcome,pnl,strategy,regime,accepted_reason,rejected_reason,metadata)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"""
    args=(datetime.now(timezone.utc).isoformat(),str(payload['symbol']),payload['timeframe'],payload['mode'],bool(payload.get('otc',False)) if _is_postgres() else int(bool(payload.get('otc',False))),payload['direction'],payload.get('entry_price'),payload.get('payout_rate'),payload.get('stake'),outcome,float(payload.get('pnl',0)),str(payload.get('strategy','')),str(payload.get('regime','')),str(payload.get('accepted_reason','')),str(payload.get('rejected_reason','')),json.dumps(payload.get('metadata',{}),ensure_ascii=False))
    cur = _execute(con, sql + (" RETURNING id" if _is_postgres() else ""), args)
    con.commit()
    row_id = cur.fetchone()["id"] if _is_postgres() else cur.lastrowid
    con.close()
    return {"id":row_id,"status":"saved","storage":"postgresql" if _is_postgres() else "local_sqlite","execution":"paper_only"}


def list_trades(limit=500, symbol=None, timeframe=None, otc=None):
    if not 1<=limit<=5000: raise ValueError("limit must be 1..5000")
    sql="SELECT * FROM trades WHERE 1=1"; args=[]
    if symbol: sql+=" AND symbol=?"; args.append(symbol)
    if timeframe: sql+=" AND timeframe=?"; args.append(timeframe)
    if otc is not None: sql+=" AND otc=?"; args.append(bool(otc) if _is_postgres() else int(otc))
    sql+=" ORDER BY id DESC LIMIT ?"; args.append(limit)
    con=_connect(); rows=[dict(r) for r in _execute(con, sql, args).fetchall()]; con.close()
    for r in rows:
        r['otc'] = bool(r['otc'])
        try:r['metadata']=json.loads(r['metadata'])
        except Exception:r['metadata']={}
    return rows


def journal_stats(rows):
    groups={}
    for r in rows:
        key=(r['symbol'],r['timeframe'],r['strategy'],bool(r['otc']))
        g=groups.setdefault(key,{"trades":0,"wins":0,"losses":0,"pnl":0.0})
        if r['outcome'] in {'win','loss','tie'}: g['trades']+=1
        if r['outcome']=='win':g['wins']+=1
        if r['outcome']=='loss':g['losses']+=1
        g['pnl']+=float(r['pnl'] or 0)
    return [{"symbol":k[0],"timeframe":k[1],"strategy":k[2],"otc":k[3],**v,"win_rate_pct":round(100*v['wins']/(v['wins']+v['losses']),2) if v['wins']+v['losses'] else None} for k,v in groups.items()]


def journal_csv(rows):
    out=io.StringIO(); fields=["id","created_at","symbol","timeframe","mode","otc","direction","entry_price","payout_rate","stake","outcome","pnl","strategy","regime","accepted_reason","rejected_reason"]
    w=csv.DictWriter(out,fieldnames=fields,extrasaction='ignore'); w.writeheader(); w.writerows(rows); return out.getvalue()


def monte_carlo_risk(returns: list[float], starting_balance: float=1000, simulations: int=1000, trades_per_path: int|None=None, seed: int=42):
    if not returns or len(returns)>10000 or any(not math.isfinite(x) for x in returns): raise ValueError("provide 1..10000 finite trade returns")
    if starting_balance<=0 or not math.isfinite(starting_balance): raise ValueError("starting_balance must be positive")
    if not 100<=simulations<=10000: raise ValueError("simulations must be 100..10000")
    n=trades_per_path or len(returns)
    if not 1<=n<=10000: raise ValueError("trades_per_path must be 1..10000")
    rng=random.Random(seed); dds=[]; finals=[]; streaks=[]
    for _ in range(simulations):
        bal=peak=starting_balance; dd=0; streak=mx=0
        for _ in range(n):
            p=returns[rng.randrange(len(returns))]; bal+=p; peak=max(peak,bal)
            if peak>0: dd=max(dd,(peak-bal)/peak)
            streak=streak+1 if p<0 else 0; mx=max(mx,streak)
        finals.append(bal); dds.append(dd*100); streaks.append(mx)
    def pct(a,p):
        a=sorted(a); i=(len(a)-1)*p; lo=int(i); hi=min(lo+1,len(a)-1); return a[lo]*(hi-i)+a[hi]*(i-lo)
    return {"simulations":simulations,"trades_per_path":n,"ending_balance_percentiles":{"p05":round(pct(finals,.05),2),"p50":round(pct(finals,.5),2),"p95":round(pct(finals,.95),2)},"max_drawdown_pct_percentiles":{"p50":round(pct(dds,.5),2),"p95":round(pct(dds,.95),2)},"max_loss_streak_p95":round(pct(streaks,.95),2),"probability_below_start_pct":round(100*sum(x<starting_balance for x in finals)/simulations,2),"warning":"Bootstrap stress test of supplied returns; not a forecast and does not correct selection bias or market regime changes."}


def update_trade_outcome(trade_id: int, outcome: str, pnl: float):
    if trade_id <= 0: raise ValueError("trade_id must be positive")
    if outcome not in {"win","loss","tie","rejected"}: raise ValueError("outcome must be win, loss, tie or rejected")
    if not math.isfinite(pnl): raise ValueError("pnl must be finite")
    con=_connect()
    cur=_execute(con,"UPDATE trades SET outcome=?, pnl=? WHERE id=?",(outcome,float(pnl),trade_id))
    con.commit(); changed=cur.rowcount; con.close()
    if not changed: raise ValueError("trade_id not found")
    return {"id":trade_id,"outcome":outcome,"pnl":float(pnl),"status":"updated","execution":"paper_only"}


def journal_pdf(rows):
    """Create a compact English-labelled PDF to avoid missing Arabic font shaping."""
    from io import BytesIO
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    buff=BytesIO(); doc=SimpleDocTemplate(buff,pagesize=landscape(A4),rightMargin=24,leftMargin=24,topMargin=24,bottomMargin=24)
    styles=getSampleStyleSheet(); story=[Paragraph("Trade Signal Lab — Paper Trading Journal",styles["Title"]),Spacer(1,10)]
    data=[["ID","Created UTC","Symbol","TF","Mode","OTC","Direction","Outcome","PnL","Strategy","Regime"]]
    for r in rows:
        data.append([str(r.get("id","")),str(r.get("created_at",""))[:19],str(r.get("symbol","")),str(r.get("timeframe","")),str(r.get("mode","")),"Yes" if r.get("otc") else "No",str(r.get("direction","")),str(r.get("outcome","")),str(r.get("pnl",0)),str(r.get("strategy",""))[:24],str(r.get("regime",""))[:18]])
    table=Table(data,repeatRows=1,colWidths=[28,100,65,30,55,28,55,55,40,90,70])
    table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#263238")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),.25,colors.grey),("FONTSIZE",(0,0),(-1,-1),7),("VALIGN",(0,0),(-1,-1),"MIDDLE"),("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#ECEFF1")])]))
    story.append(table); story.append(Spacer(1,8)); story.append(Paragraph("Paper trading records only. This report does not imply actual broker execution or future profitability.",styles["BodyText"]))
    doc.build(story); return buff.getvalue()
