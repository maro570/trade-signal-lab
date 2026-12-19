# Pre-registration: three-arm news experiment

Committed before any measurement. Written on the owner's instruction: the pass and fail
conditions are fixed here first, so they cannot move after the numbers are in.

## Question

Does scheduled macroeconomic information, read by a model, add anything to a price-only rule
system that a free calendar filter does not already add?

## The three arms

| Arm | What it is | What it costs |
| --- | --- | --- |
| A | The rules alone, all parameters frozen in `config.json` | nothing |
| B | The same rules, minus any entry inside a fixed window around a high-importance release | nothing |
| C | The same rules, the same release data, plus a model that argues both sides of each trade before it is taken | model calls only, ceiling 9 USD |

Running B is the point of the design: a model compared only against A would be credited for
work a free calendar filter already did.

## Fixed before the run

* **Universe**: EURUSD, GBPUSD, USDJPY, AUDUSD, 1h bars, 2021-01-01 to 2025-12-31 UTC.
* **Rules**: the project's own six strategy families, called as the live engine calls them
  (`backend/strategy_engine.py`), on a trailing 200-bar window of completed bars.
* **Trade mechanics**: entry at the open of the bar after the signal bar; stop at 1.5 x
  ATR(14); target at 1.5 x ATR x 4/3 (1.333R); maximum holding 72 bars; one position per
  symbol at a time; a bar that touches both stop and target is scored as the stop.
* **Costs**: the full spread is paid once per round trip, as price: EURUSD 0.00012,
  GBPUSD 0.00014, USDJPY 0.014, AUDUSD 0.00014. These are declared assumptions, not
  broker-observed fills, and every result is reported in R net of them.
* **Events**: high-importance releases for USD, EUR, GBP, JPY and AUD only.
  Blackout window: 30 minutes before to 30 minutes after the scheduled release.
  The model sees releases within 60 minutes of entry, at most three.
* **Model**: two calls per decision, one bull case and one bear case, temperature 0, each
  scoring its side 0-100. A trade is taken only when the rule's own side scores at least 10
  points above the other side and at least 55.
* **Model information boundary**: the model sees only releases already published at or
  before the entry time, within the previous 60 minutes, at most three of them; the rule's
  direction, its score, the regime, and the trade's entry, stop and target. It sees no price
  series, no outcome, no later release, and has no tool or internet access. A release
  scheduled for later in the hour is not shown, because its actual is not known yet.
* **Where the model acts**: only on trades that have at least one release already published
  inside the 60-minute window. A trade with no such release passes unchanged and costs no
  call, so arm C differs from arm A only where there is news to read.
* **Repeatability check**: 20 decisions are judged twice and the agreement rate is reported
  as a limitation of the model arm. It is a secondary number and does not change the pass
  conditions.
* **Statistic**: mean R per trade for each arm; differences C-A and C-B with a 95% interval
  from a cluster bootstrap over calendar weeks, 10,000 resamples, seed 20261219.
* **1R**: 1.5 x ATR(14) of the signal bar, in price. A trade's result is
  (exit - entry) / 1R for a long (sign flipped for a short), where entry and exit each carry
  half the spread against the trade. No commission, swap or financing is modelled, and the
  memo says so.
* **Time**: release times are used exactly as the source publishes them, in UTC. No local
  timezone or DST conversion is applied, so a DST change cannot move a window. When several
  releases fall in one window, every one of them blocks the entry.
* **Execution details**: a bar that touches both stop and target is scored as the stop. A bar
  that opens beyond the stop is a gap and fills at the open, recorded as `gap_stop`.
* **Multiple comparisons**: two comparisons are made and both must pass. No further
  correction is applied; the report states this rather than implying a single test.

## Pass and fail, fixed in advance

**Pass** requires both:

1. C beats A by at least 0.05R, with the 95% interval on the difference excluding zero; and
2. C beats B by at least 0.02R, with the 95% interval on the difference excluding zero.

Everything else is a fail, and the shape of the failure is reported rather than argued away:

* **B beats A but C does not beat B**: the free calendar filter did the work and the model is
  unnecessary. That is the result, not a failed experiment.
* **C beats B but not A**: the model adds something over the filter but not over the rules;
  reported as a partial.
* **A is negative and C is less negative**: reported as a reduction in loss, never as a pass.

## Data source, and the declared deviation

The brief named FXMacroData's `event-history` endpoint, which carries actual, previous, the
forecast held at the time, the surprise and the measured post-release move. Live check on
2026-12-19: `GET https://api.fxmacrodata.com/v1/event-history/usd/inflation?limit=2` returns
HTTP 401 `api_key_required`. The free surface covers only the last 90 days of USD
announcements with no forecast values, so the surprise column cannot be built from it.

**Deviation**: the release data comes from TradingView's public economic-calendar endpoint
(`https://economic-calendar.tradingview.com/events`), which carries actual, forecast,
previous, currency and importance, needs no key, and serves history back to at least 2015.

What that source does not give, stated here so it cannot be used later to explain a result:

* no point-in-time vintage stamp: the forecast is the figure the source records for that
  release, and we cannot independently prove it was not revised afterwards;
* no measured post-release price move: "surprise" is actual minus forecast in the indicator's
  own units, not a normalised price reaction;
* partial forecast coverage, concentrated in high-importance releases.

**Exclusions**, applied before any trade is generated, each counted and reported:

* releases with no exact timestamp, no forecast, or no actual are dropped;
* releases below high importance are dropped;
* if the share of kept events where forecast equals actual exactly exceeds 20%, the archive
  is treated as reconstructed rather than point-in-time and the run stops without producing
  an arm result. That gate is set here, before the data is inspected.

## What will be reported

The number of events kept and dropped by reason; the exact-match audit; per-arm trade count,
mean R, total R, win rate, profit factor and exit reasons; the cost per R actually paid; the
three pairwise differences with intervals; the model's call count and spend; and the verdict
against the conditions above. The memo goes to the owner in Arabic.

## What would make this result meaningless

Recorded now, so it can be checked later rather than discovered afterwards:

* a lookahead leak in the rule engine, which would invalidate the baseline for all three arms;
* forecasts that were revised after publication, which would hand the model information it
  could not have had;
* too few trades in an arm for the interval to mean anything;
* any change to the parameters above after the first measurement.

## Execution rules

* The measurement refuses to run unless this file is committed in the branch's history and
  the working tree is clean for the code and config it runs.
* `preregistration.json` records the SHA-256 of `config.json` and of the model prompts; a
  mismatch stops the run.
* Nothing here touches the live app, the Exness account, main, or a deployment.
