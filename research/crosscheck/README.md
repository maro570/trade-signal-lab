# Independent vectorbt cross-check of the project's backtests

The project's backtests are produced by `backend/historical_validation.py`
(`walk_forward_evaluate`) calling `backend/strategy_engine.py`. Every result the project
rests on, including the held-out failure, comes out of that one code path. This directory
builds a second, independently written backtest path in vectorbt and compares the two
trade by trade.

It is a check on the measurement, not on the strategy. It answers one question: when the
same frozen rules, the same bars and the same cost assumption are run through a different
engine, does the second engine book the same trades? It says nothing about whether the
rules make money.

## What was compared

| | Engine A | Engine B |
|---|---|---|
| code | `backend/historical_validation.py` + `backend/strategy_engine.py` | `rules_vector.py` + `engine_b.py` (vectorbt 1.0.0) |
| rules | six strategies, called per bar with `rows[:i]` | the same six rules transcribed to arrays, no shared code |
| decision | from bars `< i`, taken on bar `i` | signal at bar `i-1`, acted on at bar `i` |
| fills | entry bar `i` open, exit bar `i` close | same, represented as two ticks per bar |
| cost | fixed round-trip bps subtracted per trade | the same bps split over two percentage fills |

Inputs are frozen before either engine runs: `frozen_config.json` (the six strategy
settings as numbers), `frozen_costs.json` (per-instrument round-trip bps), and six hourly
OHLC files prepared once by `prepare_data.py` and hashed in `data_manifest.json`. Both
engines read the same files and record the SHA-256 they read.

Universe: 2,000 hourly bars per instrument, 60/40 chronological split, 800 out-of-sample
bars each; EURUSD, GBPUSD, USDJPY (forex), XAUUSD (metals), BTCUSD, ETHUSD (crypto).

## Result

`results/comparison.json` and `results/comparison.md` hold the full staged comparison.

| stage | what it checks | result |
|---|---|---|
| 1 inputs | same data and config bytes in both engines | identical |
| 2 signals | every strategy, every out-of-sample bar | 28,800 comparisons, 0 mismatches |
| 3 execution | trade keys, direction, entry/exit price | 5,367 trades each, 0 key differences, 0 direction differences, max relative price difference 2.1e-16 |
| 4 gross | gross bps per trade | max absolute difference 4.4e-12 bps |
| 5 cost | net bps per trade under each engine's own cost rule | fixed-bps rule: max difference 4.4e-12 bps; vectorbt percentage fees: mean gap 1.2e-05 bps, max 0.378 bps |
| 6 aggregates | expectancy, win rate, profit factor, drawdown | identical to floating point |

Pooled at the frozen costs: 5,367 trades, mean net -5.2597 bps per trade in both engines,
paired difference 0.0 bps (95% CI [-0.0, 0.0]). `results/prefix_invariance.json`: 2,700
causality checks (three mutations of every bar from the decision bar onward, 25 sampled
bars per instrument), 0 decision changes.

## What the check can and cannot prove

Can prove: engine B, written independently, books the same trades at the same times at the
same prices with the same gross returns from the same inputs. Engine A's measurement is
what it claims to be.

Cannot prove: that the rules are free of lookahead beyond the prefix-invariance test on
engine B (engine A is causal by construction because it is called with `rows[:i]`, but
both engines share the same open-to-close convention); that the rules have any edge;
that costs, spreads, slippage or fills resemble a broker. A perfect match between two
engines says the two implementations agree, not that the strategy works.

## Deliberately not reproduced

* **Limit orders.** vectorbt's free edition does not model limit-order fills, and the
  frozen rules only ever issue market decisions, so nothing depended on them.
* **Leverage and position sizing.** The frozen rules produce a return in bps per trade
  with no size and no leverage; adding either would be a new rule, not a reproduction.
* **Per-trade R.** R needs a stop distance and a risk unit. The frozen rules define
  neither, so the comparison unit is net bps per trade. Reporting R here would have meant
  inventing a risk unit and silently changing the rule set.
* **The three-stage parameter optimizer** (`research/strategy_parameter_optimizer.py`).
  Its search tunes thresholds on validation data; re-running it in vectorbt would rerun a
  search, not reproduce a fixed set of trades. The frozen configuration is the output of
  that search, not the search itself.
* **Intrabar stop and target simulation.** `walk_forward_evaluate` documents that it has
  none, and an hourly bar cannot resolve it. The two-tick construction reproduces the
  open-to-close accounting, not intrabar fills.
* **The eight-engine forecast path.** Those are models, not rules, and vectorbt has no
  part to play in them.

## Rerun

```
python3 prepare_data.py                       # writes data/ and data_manifest.json
python3 engine_a.py --symbol EURUSD --market forex --cost-bps 1.2 --out results/engine_a_EURUSD.json
python3 engine_b.py --symbol EURUSD --market forex --cost-levels 0,1.2,5 --out results/engine_b_EURUSD.json
python3 compare.py                            # writes results/comparison.json and .md
python3 prefix_invariance.py                  # writes results/prefix_invariance.json
```

Data files are not committed; `prepare_data.py` refetches them and `data_manifest.json`
records the SHA-256 of the bytes the reported run used. A refetch on a later date will
slide the 730-day window and produce different bars, so the hashes are the record of which
data the numbers above belong to.
