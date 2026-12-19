# ChatGPT consult, 19 December 2026

Asked in Marwan's own signed-in ChatGPT session (account shown on the page: "Maro Ahmed",
Free plan), conversation URL:

https://chatgpt.com/c/6b25dedb-b200-83e8-9e32-f0126c957722

The question, as typed into the composer:

> I am auditing a backtest of a rule-based OHLC strategy (six strategy families, 1-minute to
> 1-hour bars, single-bar open-to-close holding period, no stop/target). Two questions, answer
> concretely and technically:
> 1. What is the correct way to test a backtest for lookahead bias? Name the concrete tests you
>    would run on a rule-based strategy whose signals are computed from past bars only, and say
>    what each test can and cannot catch.
> 2. What would a Monte Carlo test tell you that a single backtest cannot?

The answer below is the page's text, verbatim, from "You said:" to the end of the answer. The
page renders mathematical notation as separate lines and glyphs, so a formula appears across
several lines rather than as one expression; that formatting is left as it was returned. The
advertisement block and the site chrome after the answer are removed.

---

You said:
I am auditing a backtest of a rule-based OHLC strategy (six strategy families, 1-minute to 1-hour bars, single-bar open-to-close holding period, no stop/target). Two questions, answer concretely and technically:
1. What is the correct way to test a backtest for lookahead bias? Name the concrete tests you would run on a rule-based strategy whose signals are computed from past bars only, and say what each test can and cannot catch.
2. What would a Monte Carlo test tell you that a single backtest cannot?
ChatGPT said:

The key distinction is that a strategy using only past bars does not automatically mean its backtest is free of lookahead bias. Lookahead can enter through signal construction, indicator calculations, execution pricing, data alignment, preprocessing, and even the way trades are selected.

For your specific setup—six rule-based strategy families, OHLC bars from 1-minute to 1-hour, entry at the bar open and exit at the same bar close—I would run the following tests.

1. Testing for lookahead bias
A. Concrete tests
Test 1: Prefix invariance (most important)

This is the strongest basic test for your architecture.

For each bar 
𝑡
t:

Run the strategy on the complete dataset.

Record its signal at 
𝑡
t.

Run the same strategy again using only the dataset available through 
𝑡
−
1
t−1.

Compare the signals.

Formally:

𝑆
𝑡
(
𝐷
0
:
𝑇
)
=
𝑆
𝑡
(
𝐷
0
:
𝑡
−
1
)
S
t
	​

(D
0:T
	​

)=S
t
	​

(D
0:t−1
	​

)

Here, the signal at 
𝑡
t must be identical regardless of whether future bars exist in memory.

If the signal changes, future information has entered the calculation.

Catches:

Indicators calculated using future observations.

Centered rolling windows.

Incorrect indexing.

Accidental access to future candles.

Some forms of full-dataset normalization.

Cannot catch:

Incorrect execution assumptions.

A signal that is consistently delayed or incorrectly timestamped.

Biases that exist identically in both implementations.

Important: If the signal is generated after candle 
𝑡
−
1
t−1 closes, execution at candle 
𝑡
t's open is temporally valid.

Test 2: Future-data perturbation

Take a dataset and generate a baseline set of signals.

Then deliberately modify all OHLC values after timestamp 
𝑡
t, using several perturbations:

Multiply future prices by 1.5.

Reverse future candle ordering.

Replace future candles with random OHLC values.

Remove future candles entirely.

Recalculate signals through 
𝑡
t.

The results must remain identical.

𝑆
0
:
𝑡
(
𝐷
)
=
𝑆
0
:
𝑡
(
𝐷
′
)
S
0:t
	​

(D)=S
0:t
	​

(D
′
)

where 
𝐷
D and 
𝐷
′
D
′
 differ only after 
𝑡
t.

Catches:

Future-dependent calculations.

Global preprocessing.

Accidental full-array access.

Future-dependent indicators and filters.

Cannot catch:

Incorrect timestamp semantics shared by both calculations.

Execution prices that are unrealistic but independent of future data.

Test 3: Indicator-level causality audit

Audit every indicator used by all six strategy families.

For each indicator 
𝐼
I, verify:

𝐼
𝑡
=
𝑓
(
𝑂
𝐻
𝐿
𝐶
0
,
…
,
𝑂
𝐻
𝐿
𝐶
𝑡
)
I
t
	​

=f(OHLC
0
	​

,…,OHLC
t
	​

)

or, if signals are generated before candle 
𝑡
t closes:

𝐼
𝑡
=
𝑓
(
𝑂
𝐻
𝐿
𝐶
0
,
…
,
𝑂
𝐻
𝐿
𝐶
𝑡
−
1
)
I
t
	​

=f(OHLC
0
	​

,…,OHLC
t−1
	​

)

Check particularly:

Component

	

Potential problem




Moving averages

	

Centered windows




Bollinger Bands

	

Centered rolling statistics




RSI

	

Incorrect initialization or future-dependent smoothing




MACD

	

Full-series or incorrectly aligned calculations




ATR

	

Current candle used before it closes




Donchian channels

	

Current candle included when testing a breakout against previous highs/lows




Swing highs/lows

	

Pivot confirmation requiring future candles




Normalization

	

Mean/std calculated over the complete dataset

Catches: Explicitly noncausal indicator construction and incorrect indexing.

Cannot catch: Errors in the execution engine or other components outside the indicator calculations.

Test 4: Timestamp and execution audit

This is particularly important for your single-bar holding period.

Your execution model is:

Signal calculated using completed historical information.

Entry at bar 
𝑡
t's open.

Exit at bar 
𝑡
t's close.

The timing is valid if the signal is available before that open.

But check these cases:

A signal uses the closing price of bar 
𝑡
t, yet enters at the opening price of bar 
𝑡
t. This is lookahead.

A signal uses bar 
𝑡
−
1
t−1's close and enters at bar 
𝑡
t's open. This is valid.

A signal uses bar 
𝑡
t's high or low before the bar closes. This is lookahead.

A higher-timeframe indicator uses an unfinished 1-hour candle to generate a 5-minute signal. This is lookahead.

Also audit timezone conversion, candle boundaries, duplicate timestamps, and missing candles.

Catches: Execution timing violations and multi-timeframe alignment errors.

Cannot catch: Statistical overfitting or unrealistic fills that are not directly related to timing.

Test 5: Independent implementation

Implement one or two strategies independently, preferably using a different code path and indicator implementation.

For example:

Original engine: your Python strategy evaluator.

Independent engine: separately implemented indicator calculations and signal generation.

Compare:

Indicator values.

Signal timestamps.

BUY/SELL/WAIT decisions.

Trade entry and exit prices.

Trade returns.

Investigate every disagreement.

Catches: Shared implementation mistakes, indexing errors, and some hidden future dependencies.

Cannot catch: Biases duplicated in both implementations or incorrect assumptions shared by both.

Test 6: Synthetic-data tests

Create artificial OHLC series with known properties:

Constant prices.

Perfectly rising prices.

Perfectly falling prices.

Alternating up/down candles.

Sudden price discontinuities.

Random walks.

Identical repeated candles.

Verify that the strategy produces the expected signals and that its indicators respond only to permitted information.

Catches: Boundary errors, indicator initialization problems, unexpected behavior, and some indexing mistakes.

Cannot catch: Every possible lookahead bug on real historical data.

B. Which tests matter most?

My priority order:

Priority

	

Test

	

Main purpose




1

	

Prefix invariance

	

Directly tests causal signal generation




2

	

Future-data perturbation

	

Detects future-data dependencies




3

	

Timestamp/execution audit

	

Detects impossible execution timing




4

	

Indicator causality audit

	

Finds noncausal calculations




5

	

Independent implementation

	

Detects implementation mistakes




6

	

Synthetic-data tests

	

Tests edge cases and expected behavior

I would require the first four to pass before trusting any reported backtest result.

One additional distinction: passing all these tests establishes that the implementation is causal. It does not establish that the strategy has predictive power.

2. What does Monte Carlo tell you that a single backtest cannot?

A single backtest gives you one realized sequence of trades and one realized equity curve.

Monte Carlo testing asks:

How much could the result change under alternative plausible realizations of the same trading process?

There are several different Monte Carlo approaches. They answer different questions.

A. Trade-order permutation

Take the actual trade returns and randomly shuffle their order thousands of times.

For example, suppose your backtest produced 500 trades.

Generate 10,000 alternative sequences using those same 500 returns in different orders.

Measure:

Final equity.

Maximum drawdown.

Longest losing streak.

Probability of a 20% drawdown.

Probability of ending negative.

Time required to recover from drawdowns.

medium.com

What it tells you:

Whether your strategy's observed risk profile depends heavily on the particular order in which winning and losing trades occurred.

What it cannot tell you:

Whether the trades themselves are profitable in the future. Shuffling preserves the original return distribution and ignores temporal dependence.

B. Bootstrap resampling

Instead of merely shuffling the entire sequence, randomly sample trades with replacement.

For example:

Original: 500 trades.

Simulated sample: 500 trades.

Repeat 10,000 times.

Calculate the distribution of:

Net return.

Average return per trade.

Profit factor.

Maximum drawdown.

Win rate.

This estimates how sensitive the measured performance is to which trades happened to appear in the sample.

Limitation: Ordinary bootstrap assumes observations are sufficiently independent. Financial returns frequently violate this assumption.

C. Block bootstrap

For your strategy, this is particularly important.

Instead of sampling individual trades independently, sample contiguous blocks of observations.

For example, sample blocks of 20 consecutive trades, preserving local sequences of wins, losses, and changing market conditions.

This better preserves:

Short-term dependence.

Volatility clustering.

Losing streaks.

Local market regimes.

You can also bootstrap chronological blocks of OHLC data and rerun the strategy, provided you handle indicator warm-up and block-boundary effects correctly.

Limitation: Block bootstrap cannot guarantee that the resampled market captures genuinely new regimes or structural changes.

D. Execution-cost Monte Carlo

This is especially relevant to your single-bar holding period.

Randomly vary execution assumptions:

Spread.

Slippage.

Entry price.

Exit price.

Rejection or missed-fill probability.

For example, simulate 10,000 possible execution histories with spreads drawn from an empirical distribution conditional on instrument and timeframe.

Calculate the resulting net expectancy and drawdown.

This answers:

Does the strategy remain profitable when execution is less favorable than the particular execution assumptions in the original backtest?

It cannot establish that the simulated spread and slippage distributions accurately represent future execution.

E. Parameter and strategy-selection uncertainty

Suppose you tested:

Six strategy families.

Multiple instruments.

Multiple timeframes.

Several parameter combinations.

The best-performing configuration may simply be the luckiest result among many experiments.

Monte Carlo or related statistical procedures can help estimate how often apparently strong results arise from chance.

For this particular problem, I would also consider:

White's Reality Check.

Hansen's Superior Predictive Ability (SPA) test.

Deflated Sharpe Ratio.

Probability of Backtest Overfitting (PBO).

These address multiple-testing and selection effects that ordinary trade resampling does not solve.

3. What I would actually require for your backtest

Validation

	

Question answered




Prefix invariance

	

Are signals independent of future bars?




Future perturbation

	

Does changing future data change past signals?




Timestamp audit

	

Could the trades actually have been executed?




Independent implementation

	

Does a separate implementation reproduce the results?




Trade permutation

	

How sensitive is drawdown to trade ordering?




IID bootstrap

	

How uncertain is measured performance under independent resampling?




Block bootstrap

	

How sensitive is performance under dependent return sequences?




Cost Monte Carlo

	

Does profitability survive uncertain execution costs?




SPA / Reality Check

	

Is the apparent winner better than chance after testing multiple candidates?

4. The most important distinction

These are three different questions, and they should not be confused:

Lookahead testing: Did the backtest use information that would not have been available at decision time?

Monte Carlo testing: How variable or fragile is the observed performance under alternative plausible samples, sequences, and execution conditions?

Out-of-sample testing: Does the strategy work on genuinely unseen chronological market data?

Passing one does not imply passing the others.

My recommendation: For your architecture, make prefix invariance and future-data perturbation automated regression tests that run against all six strategy families and all supported timeframes. Then use block bootstrap and execution-cost Monte Carlo on the frozen out-of-sample trade sequence.

One final warning: Monte Carlo cannot manufacture an edge. If the underlying strategy has negative expectancy after realistic transaction costs, generating 100,000 simulated equity curves will characterize that weakness more precisely, not turn it into profitability.
