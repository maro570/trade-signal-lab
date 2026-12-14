import pytest

from research.drift_report import page_hinkley_detect


def test_page_hinkley_does_not_flag_stable_forecast_errors():
    reference = [2.0 + (index % 3) * 0.05 for index in range(40)]
    current = [2.0 + (index % 3) * 0.05 for index in range(40)]
    result = page_hinkley_detect(reference, current, delta=0.25, threshold=8.0)
    assert result["drift_detected"] is False
    assert result["advisory_only"] is True


def test_page_hinkley_detects_sustained_increase_in_smape():
    reference = [2.0] * 40
    current = [2.0] * 5 + [5.0] * 35
    result = page_hinkley_detect(reference, current, delta=0.25, threshold=8.0)
    assert result["drift_detected"] is True
    assert result["trigger_index"] is not None
    assert result["advisory_only"] is True


def test_page_hinkley_requires_valid_matured_samples():
    with pytest.raises(ValueError, match="at_least_30"):
        page_hinkley_detect([2.0] * 29, [2.0] * 30)
    with pytest.raises(ValueError, match="finite_non_negative"):
        page_hinkley_detect([2.0] * 30, [2.0] * 29 + [float("nan")])
