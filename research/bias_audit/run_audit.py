"""Run the bias audit end to end on real bars and write the numbers out.

    python research/bias_audit/run_audit.py --fx-dir /tmp/data --crypto-dir /tmp/data \
        --out /tmp/bias_audit.json --markdown /tmp/bias_audit.md

What it reads: Yahoo 1h JSON for the FX pairs, Binance 1m CSVs for the crypto
symbols (aggregated here into 5m, 15m and 1h). What it writes: a JSON document
with every number, and a Markdown summary that quotes the same numbers.

Nothing here touches a broker, an order, or the strategy configuration. The six
families are evaluated exactly as the runtime evaluates them, with one exception
that is stated in the output: on crypto bars the default configuration's market
list (forex, metals) is widened to include crypto, because otherwise every rule
is inapplicable and nothing fires. No threshold, weight or rule changes.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from research.bias_audit import alpha158, lookahead, montecarlo, ohlc  # noqa: E402

FX_COST_BPS = (0.0, 5.0, 10.0)
CRYPTO_COST_BPS = (0.0, 5.0, 10.0)


def _crypto_config():
    """The default strategy configuration with crypto added to each market list."""
    strategies = {}
    for key in ("ema_directional_efficiency_trend", "donchian_atr_breakout",
                "bollinger_rsi_mean_reversion", "macd_roc_momentum",
                "volatility_expansion", "liquidity_sweep_reversal"):
        strategies[key] = {"enabled": True, "weight": 1.0,
                           "markets": ["forex", "metals", "crypto"],
                           "regimes": ["trend", "range"],
                           "timeframes": ["1m", "5m", "15m", "1h"],
                           "minimum_strength": 1}
    return {"global": {"minimum_agreement": 0.67, "minimum_weighted_score": 3.0},
            "strategies": strategies}


def _indices(count, every=40):
    return list(range(120, count, every))


def _audit_frame(rows, timeframe, market, cost_bps, config, draws):
    out = {}
    indices = _indices(len(rows))
    out["window_length_invariance"] = lookahead.window_length_invariance(
        rows, indices, timeframe, market, config=config)
    out["report_field_drift"] = lookahead.report_field_drift(rows, indices, timeframe, market, config=config)
    out["repaint"] = lookahead.repaint_check(rows, indices[:60], horizon=200)
    series = lookahead.trade_series(rows, timeframe, market, cost_bps=cost_bps[0],
                                    config=config)
    out["trade_counts"] = {key: len(value) for key, value in series["trades"].items()}
    cost_table = {}
    for cost in cost_bps[:1] + cost_bps[-1:]:
        trades = lookahead.trade_series(rows, timeframe, market, cost_bps=cost,
                                        config=config)["trades"]
        cost_table[str(cost)] = {
            key: {"trades": len(value),
                  "mean_bps": round(sum(value) / len(value), 4) if value else None}
            for key, value in trades.items()}
    out["cost_table"] = cost_table
    primary = lookahead.trade_series(rows, timeframe, market,
                                     cost_bps=cost_bps[-1], config=config)["trades"]
    gross = lookahead.trade_series(rows, timeframe, market,
                                   cost_bps=0.0, config=config)["trades"]
    out["monte_carlo"] = {
        key: montecarlo.summarise(value, draws=draws, block=20)
        for key, value in primary.items() if len(value) >= 30}
    out["monte_carlo_gross"] = {
        key: montecarlo.summarise(value, draws=draws, block=20)
        for key, value in gross.items() if len(value) >= 30}
    out["leak_value"] = lookahead.leak_value(rows, timeframe, market,
                                             cost_bps=cost_bps[-1], config=config)
    return out


def _fx_section(directory, draws):
    section = {}
    for symbol in ("EURUSD", "GBPUSD", "USDJPY"):
        path = os.path.join(directory, symbol + ".json")
        if not os.path.exists(path):
            continue
        bars = ohlc.read_yahoo_json(path)
        rows = bars[-2000:]
        section[symbol] = {
            "bars_available": len(bars),
            "bars_used": len(rows),
            "first_bar": rows[0]["timestamp"],
            "last_bar": rows[-1]["timestamp"],
            "timeframe": "1h",
            "market": "forex",
            **_audit_frame(rows, "1h", "forex", FX_COST_BPS, None, draws),
        }
    return section


def _crypto_section(directory, draws, symbols=("BTCUSDT", "ETHUSDT"),
                    frames_to_run=("5m", "15m", "1h")):
    section = {}
    config = _crypto_config()
    for symbol in symbols:
        bars = ohlc.load_symbol(directory, symbol)
        if not bars:
            continue
        frames = {}
        for name, seconds in [("5m", 300), ("15m", 900), ("1h", 3600)]:
            if name not in frames_to_run:
                continue
            frame_bars, dropped = ohlc.resample_to(bars, seconds)
            rows = frame_bars[-2000:]
            frames[name] = {
                "bars_available": len(frame_bars),
                "dropped_incomplete_buckets": dropped,
                "bars_used": len(rows),
                "config_note": "market list widened to include crypto; rules unchanged",
                **_audit_frame(rows, name, "crypto", CRYPTO_COST_BPS, config, draws),
            }
        if "5m" in frames_to_run:
            frames["forming_bar_5m"] = lookahead.forming_bar_check(
                bars, 300, "5m", "crypto", buckets=150, config=config)
        section[symbol] = frames
    return section


def _control_section(rows):
    indices = _indices(len(rows), 60)
    return {
        "leaking_model": lookahead.prefix_invariance(lookahead.leaking_model, rows, indices),
        "causal_model": lookahead.prefix_invariance(lookahead.causal_model, rows, indices),
        "repaint_control": lookahead.prefix_invariance(lookahead.repaint_control, rows, indices),
    }


def _alpha_section(directory, symbol="BTCUSDT"):
    bars = ohlc.load_symbol(directory, symbol)
    if not bars:
        return None
    frame_bars, _dropped = ohlc.resample_to(bars, 300)
    rows = frame_bars[-12000:]
    indices = list(range(400, len(rows), 400))
    start = time.time()
    causality = alpha158.causality_check(rows, indices)
    information = alpha158.information_test(rows)
    top = [item["factor"] for item in information["best_single_factors"][:5]]
    economics = alpha158.decile_spread(rows, top)
    return {"symbol": symbol, "timeframe": "5m", "bars_used": len(rows),
            "causality": causality, "information": information,
            "decile_spread": economics,
            "seconds": round(time.time() - start, 1)}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--fx-dir", default="/tmp/data")
    parser.add_argument("--crypto-dir", default="/tmp/data")
    parser.add_argument("--out", default="/tmp/bias_audit.json")
    parser.add_argument("--markdown", default="/tmp/bias_audit.md")
    parser.add_argument("--draws", type=int, default=3000)
    parser.add_argument("--skip-crypto", action="store_true")
    parser.add_argument("--skip-alpha", action="store_true")
    parser.add_argument("--crypto-symbols", default="BTCUSDT,ETHUSDT")
    parser.add_argument("--frames", default="5m,15m,1h")
    parser.add_argument("--only", default="",
                        help="fx, crypto, alpha or controls; empty runs everything")
    args = parser.parse_args(argv)

    report = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "engine": "backend/strategy_engine.evaluate_strategies (production)",
              "timing": "decision from rows[:i]; entry at bar i open; exit at bar i close",
              "costs": {"fx_round_trip_bps": FX_COST_BPS,
                        "crypto_round_trip_bps": CRYPTO_COST_BPS,
                        "note": "caller-supplied round-trip cost, not a broker fill"}}
    started = time.time()
    only = {part.strip() for part in args.only.split(",") if part.strip()}

    def wanted(name):
        return not only or name in only

    if wanted("fx"):
        report["fx"] = _fx_section(args.fx_dir, args.draws)
    if wanted("controls"):
        fx_rows = ohlc.read_yahoo_json(os.path.join(args.fx_dir, "EURUSD.json"))[-2000:]
        report["controls"] = _control_section(fx_rows)
    if wanted("crypto") and not args.skip_crypto:
        report["crypto"] = _crypto_section(
            args.crypto_dir, args.draws,
            symbols=tuple(part for part in args.crypto_symbols.split(",") if part),
            frames_to_run=tuple(part for part in args.frames.split(",") if part))
    if wanted("alpha") and not args.skip_alpha:
        report["alpha158"] = _alpha_section(args.crypto_dir)
    report["seconds"] = round(time.time() - started, 1)

    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    with open(args.markdown, "w", encoding="utf-8") as handle:
        handle.write(_markdown(report))
    print(json.dumps({"out": args.out, "markdown": args.markdown,
                      "seconds": report["seconds"]}, indent=2))


def _markdown(report):
    lines = ["# Bias audit numbers", "",
             "Generated %s by `research/bias_audit/run_audit.py`." % report["generated_at"], ""]
    for symbol, block in report.get("fx", {}).items():
        lines.append("## %s 1h (%d bars)" % (symbol, block["bars_used"]))
        lines.append("- window-length mismatches: %d of %d"
                     % (block["window_length_invariance"]["mismatch_count"],
                        block["window_length_invariance"]["checked"]))
        lines.append("- repainted indicators: %s" % block["repaint"]["repainted_indicators"])
        lines.append("- worst report drift across window lengths: %s"
                     % block["report_field_drift"]["worst_absolute_drift"])
        for cost, table in block["cost_table"].items():
            consensus = table.get("consensus", {})
            lines.append("- cost %s bps: consensus %s trades, mean %s bps"
                         % (cost, consensus.get("trades"), consensus.get("mean_bps")))
        mc = block["monte_carlo"].get("consensus")
        if mc:
            lines.append("- Monte Carlo consensus: %s (%s trades, mean %s bps, p=%s)"
                         % (mc["verdict"], mc["trades"], mc["mean_bps"],
                            mc["sign_flip"]["p_value_two_sided"]))
        gross_mc = block["monte_carlo_gross"].get("consensus")
        if gross_mc:
            lines.append("- Monte Carlo consensus before cost: %s (mean %s bps, p=%s)"
                         % (gross_mc["verdict"], gross_mc["mean_bps"],
                            gross_mc["sign_flip"]["p_value_two_sided"]))
        lines.append("- one-bar hindsight value: %s bps"
                     % block["leak_value"]["hindsight_gain_bps"])
        lines.append("")
    for symbol, frames in report.get("crypto", {}).items():
        for frame, block in frames.items():
            if frame == "forming_bar_5m":
                lines.append("## %s forming-bar check" % symbol)
                for fraction, result in block["by_fraction"].items():
                    lines.append("- %s of the bar: %s of %s decisions flipped (rate %s)"
                                 % (fraction, result["flips"], result["compared"],
                                    result["flip_rate"]))
                lines.append("")
                continue
            lines.append("## %s %s (%d bars)" % (symbol, frame, block["bars_used"]))
            lines.append("- window-length mismatches: %d of %d"
                         % (block["window_length_invariance"]["mismatch_count"],
                            block["window_length_invariance"]["checked"]))
            lines.append("- repainted indicators: %s" % block["repaint"]["repainted_indicators"])
            mc = block["monte_carlo"].get("consensus")
            if mc:
                lines.append("- Monte Carlo consensus: %s (%s trades, mean %s bps, p=%s)"
                             % (mc["verdict"], mc["trades"], mc["mean_bps"],
                                mc["sign_flip"]["p_value_two_sided"]))
            lines.append("")
    controls = report.get("controls", {})
    lines.append("## Controls")
    for name, result in controls.items():
        lines.append("- %s: %d of %d bars changed" % (name, result["mismatch_count"],
                                                      result["checked"]))
    alpha = report.get("alpha158")
    if alpha:
        lines.append("")
        lines.append("## Alpha158 on %s %s (%d bars)" % (alpha["symbol"], alpha["timeframe"],
                                                        alpha["bars_used"]))
        lines.append("- factors computed: %d; causality passed: %s"
                     % (alpha["causality"]["factors"], alpha["causality"]["passed"]))
        information = alpha["information"]
        lines.append("- baseline OOS IC: %s" % information["baseline"])
        lines.append("- with factors OOS IC: %s" % information["with_factors"])
        lines.append("- factors clearing the multiple-testing threshold: %d of %d"
                     % (information["factors_clearing_threshold"], information["factors"]))
        for name, stats in alpha["decile_spread"].items():
            lines.append("- %s top-minus-bottom decile: %s bps per bar (t=%s, %s of %s folds)"
                         % (name, stats["spread_bps"], stats["t_stat"],
                            stats["folds_positive"], stats["folds"]))
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
