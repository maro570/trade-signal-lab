# Amendment 1: arm C is deferred; the reported comparison is A versus B

Recorded before any measurement ran, on the owner's decision of 2026-12-19 after the
lookahead check on the rule engine came back clean.

## What changed

Arm C is not run. Its release data has no point-in-time forecast vintage: the free archive
carries the forecast figure as it stands today, and nothing in it proves that figure was the
one published before the release. A model reading a reconstructed forecast would be using
information it could not have had, so a positive result would be an artifact and a negative
one would prove nothing. A gate on the exact-match rate catches the worst case, not the
problem. C stays built and unrun until point-in-time vintages are bought (FXMacroData
Individual, USD 50/month, or a 14-day trial that requires a payment method).

## What is reported instead

Arms A and B only: does staying out of scheduled release windows improve the rules? Release
times are public and known in advance, so B needs no forecast data and is fully valid.

The difference B minus A is reported with the same cluster bootstrap over calendar weeks, the
same 10,000 resamples and the same seed that the pre-registration fixed.

## What is not claimed

The pre-registered pass condition required C to beat A by 0.05R and C to beat B by 0.02R.
Without C it cannot be met, and this amendment does not replace it with a new one. The A
versus B difference is a descriptive comparison with an interval, not a pass or a fail. Any
later claim that this experiment "passed" would be false.

## What stays fixed

Everything else in `PREREGISTRATION.md` stands unchanged: universe, period, rules, trade
mechanics, costs, event filter, statistic, and the requirement that this file set is
committed before the measurement runs.

## Arm B uses the schedule, not the forecasts

Arm B needs only the release time of each high-importance event, which is public and known
in advance. It therefore uses every high-importance release in the archive with a scheduled
time, including the ones that carry no forecast. The forecast-bearing subset is used only
for the data audit that would have gated arm C.
