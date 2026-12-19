"""Vectorised second implementation of the six strategy rules.

This module does NOT import backend/strategy_engine.py. It is a line-by-line
transcription of the branch conditions in that file (commit 4532e9f4) into
numpy/pandas, written for one purpose: to give the project a second, independently
written signal path whose output can be compared with the original.

The transcription is literal on purpose, including the quirks:
  * EMAs are seeded with the first close and recursed (pandas ewm(adjust=False)).
  * ATR is the simple mean of the last 14 true ranges, first bar's previous close = its own close.
  * RSI uses simple averages of the last 14 changes, not Wilder smoothing.
  * Bollinger standard deviation is population (ddof=0) over 20 closes.
  * Donchian and the expansion baseline look at the 20 / 14 bars BEFORE the decision bar.
  * The MACD signal line is an EMA of the MACD history, seeded with the first MACD value.

Signal convention: value at index t is the decision a strategy would emit from data up to
and including bar t. A trade acts on that decision at bar t+1.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

STRATEGIES = (
    "ema_directional_efficiency_trend",
    "donchian_atr_breakout",
    "bollinger_rsi_mean_reversion",
    "macd_roc_momentum",
    "volatility_expansion",
    "liquidity_sweep_reversal",
)
STRENGTH = {
    "ema_directional_efficiency_trend": 2,
    "donchian_atr_breakout": 2,
    "bollinger_rsi_mean_reversion": 2,
    "macd_roc_momentum": 1,
    "volatility_expansion": 2,
    "liquidity_sweep_reversal": 1,
}
BUY, SELL, WAIT = 1, -1, 0


def load_config(path: str | Path) -> dict:
    return json.loads(Path(path).read_text())


def _series(values) -> pd.Series:
    return pd.Series(np.asarray(values, dtype=float))


def compute_signals(df: pd.DataFrame, timeframe: str, market: str, config: dict) -> dict:
    """Return {strategy: int8 array} aligned to df's bars, plus the regime array."""
    o = _series(df["open"].to_numpy())
    h = _series(df["high"].to_numpy())
    l = _series(df["low"].to_numpy())
    c = _series(df["close"].to_numpy())
    n = len(df)

    ema20 = c.ewm(span=20, adjust=False).mean()
    ema50 = c.ewm(span=50, adjust=False).mean()

    previous_close = c.shift(1)
    previous_close.iloc[0] = c.iloc[0]
    true_range = pd.concat([h - l, (h - previous_close).abs(), (l - previous_close).abs()], axis=1).max(axis=1)
    atr = true_range.rolling(14).mean()
    atr_pct = atr / c

    mean20 = c.rolling(20).mean()
    std20 = c.rolling(20).std(ddof=0)
    bb_upper = mean20 + 2.0 * std20
    bb_lower = mean20 - 2.0 * std20
    trend_strength = (ema20 - ema50).abs() / atr

    regime = np.select(
        [atr_pct.to_numpy() > 0.02,
         trend_strength.to_numpy() >= 0.65,
         (trend_strength.to_numpy() <= 0.20) & (((bb_upper - bb_lower) / c).to_numpy() < 0.025)],
        ["high_volatility", "trend", "range"],
        default="transition",
    )

    delta = c.diff()
    gains = delta.clip(lower=0).rolling(14).mean()
    losses = (-delta.clip(upper=0)).rolling(14).mean()
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = 100.0 - 100.0 / (1.0 + gains.to_numpy() / losses.to_numpy())
    rsi = np.where(losses.to_numpy() == 0, np.where(gains.to_numpy() > 0, 100.0, 50.0), ratio)

    efficiency = (c - c.shift(14)).abs() / np.maximum(c.diff().abs().rolling(14).sum(), atr)

    donchian_upper = h.rolling(20).max().shift(1)
    donchian_lower = l.rolling(20).min().shift(1)

    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    macd_signal = macd.ewm(span=9, adjust=False).mean()
    roc = c / c.shift(5) - 1.0

    bar_range = h - l
    prior_range_mean = bar_range.rolling(14).mean().shift(1)
    expansion = (bar_range > 1.5 * prior_range_mean).to_numpy()
    close_position = ((c - l) / bar_range).to_numpy()

    sweep_low = ((l < donchian_lower) & (c > donchian_lower)
                 & ((np.minimum(o, c) - l) > 0.35 * atr)).to_numpy()
    sweep_high = ((h > donchian_upper) & (c < donchian_upper)
                  & ((h - np.maximum(o, c)) > 0.35 * atr)).to_numpy()

    trend_regime = np.isin(regime, ["trend", "transition"])
    in_trend = regime == "trend"
    in_range = regime == "range"
    in_range_or_transition = np.isin(regime, ["range", "transition"])

    sides: dict[str, np.ndarray] = {}

    fire = in_trend & (efficiency.to_numpy() >= 0.35)
    side = np.where((ema20 > ema50) & (c > ema20), BUY, np.where((ema20 < ema50) & (c < ema20), SELL, WAIT))
    sides["ema_directional_efficiency_trend"] = np.where(fire, side, WAIT)

    side = np.where(c > donchian_upper + 0.05 * atr, BUY,
                    np.where(c < donchian_lower - 0.05 * atr, SELL, WAIT))
    sides["donchian_atr_breakout"] = np.where(trend_regime, side, WAIT)

    side = np.where((c < bb_lower) & (rsi < 32), BUY, np.where((c > bb_upper) & (rsi > 68), SELL, WAIT))
    sides["bollinger_rsi_mean_reversion"] = np.where(in_range, side, WAIT)

    side = np.where((macd > macd_signal) & (roc > 0), BUY,
                    np.where((macd < macd_signal) & (roc < 0), SELL, WAIT))
    sides["macd_roc_momentum"] = np.where(trend_regime, side, WAIT)

    side = np.where(close_position >= 0.7, BUY, np.where(close_position <= 0.3, SELL, WAIT))
    sides["volatility_expansion"] = np.where(expansion & (atr_pct.to_numpy() <= 0.02), side, WAIT)

    side = np.where(sweep_low, BUY, np.where(sweep_high, SELL, WAIT))
    sides["liquidity_sweep_reversal"] = np.where(in_range_or_transition, side, WAIT)

    # Apply the frozen configuration exactly as backend/strategy_engine.py does: a rule that
    # is disabled, not applicable to this market / regime / timeframe, or below its minimum
    # strength emits WAIT regardless of what its own condition said.
    settings = config["strategies"]
    out = {}
    for key in STRATEGIES:
        rule = settings.get(key, {})
        enabled = bool(rule.get("enabled", True))
        applicable = (market in rule.get("markets", [market])
                      and timeframe in rule.get("timeframes", [timeframe])
                      and STRENGTH[key] >= int(rule.get("minimum_strength", 1)))
        allowed_regime = np.isin(regime, list(rule.get("regimes", list(regime))))
        codes = sides[key].astype(np.int8)
        if not enabled or not applicable or float(rule.get("weight", 1.0)) <= 0:
            codes = np.zeros(n, dtype=np.int8)
        else:
            codes = np.where(allowed_regime, codes, WAIT).astype(np.int8)
        out[key] = codes
    out["__regime__"] = regime
    return out
