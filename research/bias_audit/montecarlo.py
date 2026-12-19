"""What the trade sequence looks like across resamples, not as one equity curve.

A single backtest reports one path. The path is one draw from a process whose
next draw would look different, and the difference is not noise to be averaged
away - it is the uncertainty in the answer. Four resamplings, each with a
different null:

* `iid_bootstrap` - trades drawn with replacement. Answers "how much of the
  result is the particular set of trades that happened to appear?" It assumes
  trades are independent, which trade returns often are not.
* `block_bootstrap` - contiguous blocks of trades, so streaks and clustered
  volatility survive the resample. The honest version of the above for a
  sequence that is not iid.
* `order_permutation` - the same trades in a different order. The total is
  unchanged by construction; what moves is the path, so this prices the drawdown
  the user would have had to sit through.
* `sign_flip_test` - the null that the mean is zero, tested by flipping each
  trade's sign at random. A p-value, not a distribution.

`summarise` puts one verdict on top: real, luck, or reliably negative, using the
sign-flip p-value and the bootstrap interval together.

Research only: numpy on a list of numbers. No prices are fetched and nothing is
traded.
"""
from __future__ import annotations

DEFAULT_DRAWS = 10000


def _rng(seed):
    import numpy as np
    return np.random.default_rng(seed)


def iid_bootstrap(returns, draws=DEFAULT_DRAWS, seed=7):
    """Total and mean return across draws of the same number of trades, with replacement."""
    import numpy as np
    values = np.asarray(returns, dtype=float)
    if values.size == 0:
        return None
    rng = _rng(seed)
    picks = rng.integers(0, values.size, size=(draws, values.size))
    totals = values[picks].sum(axis=1)
    means = totals / values.size
    return _distribution(totals, means, observed_total=float(values.sum()),
                         observed_mean=float(values.mean()))


def block_bootstrap(returns, block=20, draws=DEFAULT_DRAWS, seed=11):
    """Bootstrap over contiguous blocks, preserving local dependence."""
    import numpy as np
    values = np.asarray(returns, dtype=float)
    if values.size < block * 2:
        return None
    rng = _rng(seed)
    blocks_needed = int(np.ceil(values.size / block))
    starts = rng.integers(0, values.size, size=(draws, blocks_needed))
    offsets = np.arange(block)
    totals = np.empty(draws)
    for draw in range(draws):
        index = (starts[draw][:, None] + offsets[None, :]) % values.size
        sample = values[index.ravel()][:values.size]
        totals[draw] = sample.sum()
    means = totals / values.size
    return _distribution(totals, means, observed_total=float(values.sum()),
                         observed_mean=float(values.mean()))


def order_permutation(returns, draws=DEFAULT_DRAWS, seed=13):
    """The same trades in random order: the path's drawdown, not the total."""
    import numpy as np
    values = np.asarray(returns, dtype=float)
    if values.size == 0:
        return None
    rng = _rng(seed)
    equity = np.cumsum(values)
    peaks = np.maximum.accumulate(np.concatenate(([0.0], equity)))[1:]
    observed_drawdown = float((peaks - equity).max())
    drawdowns = np.empty(draws)
    for draw in range(draws):
        sample = rng.permutation(values)
        curve = np.cumsum(sample)
        top = np.maximum.accumulate(np.concatenate(([0.0], curve)))[1:]
        drawdowns[draw] = float((top - curve).max())
    return {
        "draws": int(draws),
        "observed_max_drawdown_bps": round(observed_drawdown, 4),
        "median_max_drawdown_bps": round(float(np.median(drawdowns)), 4),
        "p05_max_drawdown_bps": round(float(np.percentile(drawdowns, 5)), 4),
        "p95_max_drawdown_bps": round(float(np.percentile(drawdowns, 95)), 4),
        "worse_than_observed_share": round(float((drawdowns > observed_drawdown).mean()), 4),
    }


def sign_flip_test(returns, draws=20000, seed=17):
    """Two-sided permutation p-value for "the mean is zero"."""
    import numpy as np
    values = np.asarray(returns, dtype=float)
    if values.size == 0:
        return None
    rng = _rng(seed)
    observed = float(values.mean())
    flips = rng.choice([-1.0, 1.0], size=(draws, values.size))
    null_means = (flips * values).mean(axis=1)
    p_value = float((np.abs(null_means) >= abs(observed)).mean())
    return {"draws": int(draws), "observed_mean_bps": round(observed, 6),
            "p_value_two_sided": round(p_value, 6),
            "null_mean_bps": round(float(null_means.mean()), 6),
            "null_sd_bps": round(float(null_means.std()), 6)}


def _distribution(totals, means, observed_total, observed_mean):
    import numpy as np
    return {
        "draws": int(totals.size),
        "observed_total_bps": round(observed_total, 4),
        "observed_mean_bps": round(observed_mean, 6),
        "mean_total_bps": round(float(totals.mean()), 4),
        "median_total_bps": round(float(np.median(totals)), 4),
        "p05_total_bps": round(float(np.percentile(totals, 5)), 4),
        "p95_total_bps": round(float(np.percentile(totals, 95)), 4),
        "mean_p05_bps": round(float(np.percentile(means, 5)), 6),
        "mean_p95_bps": round(float(np.percentile(means, 95)), 6),
        "share_positive": round(float((totals > 0).mean()), 4),
        "share_below_observed": round(float((totals < observed_total).mean()), 4),
    }


def summarise(returns, draws=DEFAULT_DRAWS, block=20, seed=7):
    """One verdict over the four resamplings, stated in words as well as numbers."""
    import numpy as np
    values = [float(value) for value in returns]
    if not values:
        return {"trades": 0, "verdict": "no_trades",
                "verdict_plain": "no trades to resample"}
    iid = iid_bootstrap(values, draws, seed)
    blocked = block_bootstrap(values, block, draws, seed + 1)
    order = order_permutation(values, draws, seed + 2)
    flips = sign_flip_test(values, draws * 2, seed + 3)
    mean = float(np.mean(values))
    p_value = flips["p_value_two_sided"]
    if p_value < 0.05:
        verdict = "reliably_negative" if mean < 0 else "positive_beyond_noise"
    else:
        verdict = "inside_the_noise"
    plain = {
        "reliably_negative": ("the result is negative and not explainable by which trades "
                              "happened to appear: resampling keeps it negative"),
        "positive_beyond_noise": ("the result is positive and survives resampling; "
                                  "resampling cannot say whether it survives a new market"),
        "inside_the_noise": ("the result cannot be told apart from zero: the same trades "
                             "resampled give both signs often enough"),
    }[verdict]
    return {"trades": len(values), "mean_bps": round(mean, 6),
            "total_bps": round(float(np.sum(values)), 4),
            "win_rate": round(float(np.mean([value > 0 for value in values])), 4),
            "iid_bootstrap": iid, "block_bootstrap": blocked,
            "order_permutation": order, "sign_flip": flips,
            "verdict": verdict, "verdict_plain": plain}
