# Result: sweep continuation (ICT) - it fails, and by a wide margin

Rule, data, sample bar and pass bar are in `docs/SWEEP_CONTINUATION_PREREGISTRATION.md`,
committed before this ran. The study is `research/sweep_continuation.py`. One pass, 15-minute
bars, 60 days, 16 instruments, all available (nothing excluded).

**2,885 trades, mean net R -0.531, t -7.75** (clustered by entry day), and it is negative in
both halves: -0.614 over the first 34 days and -0.448 over the second 29. The deflated Sharpe
is 0.0 against 985 trials.

| | All | First half | Second half |
| --- | --- | --- | --- |
| Trades | 2,885 | 1,442 | 1,443 |
| Mean net R | **-0.531** | -0.614 | -0.448 |
| Clustered t | **-7.75** | -7.03 | -4.29 |

The sample bar was 200 trades and it produced 2,885, so this is not an underpowered result: it
is a measured failure. Per instrument it is negative almost everywhere; AUDUSD is the one
exception at +0.079R over 128 trades, which is noise at that count.

## Why it fails this way, and the one thing worth noting

The pre-registered rule **fades the sweep**: a sweep of a high that closes back below it is a
short. The SSRN study the review cites found the opposite - sweeps predict **continuation**,
not reversal, in 65 of 66 folds - and a fade of a continuing move is exactly what loses 0.53R a
trade with a t of -7.75. So the measurement is consistent with the paper rather than against
it, and the paper's own direction was not what this test traded.

That is not a rescue. The mirror trade is a different trade with a different stop geometry
(the stop sits at the same wick, so the R distribution is not simply negated), and running it
now, after seeing this number, is exactly the search this project's discipline forbids. If the
continuation direction is to be tested, it is a new pre-registration, one pass, same time box -
and it should be said in advance that its only support is a study whose own result failed the
Deflated Sharpe at any defensible trial count.

## What is closed

The fade, as specified in the review, is closed: it is not a rule this project should trade.
ICT as a family now has our own measurement against it in the same direction as the independent
ones (154 of 154 tests, 128 killzone tests), plus the one published thread pointing the other
way that this sample cannot settle.
