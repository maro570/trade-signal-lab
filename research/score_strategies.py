"""Score the six strategy families per cell: hit rate, break-even, average R, net.

The engine was scored against (1+c)/2 because its outcomes were treated as symmetric.
Strategy outcomes are not symmetric - a 1.5-ATR stop with no target produces many small
losses and fewer large wins - so the break-even here is (L + c) / (W + L), using that
cell's own measured average win and loss in R, and the hit rate is tested against it with
a one-sided exact binomial test.

The mean net R is reported with its standard error and a t statistic, because a positive
average over 20 trades is not evidence and the table should not let it look like any.

    export TSL_BT_DIR=/path/to/data
    python research/score_strategies.py EURUSD:M5:5m XAUUSD:H1:1h
"""
import json
import math
import os
import sys

DATA_DIR = os.getenv("TSL_BT_DIR", "/tmp/tsl")
FAMILIES = ("ema_directional_efficiency_trend", "donchian_atr_breakout",
            "bollinger_rsi_mean_reversion", "macd_roc_momentum",
            "volatility_expansion", "liquidity_sweep_reversal", "CONSENSUS")


def binomial_tail(hits: int, samples: int, probability: float) -> float:
    """P(X >= hits) for X ~ Binomial(samples, probability), one-sided, exact."""
    if samples <= 0 or hits <= 0:
        return 1.0
    if hits > samples:
        return 0.0
    if probability <= 0.0:
        return 0.0
    if probability >= 1.0:
        return 1.0
    log_p, log_q = math.log(probability), math.log1p(-probability)
    log_n = math.lgamma(samples + 1)
    total = 0.0
    for successes in range(hits, samples + 1):
        total += math.exp(log_n - math.lgamma(successes + 1) - math.lgamma(samples - successes + 1)
                          + successes * log_p + (samples - successes) * log_q)
    return min(1.0, total)


def score_cell(instrument: str, exness_tf: str, frame: str, costs: dict) -> dict:
    rows = [json.loads(line) for line in
            open(os.path.join(DATA_DIR, f"st_{instrument}_{exness_tf}.jsonl"), encoding="utf-8")]
    cost = costs[f"{instrument}|{frame}"]["median_cost_per_r"]
    out = {}
    for name in FAMILIES:
        nets, wins, losses = [], [], []
        for row in rows:
            side = row["consensus"] if name == "CONSENSUS" else row["signals"].get(name, "WAIT")
            if side not in ("BUY", "SELL"):
                continue
            stop = 1.5 * row["atr"]
            if not stop or stop <= 0:
                continue
            direction = 1 if side == "BUY" else -1
            move = row["realised"] - row["entry"]
            if move == 0:
                continue
            r_multiple = (move / stop) * direction
            nets.append(r_multiple - cost)
            (wins if r_multiple > 0 else losses).append(abs(r_multiple))
        samples = len(nets)
        if samples == 0:
            out[name] = {"cell": f"{instrument} {frame}", "n": 0, "trades": "none"}
            continue
        wins_n, losses_n = len(wins), len(losses)
        avg_win = sum(wins) / wins_n if wins_n else 0.0
        avg_loss = sum(losses) / losses_n if losses_n else 0.0
        break_even = ((avg_loss + cost) / (avg_win + avg_loss)) if (wins_n and losses_n) else None
        mean_net = sum(nets) / samples
        variance = sum((value - mean_net) ** 2 for value in nets) / (samples - 1) if samples > 1 else 0.0
        stderr = math.sqrt(variance / samples) if samples > 1 else None
        out[name] = {
            "cell": f"{instrument} {frame}", "n": samples,
            "wins": wins_n, "losses": losses_n,
            "hit_rate_pct": round(100 * wins_n / samples, 2),
            "avg_win_r": round(avg_win, 3), "avg_loss_r": round(avg_loss, 3),
            "break_even_pct": round(100 * break_even, 2) if break_even else None,
            "avg_gross_r": round(mean_net + cost, 4),
            "avg_net_r": round(mean_net, 4),
            "net_r_stderr": round(stderr, 4) if stderr else None,
            "t_stat": round(mean_net / stderr, 2) if stderr else None,
            "p_vs_break_even": (round(binomial_tail(wins_n, samples, break_even), 4)
                                if break_even else None),
            "p_vs_coinflip": round(binomial_tail(wins_n, samples, 0.5), 4),
        }
    return out


def main(argv: list[str]) -> int:
    costs = json.load(open(os.path.join(DATA_DIR, "costs.json"), encoding="utf-8"))
    results = {}
    for argument in argv[1:]:
        instrument, exness_tf, frame = argument.split(":")
        results[f"{instrument} {frame}"] = score_cell(instrument, exness_tf, frame, costs)
    json.dump(results, open(os.path.join(DATA_DIR, "strategy_scores.json"), "w", encoding="utf-8"),
              indent=1)
    for cell, by_strategy in results.items():
        for name, row in by_strategy.items():
            print(json.dumps({"strategy": name, **row}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
