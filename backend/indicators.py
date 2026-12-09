"""Transparent OHLC indicator calculations for Trade Signal Lab.
All functions use only supplied candles; no broker connection is made here.
"""
from math import isnan


def _sma(v, n):
    return sum(v[-n:]) / n if len(v) >= n else None


def _ema_series(v, n):
    if not v: return []
    a=2/(n+1); out=[v[0]]
    for x in v[1:]: out.append(a*x+(1-a)*out[-1])
    return out


def _rsi_series(v, n=14):
    if len(v) < n+1: return []
    d=[v[i]-v[i-1] for i in range(1,len(v))]
    g=[max(x,0) for x in d]; l=[max(-x,0) for x in d]
    ag=sum(g[:n])/n; al=sum(l[:n])/n; out=[None]*n
    out.append(100.0 if al==0 else 100-100/(1+ag/al))
    for i in range(n,len(d)):
        ag=(ag*(n-1)+g[i])/n; al=(al*(n-1)+l[i])/n
        out.append(100.0 if al==0 else 100-100/(1+ag/al))
    return out


def _tr(c, i):
    prev=c[i-1].close if i else c[i].close
    x=c[i]
    return max(x.high-x.low,abs(x.high-prev),abs(x.low-prev))


def _atr_series(c,n=14):
    tr=[_tr(c,i) for i in range(len(c))]
    if len(tr)<n:return []
    out=[None]*(n-1); cur=sum(tr[:n])/n; out.append(cur)
    for x in tr[n:]: cur=((n-1)*cur+x)/n; out.append(cur)
    return out


def _wma(v,n):
    if len(v)<n:return None
    w=list(range(1,n+1)); return sum(a*b for a,b in zip(v[-n:],w))/sum(w)



def market_structure_context(candles):
    """Return confirmed, non-repainting OHLC proxies for SMC/ICT/Wyckoff concepts.

    FVG uses the three-candle gap definition. Swing levels require two right-side
    candles. Order-block zones are the last opposite candle before a close-confirmed
    break; they are heuristic zones, not exchange order-book data.
    """
    n=len(candles)
    result={"Market_Structure":"insufficient_history","BOS":"none","CHoCH":"none",
            "Liquidity_Sweep":"none","FVG":"none","FVG_low":None,"FVG_high":None,
            "Order_Block":"none","Order_Block_low":None,"Order_Block_high":None,
            "Premium_Discount":"unknown","Wyckoff_Event":"none"}
    if n<12:
        return result
    last=candles[-1]
    # Confirmed pivots only: exclude the two most recent bars from pivot candidates.
    piv_hi=[]; piv_lo=[]
    for i in range(2,n-2):
        hs=[candles[j].high for j in range(i-2,i+3)]
        ls=[candles[j].low for j in range(i-2,i+3)]
        if candles[i].high==max(hs) and hs.count(candles[i].high)==1: piv_hi.append((i,candles[i].high))
        if candles[i].low==min(ls) and ls.count(candles[i].low)==1: piv_lo.append((i,candles[i].low))
    prior_high=piv_hi[-1][1] if piv_hi else max(x.high for x in candles[-12:-2])
    prior_low=piv_lo[-1][1] if piv_lo else min(x.low for x in candles[-12:-2])
    older_high=piv_hi[-2][1] if len(piv_hi)>1 else prior_high
    older_low=piv_lo[-2][1] if len(piv_lo)>1 else prior_low
    bias="bullish" if prior_high>older_high and prior_low>older_low else "bearish" if prior_high<older_high and prior_low<older_low else "range"
    result["Market_Structure"]=bias
    broke_up=last.close>prior_high; broke_down=last.close<prior_low
    result["BOS"]="bullish" if broke_up and bias!="bearish" else "bearish" if broke_down and bias!="bullish" else "none"
    result["CHoCH"]="bullish" if broke_up and bias=="bearish" else "bearish" if broke_down and bias=="bullish" else "none"
    result["Liquidity_Sweep"]="buy_side" if last.high>prior_high and last.close<prior_high else "sell_side" if last.low<prior_low and last.close>prior_low else "none"
    if last.low>candles[-3].high:
        result.update({"FVG":"bullish","FVG_low":candles[-3].high,"FVG_high":last.low})
    elif last.high<candles[-3].low:
        result.update({"FVG":"bearish","FVG_low":last.high,"FVG_high":candles[-3].low})
    # Last opposite body in the eight bars preceding a confirmed displacement.
    if broke_up:
        candidates=[x for x in candles[-9:-1] if x.close<x.open]
        if candidates:
            x=candidates[-1]; result.update({"Order_Block":"bullish","Order_Block_low":x.low,"Order_Block_high":max(x.open,x.close)})
    elif broke_down:
        candidates=[x for x in candles[-9:-1] if x.close>x.open]
        if candidates:
            x=candidates[-1]; result.update({"Order_Block":"bearish","Order_Block_low":min(x.open,x.close),"Order_Block_high":x.high})
    mid=(prior_high+prior_low)/2
    result["Premium_Discount"]="discount" if last.close<mid else "premium" if last.close>mid else "equilibrium"
    # Wyckoff spring/upthrust proxies require a rejection back inside a recent range.
    range_high=max(x.high for x in candles[-21:-1]); range_low=min(x.low for x in candles[-21:-1])
    if last.low<range_low and last.close>range_low: result["Wyckoff_Event"]="spring"
    elif last.high>range_high and last.close<range_high: result["Wyckoff_Event"]="upthrust"
    return result

def calculate_indicators(candles):
    """Return latest values for the APK's indicator catalogue where computable.
    Values are explicitly None when input history/volume is insufficient.
    """
    c=candles; close=[x.close for x in c]; high=[x.high for x in c]; low=[x.low for x in c]
    op=[x.open for x in c]; n=len(c); out={}
    def put(k,v): out[k]=round(float(v),8) if v is not None and isinstance(v,(int,float)) else v
    # Moving averages
    for p in (9,20,50,200): put(f'SMA_{p}',_sma(close,p)); put(f'EMA_{p}',_ema_series(close,p)[-1] if n >= p else None)
    put('WMA_20',_wma(close,20))
    # MACD
    e12,e26=_ema_series(close,12),_ema_series(close,26)
    ml=[a-b for a,b in zip(e12,e26)]; sig=_ema_series(ml,9)
    put('MACD',ml[-1] if ml else None); put('MACD_signal',sig[-1] if sig else None); put('MACD_histogram',ml[-1]-sig[-1] if ml and sig else None)
    # RSI
    rs=_rsi_series(close,14); put('RSI_14',rs[-1] if rs else None)
    # Bollinger / inverse Bollinger share statistical bands
    mid=_sma(close,20); sd=(sum((x-mid)**2 for x in close[-20:])/20)**0.5 if mid is not None else None
    put('Bollinger_mid',mid); put('Bollinger_upper',mid+2*sd if sd is not None else None); put('Bollinger_lower',mid-2*sd if sd is not None else None)
    put('Inverse_Bollinger_upper_2sigma',mid+2*sd if sd is not None else None); put('Inverse_Bollinger_lower_2sigma',mid-2*sd if sd is not None else None)
    # Stochastic and Stoch RSI
    if n>=14:
        hh=max(high[-14:]); ll=min(low[-14:]); put('Stochastic_K',50 if hh==ll else 100*(close[-1]-ll)/(hh-ll))
    else: put('Stochastic_K',None)
    rsi_vals=[x for x in rs if x is not None]
    if len(rsi_vals)>=14:
        lo_r,hi_r=min(rsi_vals[-14:]),max(rsi_vals[-14:]); put('Stochastic_RSI_K',0 if hi_r==lo_r else 100*(rsi_vals[-1]-lo_r)/(hi_r-lo_r))
    else: put('Stochastic_RSI_K',None)
    # DeMarker
    if n>=15:
        up=[max(high[i]-high[i-1],0) for i in range(n-13,n)]
        dn=[max(low[i-1]-low[i],0) for i in range(n-13,n)]
        su,sdn=sum(up)/14,sum(dn)/14; put('DeMarker',1 if su+sdn==0 else su/(su+sdn))
    else: put('DeMarker',None)
    # Aroon
    if n>=25:
        wh=high[-25:]; wl=low[-25:]; hi_idx=len(wh)-1-wh[::-1].index(max(wh)); lo_idx=len(wl)-1-wl[::-1].index(min(wl)); put('Aroon_Up',100*(hi_idx+1)/25); put('Aroon_Down',100*(lo_idx+1)/25)
    else: put('Aroon_Up',None); put('Aroon_Down',None)
    # CCI
    tp=[(x.high+x.low+x.close)/3 for x in c]
    if n>=20:
        m=sum(tp[-20:])/20; md=sum(abs(x-m) for x in tp[-20:])/20; put('CCI_20',0 if md==0 else (tp[-1]-m)/(.015*md))
    else: put('CCI_20',None)
    # ROC / Momentum / DPO
    put('ROC_14',100*(close[-1]/close[-15]-1) if n>=15 and close[-15] else None)
    put('Momentum_14',close[-1]-close[-15] if n>=15 else None)
    put('DPO_20',close[-11]-_sma(close[-21:-1],20) if n>=21 else None)
    # Williams %R
    if n>=14:
        hh,ll=max(high[-14:]),min(low[-14:]); put('Williams_R',0 if hh==ll else -100*(hh-close[-1])/(hh-ll))
    else: put('Williams_R',None)
    # Ichimoku latest unshifted lines
    def midpoint(period): return (max(high[-period:])+min(low[-period:]))/2 if n>=period else None
    ten,kij,spanb=midpoint(9),midpoint(26),midpoint(52)
    put('Ichimoku_Tenkan',ten); put('Ichimoku_Kijun',kij); put('Ichimoku_SenkouA',(ten+kij)/2 if ten is not None and kij is not None else None); put('Ichimoku_SenkouB',spanb)
    # Alligator SMMA approximated as rolling SMMA values, no visual forward shift
    def smma(v,p):
        if len(v)<p:return None
        z=sum(v[:p])/p
        for x in v[p:]: z=(z*(p-1)+x)/p
        return z
    put('Alligator_Jaw',smma(tp,13)); put('Alligator_Teeth',smma(tp,8)); put('Alligator_Lips',smma(tp,5))
    # Bill Williams AO and Gator (difference between shifted Alligator lines unavailable in scalar snapshot)
    med=[(x.high+x.low)/2 for x in c]
    put('Awesome_Oscillator',_sma(med,5)-_sma(med,34) if n>=34 else None)
    jaw,teeth,lips=smma(tp,13),smma(tp,8),smma(tp,5)
    put('Gator_upper',abs(jaw-teeth) if jaw is not None and teeth is not None else None); put('Gator_lower',-abs(teeth-lips) if teeth is not None and lips is not None else None)
    # Bulls/Bears power
    ema13=_ema_series(close,13)[-1] if n>=13 else None
    put('BullsPower',high[-1]-ema13 if ema13 is not None else None); put('BearsPower',low[-1]-ema13 if ema13 is not None else None)
    # ADX and directional indicators (rolling approximation)
    if n>=15:
        pdm=[]; mdm=[]; trs=[]
        for i in range(1,n):
            up=high[i]-high[i-1]; dn=low[i-1]-low[i]
            pdm.append(max(up,0) if up>dn else 0); mdm.append(max(dn,0) if dn>up else 0); trs.append(_tr(c,i))
        trsum=sum(trs[-14:]) or 1e-12; pdi=100*sum(pdm[-14:])/trsum; mdi=100*sum(mdm[-14:])/trsum
        put('ADX_14',100*abs(pdi-mdi)/max(pdi+mdi,1e-12)); put('Plus_DI',pdi); put('Minus_DI',mdi)
    else: put('ADX_14',None); put('Plus_DI',None); put('Minus_DI',None)
    # ATR
    av=_atr_series(c,14); put('ATR_14',av[-1] if av else None)
    # Parabolic SAR: basic iterative implementation
    if n>=3:
        bull=close[1]>=close[0]; sar=low[0] if bull else high[0]; ep=high[1] if bull else low[1]; af=.02
        for i in range(2,n):
            sar=sar+af*(ep-sar)
            if bull:
                sar=min(sar,low[i-1],low[i-2])
                if low[i]<sar: bull=False; sar=ep; ep=low[i]; af=.02
                elif high[i]>ep: ep=high[i]; af=min(.2,af+.02)
            else:
                sar=max(sar,high[i-1],high[i-2])
                if high[i]>sar: bull=True; sar=ep; ep=high[i]; af=.02
                elif low[i]<ep: ep=low[i]; af=min(.2,af+.02)
        put('Parabolic_SAR',sar)
    else: put('Parabolic_SAR',None)
    # Donchian and pivots based on prior 20 candles (not calendar sessions)
    if n>=21:
        top=max(high[-21:-1]); bot=min(low[-21:-1]); put('Donchian_upper',top); put('Donchian_lower',bot); put('Donchian_mid',(top+bot)/2)
        ph,pl,pc=max(high[-21:-1]),min(low[-21:-1]),close[-2]; pp=(ph+pl+pc)/3
        put('Pivot_PP',pp); put('Pivot_R1',2*pp-pl); put('Pivot_S1',2*pp-ph); put('Pivot_R2',pp+(ph-pl)); put('Pivot_S2',pp-(ph-pl))
    else:
        for k in ('Donchian_upper','Donchian_lower','Donchian_mid','Pivot_PP','Pivot_R1','Pivot_S1','Pivot_R2','Pivot_S2'): put(k,None)
    # Supertrend latest direction/band using ATR(7), multiplier 3
    a7=_atr_series(c,7)
    if a7 and a7[-1] is not None:
        basic_up=(high[-1]+low[-1])/2+3*a7[-1]; basic_dn=(high[-1]+low[-1])/2-3*a7[-1]
        put('Supertrend_band',basic_dn if close[-1]>basic_dn else basic_up); put('Supertrend_direction','up' if close[-1]>basic_dn else 'down')
    else: put('Supertrend_band',None); put('Supertrend_direction','unknown')
    # Keltner 20 EMA +/- ATR(10)
    a10=_atr_series(c,10); em20=_ema_series(close,20)[-1] if n>=20 else None
    put('Keltner_mid',em20); put('Keltner_upper',em20+a10[-1] if em20 is not None and a10 and a10[-1] is not None else None); put('Keltner_lower',em20-a10[-1] if em20 is not None and a10 and a10[-1] is not None else None)
    # Fractals and ZigZag are confirmed only with right-side bars; avoid claiming live pivots.
    if n>=5:
        mid_i=n-3; put('Fractal_high',high[mid_i] if high[mid_i]>max(high[mid_i-2:mid_i]+high[mid_i+1:mid_i+3]) else None); put('Fractal_low',low[mid_i] if low[mid_i]<min(low[mid_i-2:mid_i]+low[mid_i+1:mid_i+3]) else None)
    else: put('Fractal_high',None); put('Fractal_low',None)
    put('ZigZag_last_confirmed_pivot', None) # Requires configurable depth/deviation and repaint-aware history.
    vols=[x.volume for x in c]
    put('Volume_latest',vols[-1] if vols and vols[-1] is not None else None)
    put('Volume_SMA_20',_sma(vols,20) if len(vols)>=20 and all(x is not None for x in vols[-20:]) else None)
    # SMC / ICT / Wyckoff-style price-structure context. These are descriptive
    # OHLC heuristics, not institutional order-flow or volume-profile claims.
    structure = market_structure_context(c)
    out.update(structure)
    # Moon phase is astronomical/calendar decoration, not a price-derived trading indicator.
    put('Moon_Phase',None)
    return out


def _rsi_wilder_aligned(values, period=14):
    """Wilder RSI aligned to input indices; warm-up positions are None."""
    size = len(values)
    out = [None] * size
    if period <= 0 or size <= period:
        return out
    gains = []
    losses = []
    for i in range(1, size):
        change = values[i] - values[i - 1]
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    def value(gain, loss):
        if gain == 0 and loss == 0:
            return 50.0
        if loss == 0:
            return 100.0
        if gain == 0:
            return 0.0
        return 100.0 - 100.0 / (1.0 + gain / loss)

    out[period] = value(avg_gain, avg_loss)
    for i in range(period + 1, size):
        change_index = i - 1
        avg_gain = (avg_gain * (period - 1) + gains[change_index]) / period
        avg_loss = (avg_loss * (period - 1) + losses[change_index]) / period
        out[i] = value(avg_gain, avg_loss)
    return out


def _atr_wilder_aligned(candles, period=14):
    """Wilder ATR aligned to candle indices; first value is at period - 1."""
    size = len(candles)
    out = [None] * size
    if period <= 0 or size < period:
        return out
    true_ranges = [_tr(candles, i) for i in range(size)]
    current = sum(true_ranges[:period]) / period
    out[period - 1] = current
    for i in range(period, size):
        current = ((period - 1) * current + true_ranges[i]) / period
        out[i] = current
    return out


def calculate_indicator_series(candles, ema_periods=(9, 20, 21, 50, 200), rsi_period=14, atr_period=14):
    """Return aligned full-history EMA, Wilder RSI and Wilder ATR series."""
    closes = [c.close for c in candles]
    result = {}
    for period in ema_periods:
        values = _ema_series(closes, period)
        result[f"ema_{period}"] = values
    result[f"rsi_{rsi_period}"] = _rsi_wilder_aligned(closes, rsi_period)
    result[f"atr_{atr_period}"] = _atr_wilder_aligned(candles, atr_period)
    return result


def detect_divergences(candles, rsi_series, left=3, right=3, max_lookback=100):
    """Detect regular divergences from confirmed swing pivots only.

    A pivot at index p is usable only after `right` candles have closed.
    Returned confirmation_index is therefore never later than the latest candle.
    """
    if left < 1 or right < 1:
        raise ValueError("left and right must be positive integers")
    if len(candles) != len(rsi_series):
        raise ValueError("candles and rsi_series must have equal lengths")
    n = len(candles)
    if n < left + right + 3:
        return {"type": "none", "bullish": None, "bearish": None}

    first = max(left, n - max_lookback)
    last_confirmed = n - right - 1
    lows, highs = [], []
    for p in range(first, last_confirmed + 1):
        rsi_value = rsi_series[p]
        if rsi_value is None:
            continue
        low_window = [candles[j].low for j in range(p - left, p + right + 1)]
        high_window = [candles[j].high for j in range(p - left, p + right + 1)]
        # Strict pivots avoid ambiguous equal-price plateaus.
        if candles[p].low == min(low_window) and low_window.count(candles[p].low) == 1:
            lows.append(p)
        if candles[p].high == max(high_window) and high_window.count(candles[p].high) == 1:
            highs.append(p)

    bullish = bearish = None
    if len(lows) >= 2:
        a, b = lows[-2], lows[-1]
        if candles[b].low < candles[a].low and rsi_series[b] > rsi_series[a]:
            bullish = {
                "type": "regular_bullish", "pivot_indices": [a, b],
                "confirmation_index": b + right,
                "price_lows": [candles[a].low, candles[b].low],
                "rsi_lows": [rsi_series[a], rsi_series[b]],
            }
    if len(highs) >= 2:
        a, b = highs[-2], highs[-1]
        if candles[b].high > candles[a].high and rsi_series[b] < rsi_series[a]:
            bearish = {
                "type": "regular_bearish", "pivot_indices": [a, b],
                "confirmation_index": b + right,
                "price_highs": [candles[a].high, candles[b].high],
                "rsi_highs": [rsi_series[a], rsi_series[b]],
            }
    kind = "regular_bullish" if bullish else "regular_bearish" if bearish else "none"
    return {"type": kind, "bullish": bullish, "bearish": bearish}
