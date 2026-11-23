"""Transparent, no-lookahead research utilities. No broker execution or account access."""
from typing import Any, Dict, List
from fastapi import HTTPException
import random


def breakeven_fixed_time(payout_rate: float, fee_rate: float = 0.0) -> Dict[str, float]:
    if not 0 < payout_rate <= 5:
        raise HTTPException(422, "payout_rate must be a decimal greater than 0 and at most 5 (e.g. 0.80)")
    if not 0 <= fee_rate < 1:
        raise HTTPException(422, "fee_rate must be between 0 and 1")
    win_net = payout_rate - fee_rate
    loss_abs = 1.0 + fee_rate
    if win_net <= 0:
        raise HTTPException(422, "Fees consume the entire winning payout")
    threshold = loss_abs / (win_net + loss_abs)
    return {
        "payout_rate": payout_rate,
        "fee_rate_of_stake": fee_rate,
        "net_profit_on_win_per_1_stake": win_net,
        "net_loss_on_loss_per_1_stake": loss_abs,
        "break_even_win_rate_pct": round(threshold * 100, 4),
        "interpretation": "Required win rate to break even under these fixed payout/fee assumptions; not a forecast.",
    }


def _evaluate(candles, mode: str, payout_rate: float, stake: float, fee_rate: float, start: int, end: int) -> Dict[str, Any]:
    # A signal at index i uses candles strictly before i; outcome is candle i.
    from main import AnalyzeRequest, analyze
    wins = losses = ties = skipped = 0
    net = gross_win = gross_loss = 0.0
    equity = 1000.0
    peak = equity
    max_dd = 0.0
    trades: List[Dict[str, Any]] = []
    current_loss_streak = 0
    max_loss_streak = 0
    for i in range(max(60, start), end):
        history = candles[:i]
        req = AnalyzeRequest(symbol="BACKTEST", timeframe="1m", mode=mode, candles=history)
        result = analyze(req, source="historical_backtest", live=False)
        direction = result.direction
        if direction == "WAIT":
            skipped += 1
            continue
        previous_close = candles[i - 1].close
        outcome_close = candles[i].close
        if outcome_close == previous_close:
            ties += 1
            pnl = 0.0
            label = "tie"
        else:
            upward = outcome_close > previous_close
            predicted_up = direction in ("CALL", "BUY")
            correct = upward == predicted_up
            if correct:
                wins += 1
                pnl = stake * (payout_rate - fee_rate) if mode == "fixed_time" else 0.0
                label = "win"
                gross_win += max(pnl, 0.0)
            else:
                losses += 1
                pnl = -stake * (1.0 + fee_rate) if mode == "fixed_time" else 0.0
                label = "loss"
                gross_loss += abs(pnl)
        net += pnl
        if label == "loss":
            current_loss_streak += 1
            max_loss_streak = max(max_loss_streak, current_loss_streak)
        elif label in {"win", "tie"}:
            current_loss_streak = 0
        equity += pnl
        peak = max(peak, equity)
        if peak > 0:
            max_dd = max(max_dd, (peak - equity) / peak)
        trades.append({"index": i, "direction": direction, "outcome": label, "score": result.score, "quality": result.quality, "net_pnl": round(pnl, 6)})
    total = wins + losses + ties
    decided = wins + losses
    report: Dict[str, Any] = {
        "signals_taken": total,
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "waits": skipped,
        "win_rate_pct_excluding_ties": round(100 * wins / decided, 3) if decided else None,
        "max_drawdown_pct": round(max_dd * 100, 3),
        "max_consecutive_losses": max_loss_streak,
        "trade_log": trades,
    }
    if mode == "fixed_time":
        report.update({
            "stake_per_trade": stake,
            "payout_rate": payout_rate,
            "fee_rate_of_stake": fee_rate,
            "net_pnl": round(net, 6),
            "gross_profit": round(gross_win, 6),
            "gross_loss": round(gross_loss, 6),
            "profit_factor": round(gross_win / gross_loss, 4) if gross_loss else (None if not gross_win else "infinite"),
            "expectancy_per_decided_trade": round(net / decided, 6) if decided else None,
            "break_even": breakeven_fixed_time(payout_rate, fee_rate),
        })
    else:
        report["note"] = "Forex result reports directional hit rate only; no PnL is claimed because spread, leverage, contract size, swaps and execution model were not supplied."
    return report


def _percentile(sorted_values: List[float], pct: float):
    if not sorted_values:
        return None
    pos = (len(sorted_values) - 1) * pct
    lo = int(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    weight = pos - lo
    return sorted_values[lo] * (1 - weight) + sorted_values[hi] * weight


def monte_carlo_trade_bootstrap(trade_log: List[Dict[str, Any]], simulations: int = 500, seed: int = 20261122) -> Dict[str, Any]:
    """Resample realized holdout trade PnLs with replacement; descriptive stress test, not a forecast."""
    if not 100 <= simulations <= 5000:
        raise HTTPException(422, "monte_carlo_simulations must be between 100 and 5000")
    pnls = [float(t.get("net_pnl", 0.0)) for t in trade_log if t.get("outcome") in {"win", "loss", "tie"}]
    if not pnls:
        return {"simulations": simulations, "available": False, "reason": "No decided holdout trades to resample."}
    rng = random.Random(seed)
    totals: List[float] = []
    drawdowns: List[float] = []
    for _ in range(simulations):
        equity = peak = 1000.0
        max_dd = 0.0
        total = 0.0
        for _ in range(len(pnls)):
            pnl = pnls[rng.randrange(len(pnls))]
            total += pnl
            equity += pnl
            peak = max(peak, equity)
            if peak > 0:
                max_dd = max(max_dd, (peak - equity) / peak)
        totals.append(total)
        drawdowns.append(max_dd * 100)
    totals.sort()
    drawdowns.sort()
    return {
        "available": True,
        "simulations": simulations,
        "resampled_trades_per_path": len(pnls),
        "seed": seed,
        "ending_net_pnl_percentiles": {
            "p05": round(_percentile(totals, 0.05), 6),
            "p50": round(_percentile(totals, 0.50), 6),
            "p95": round(_percentile(totals, 0.95), 6),
        },
        "max_drawdown_pct_percentiles": {
            "p50": round(_percentile(drawdowns, 0.50), 4),
            "p95": round(_percentile(drawdowns, 0.95), 4),
        },
        "probability_of_net_loss_pct": round(100 * sum(x < 0 for x in totals) / simulations, 2),
        "interpretation": "Bootstrap of the supplied holdout outcomes only; assumes trades are exchangeable and does not predict future performance.",
    }


def run_backtest(candles, mode: str, payout_rate: float = 0.80, stake: float = 1.0, fee_rate: float = 0.0, monte_carlo_simulations: int = 500) -> Dict[str, Any]:
    if mode not in {"fixed_time", "forex"}:
        raise HTTPException(422, "mode must be fixed_time or forex")
    if len(candles) < 100:
        raise HTTPException(422, "At least 100 chronological candles are required")
    if len(candles) > 2000:
        raise HTTPException(422, "Maximum 2000 candles per backtest")
    if stake <= 0 or stake > 100000:
        raise HTTPException(422, "stake must be positive and no more than 100000")
    if mode == "fixed_time":
        breakeven_fixed_time(payout_rate, fee_rate)
    if not 100 <= monte_carlo_simulations <= 5000:
        raise HTTPException(422, "monte_carlo_simulations must be between 100 and 5000")
    split = max(80, int(len(candles) * 0.70))
    split = min(split, len(candles) - 1)
    full = _evaluate(candles, mode, payout_rate, stake, fee_rate, 60, len(candles))
    holdout = _evaluate(candles, mode, payout_rate, stake, fee_rate, split, len(candles))

    # Three chronological walk-forward test windows. Each signal still sees only its past prefix.
    test_start = 60
    available = len(candles) - test_start
    fold_count = min(3, available)
    folds = []
    for fold in range(fold_count):
        start = test_start + (available * fold) // fold_count
        end = test_start + (available * (fold + 1)) // fold_count
        if end <= start:
            continue
        result = _evaluate(candles, mode, payout_rate, stake, fee_rate, start, end)
        folds.append({"fold": fold + 1, "start_index": start, "end_index_exclusive": end, "metrics": {k: v for k, v in result.items() if k != "trade_log"}})

    monte_carlo = monte_carlo_trade_bootstrap(holdout.get("trade_log", []), monte_carlo_simulations)
    return {
        "mode": mode,
        "candles": len(candles),
        "method": "expanding-window chronological replay; each signal uses only candles strictly before its outcome candle",
        "in_sample_period": {"start_index": 60, "end_index_exclusive": split},
        "holdout_period": {"start_index": split, "end_index_exclusive": len(candles)},
        "all_periods": full,
        "out_of_sample_holdout": holdout,
        "walk_forward": {"fold_count": len(folds), "folds": folds},
        "monte_carlo_holdout": monte_carlo if mode == "fixed_time" else {"available": False, "reason": "Forex PnL is not modeled without spread, leverage, contract size, swaps and execution assumptions."},
        "limitations": [
            "Historical simulation is not evidence of future profitability.",
            "OHLC-only results omit quote timing, payout changes, spread/slippage, latency and rejected orders.",
            "OTC data must come from the exact platform and asset; third-party candles are not a valid OTC substitute.",
            "Monte Carlo resamples holdout trades and assumes exchangeability; it is not a forecast and cannot correct biased source data.",
            "The holdout is a chronological segment, not a guarantee against overfitting from prior strategy experimentation.",
        ],
        "execution": "paper_only",
    }
