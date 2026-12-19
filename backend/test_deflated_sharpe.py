"""The deflation rises with the trial count and a strong result can still survive it."""
import pytest

import deflated_sharpe as ds


def test_the_normal_quantile_matches_known_values():
    assert abs(ds._norm_ppf(0.975) - 1.959964) < 1e-5
    assert abs(ds._norm_ppf(0.5)) < 1e-9
    assert abs(ds._norm_ppf(0.025) + 1.959964) < 1e-5


def test_the_expected_maximum_rises_with_the_trial_count():
    one = ds.expected_max_sharpe(2, 0.01)
    many = ds.expected_max_sharpe(1000, 0.01)
    assert 0 < one < many


def test_more_trials_make_the_same_result_less_surprising():
    few = ds.deflated_sharpe(0.10, 2000, trials=10, trial_sr_variance=0.01)
    many = ds.deflated_sharpe(0.10, 2000, trials=1000, trial_sr_variance=0.01)
    assert few["deflated_sharpe_probability"] > many["deflated_sharpe_probability"]
    assert many["verdict"] == "does_not_survive_deflation"


def test_a_strong_result_survives_a_single_trial():
    result = ds.deflated_sharpe(0.20, 5000, trials=1, trial_sr_variance=0.01)
    assert result["verdict"] == "survives_deflation"
    assert result["expected_max_sharpe"] == 0.0


def test_the_annualised_conversion_is_the_inverse_of_the_scaling():
    assert ds.annualised_to_per_observation(1.6, 252) == pytest.approx(1.6 / 252 ** 0.5)
    with pytest.raises(ValueError):
        ds.annualised_to_per_observation(1.6, 0)


@pytest.mark.parametrize("kwargs", [
    {"observed_sr": 0.1, "observations": 1},
    {"observed_sr": float("nan"), "observations": 100},
    {"observed_sr": 0.1, "observations": 100, "trials": 0},
])
def test_impossible_inputs_raise(kwargs):
    with pytest.raises(ValueError):
        ds.deflated_sharpe(**kwargs)
