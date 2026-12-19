"""A Sharpe that knows how many things were tried before it.

A backtest's Sharpe is the maximum of the Sharpes of everything that was tried, whether or
not the person who ran it admits it. Try a thousand configurations and the best one's
Sharpe is what a thousand draws of noise produce, not evidence of an edge. The deflated
Sharpe ratio (Bailey and Lopez de Prado, 2014) asks the question directly: given that N
trials were run, how surprising is this Sharpe? It compares the observed ratio with the
largest ratio a set of N independent null trials would be expected to produce, and reports
the probability that the true ratio exceeds zero.

Two inputs make it honest. `trials` is the number of configurations actually scored for
this question, which for this project is a counted number rather than a guess - see
DEFAULT_TRIALS. And `trial_sr_variance` is the variance of the trial Sharpes, which is
observed from the same sweep; a made-up variance would decide the answer by itself.

Nothing here is annualised. The inputs are per-observation Sharpes over `observations`
samples, which is what a trade series gives, and the result is a probability. An
annualised Sharpe multiplied by sqrt(252) is a different number and mixing the two is the
most common way a deflation is quietly undone.
"""
from __future__ import annotations

import math

EULER_GAMMA = 0.5772156649015329
# The number of configurations the project's own research has scored for this question:
# 981 in the 2026-12-16 three-stage sweep, plus the single pre-registered 1h momentum test
# that followed it. Raise this whenever another sweep is run; a deflation that keeps the old
# count is a deflation that flatters the new result.
DEFAULT_TRIALS = 982


def _norm_cdf(value: float) -> float:
    return 0.5 * (1.0 + math.erf(value / math.sqrt(2.0)))


def _norm_ppf(probability: float) -> float:
    """Inverse standard normal, Acklam's rational approximation (|error| < 1.15e-9)."""
    if not 0.0 < probability < 1.0:
        raise ValueError("normal_quantile_probability_out_of_range")
    a = (-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00)
    b = (-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00)
    low, high = 0.02425, 1.0 - 0.02425
    if probability < low:
        q = math.sqrt(-2.0 * math.log(probability))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
               ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
    if probability > high:
        q = math.sqrt(-2.0 * math.log(1.0 - probability))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
               ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
    q = probability - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / \
           (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)


def expected_max_sharpe(trials: int, trial_sr_variance: float) -> float:
    """The Sharpe a set of `trials` independent null trials would be expected to produce."""
    if not isinstance(trials, int) or trials < 1:
        raise ValueError("deflated_sharpe_trials_invalid")
    variance = float(trial_sr_variance)
    if not math.isfinite(variance) or variance < 0:
        raise ValueError("deflated_sharpe_trial_variance_invalid")
    if trials == 1:
        return 0.0
    return math.sqrt(variance) * (
        (1.0 - EULER_GAMMA) * _norm_ppf(1.0 - 1.0 / trials)
        + EULER_GAMMA * _norm_ppf(1.0 - 1.0 / (trials * math.e)))


def deflated_sharpe(observed_sr: float, observations: int, trials: int = DEFAULT_TRIALS,
                    trial_sr_variance: float = 1.0, skew: float = 0.0,
                    kurtosis: float = 3.0) -> dict:
    """The probability that the observed Sharpe is above what `trials` null trials produce.

    `observed_sr` is a per-observation Sharpe (mean / standard deviation of the series),
    `observations` its length, `trial_sr_variance` the variance of the trial Sharpes from
    the same sweep. Skew and kurtosis default to the normal values; passing the series'
    own moments is what makes the answer about that series rather than about a normal one.
    """
    sr = float(observed_sr)
    n = int(observations)
    if not math.isfinite(sr):
        raise ValueError("deflated_sharpe_observed_invalid")
    if n < 2:
        raise ValueError("deflated_sharpe_observations_too_few")
    kurt = float(kurtosis)
    skewness = float(skew)
    sr0 = expected_max_sharpe(trials, trial_sr_variance)
    denominator_sq = 1.0 - skewness * sr + ((kurt - 1.0) / 4.0) * sr * sr
    if denominator_sq <= 0:
        raise ValueError("deflated_sharpe_denominator_invalid")
    statistic = (sr - sr0) * math.sqrt(n - 1) / math.sqrt(denominator_sq)
    return {
        "observed_sr": round(sr, 6),
        "observations": n,
        "trials": trials,
        "trial_sr_variance": trial_sr_variance,
        "expected_max_sharpe": round(sr0, 6),
        "deflated_sharpe_probability": round(_norm_cdf(statistic), 6),
        "statistic": round(statistic, 6),
        "verdict": "survives_deflation" if _norm_cdf(statistic) >= 0.95 else "does_not_survive_deflation",
    }


def annualised_to_per_observation(annualised_sr: float, periods_per_year: float) -> float:
    """Convert an annualised Sharpe to a per-observation one before deflating it."""
    periods = float(periods_per_year)
    if not math.isfinite(periods) or periods <= 0:
        raise ValueError("deflated_sharpe_periods_invalid")
    return float(annualised_sr) / math.sqrt(periods)
