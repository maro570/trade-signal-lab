# Bias audit

Three questions about the OHLC strategy stack, each answered with numbers rather
than an opinion, on bars the caller supplies.

| module | question | what it reports |
|---|---|---|
| `lookahead.py` | is a decision at bar t computed from bars up to t only? | window-length disagreements, repainting, forming-bar flips, the price of one bar of hindsight |
| `montecarlo.py` | what does the trade sequence look like across resamples? | iid and block bootstrap, order permutation, sign-flip p-value, one verdict |
| `alpha158.py` | do the Alpha158 factors carry information the existing indicators do not? | causality check, out-of-sample rank IC with and without, decile spreads in bps |
| `ohlc.py` | bars in, bars out | exchange CSV and Yahoo JSON readers, causal resampling |

## Run it

```bash
# 1m CSVs from data.binance.vision, and Yahoo 1h JSON for the FX pairs
python research/bias_audit/run_audit.py --only fx --fx-dir /tmp/data
python research/bias_audit/run_audit.py --only crypto --crypto-symbols BTCUSDT --frames 5m,1h
python research/bias_audit/run_audit.py --only alpha
```

Each run writes a JSON document and a Markdown summary. The merged result of the
19 December 2026 run is in `results/2026-12-19.json`.

Tests: `python -m pytest -q research/tests/test_bias_audit.py`. They need no data
files and no network, and they run the detectors against models that leak on
purpose, because a lookahead test that cannot fail proves nothing.

## What it deliberately does not do

No broker call, no order, no configuration write, and no change to any strategy,
threshold or engine. `market="crypto"` on the crypto frames only widens the
default configuration's market list so the rules are applicable; every threshold
and weight stays as the runtime has it. The FX bars are Yahoo mid prices, not
Exness bid/ask, so the cost column is a sensitivity table and not a fill
reconciliation.
