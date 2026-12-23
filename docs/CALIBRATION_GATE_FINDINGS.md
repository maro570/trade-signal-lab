# Calibration gate: three findings, deliberately left unfixed

Recorded 2026-12-23. The bar itself is in [CALIBRATION_GATE.md](CALIBRATION_GATE.md); nothing
below changes it. All three findings were left in place on purpose, for the reason in the last
section.

## 1. The overview's skill table describes whichever cell the last decision was on

`/system/overview` reports `meta_engine.last.skill_gate`, which is the gate for one instrument
and one timeframe: the cell of the most recent decision. Sample counts are per cell
(`journal.resolved_pairs(instrument, timeframe)`, `backend/assembly/pipeline.py:269`), so two
readings can differ by an order of magnitude with nothing having changed. Observed on
2026-12-22: EURUSD 1h read 28 samples at 21:06Z, and BTCUSD 1d read 11 at 00:06Z.

Effect: the number is not a system-wide measurement, and two readings are comparable only when
the cell is the same. A report that quotes it without the cell is wrong.

## 2. A 1d cell raises KeyError and blocks on a gate that cannot evaluate it

`calibration_gate.evaluate()` reads `TIMEFRAME_SECONDS[timeframe]` from
`backend/timeframe_catalog.py`, which defines 1m, 5m, 15m and 1h only. A 1d cell raises
KeyError; `_calibration_gate_block` in `backend/main.py` catches it and returns
`calibration_gate_blocked:gate_error_KeyError`. The pipeline does produce BTCUSD 1d decisions.

Effect: fail-closed, so safe, but it is a permanent block presented as a verdict rather than a
cell the gate cannot judge.

## 3. The document fixes a weekly evaluation; the code evaluates at every candidate

`CALIBRATION_GATE.md` sets "Evaluation: Weekly, on a fixed schedule" and gives the reason:
"Re-testing every few minutes is repeated-testing bias." There is no scheduler.
`_calibration_gate_block` is called inline at every candidate (`backend/main.py:4286`) and
`evaluate()` recomputes the exact binomial each time.

Effect: with a growing sample and a fixed per-cell alpha of 0.002778, continuous testing
inflates the false-positive rate above the family-wise 5% the document claims. The error runs
towards admitting a lucky engine, not towards blocking a good one.

## Why none of them is fixed

The gate's answer is already in. On one cell, at 20 samples, five of six engines were worse
than doing nothing and the sixth was flat (skill 0.013 against a 0.05 bar, t 0.096). A more
honest gate would return that verdict more precisely; it would not change what the system does.
The gate's remaining job is to keep the demo from trading until the owner of the account
decides otherwise, and it does that.

## What the bar can actually reach

Effective observations are one per three intervals, inside a rolling 365-day window
(`WINDOW_DAYS = 365`):

| Frame | Max effective observations in 365 days | Time to reach 1314 |
| --- | --- | --- |
| 5m | 35,040 | 13.7 days |
| 15m | 11,680 | 41.1 days |
| 1h | 2,920 | 164.2 days |
| 4h (research frame, not one of the 18 cells) | 730 | 657 days |
| 1d | 122 | 3,942 days |

So the gate is reachable on the three frames the sweep walks, given continuous resolution, and
unreachable inside its own window on 4h and 1d. As the design document already states, the
broker's ~3000 bars per frame give about 1000 non-overlapping observations, below the bar, so
clearing it needs forward observation rather than history.
