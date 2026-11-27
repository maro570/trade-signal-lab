import pytest
from csv_data_validation import validate_ohlc_csv

BASE = "timestamp,open,high,low,close,volume\n1700000000,10,12,9,11,100\n1700000060,11,13,10,12,120\n"

def test_valid_csv_passes_and_normalizes_metadata():
    r = validate_ohlc_csv(BASE, symbol="eur/usd", timeframe="1m", source="user csv")
    assert r["valid"] is True
    assert r["metadata"]["symbol"] == "EUR/USD"
    assert r["summary"]["rows_valid"] == 2
    assert r["execution"] == "paper_only"

def test_invalid_ohlc_geometry_is_reported():
    r = validate_ohlc_csv("timestamp,open,high,low,close\n1700000000,10,9,8,11\n",
                          symbol="X", timeframe="1m", source="test")
    assert not r["valid"]
    assert "high is below" in r["errors"][0]["reason"]

def test_duplicate_and_unsorted_timestamps_fail():
    csv = "timestamp,open,high,low,close\n1700000060,10,11,9,10\n1700000000,10,11,9,10\n1700000000,10,11,9,10\n"
    r = validate_ohlc_csv(csv, symbol="X", timeframe="1m", source="test")
    assert not r["valid"]
    assert r["summary"]["duplicate_timestamps"] == 1
    assert any("strictly increasing" in e["reason"] for e in r["errors"])

def test_time_gap_is_warning_not_silent():
    csv = "timestamp,open,high,low,close\n1700000000,10,11,9,10\n1700000180,10,11,9,10\n"
    r = validate_ohlc_csv(csv, symbol="X", timeframe="1m", source="test")
    assert r["valid"]
    assert r["summary"]["time_gaps"] == 1
    assert any(w["type"] == "time_gaps" for w in r["warnings"])

def test_naive_iso_timestamp_rejected():
    csv = "timestamp,open,high,low,close\n2026-01-01T00:00:00,10,11,9,10\n"
    r = validate_ohlc_csv(csv, symbol="X", timeframe="1m", source="test")
    assert not r["valid"]
    assert "explicit UTC offset" in r["errors"][0]["reason"]

def test_millisecond_timestamp_normalized():
    csv = "timestamp,open,high,low,close\n1700000000000,10,11,9,10\n1700000060000,10,11,9,10\n"
    r = validate_ohlc_csv(csv, symbol="X", timeframe="1m", source="test")
    assert r["valid"]
    assert r["summary"]["first_timestamp"] == 1700000000

def test_required_metadata_and_timeframe():
    with pytest.raises(ValueError):
        validate_ohlc_csv(BASE, symbol="X", timeframe="30s", source="test")
    with pytest.raises(ValueError):
        validate_ohlc_csv(BASE, symbol="X", timeframe="1m", source=" ")

def test_csv_validation_api_endpoint():
    from fastapi.testclient import TestClient
    from main import app
    client = TestClient(app)
    response = client.post(
        "/research/data-validation/csv?symbol=EUR%2FUSD&timeframe=1m&source=sample&timezone_name=UTC",
        content=BASE, headers={"Content-Type": "text/csv"})
    assert response.status_code == 200
    body = response.json()["validation"]
    assert body["valid"] is True
    assert body["broker_parity"] == "not_verified"
    assert response.json()["execution"] == "analysis_only"

def test_csv_validation_api_rejects_wrong_content_type():
    from fastapi.testclient import TestClient
    from main import app
    response = TestClient(app).post(
        "/research/data-validation/csv?symbol=X&timeframe=1m&source=test",
        content=BASE, headers={"Content-Type": "application/json"})
    assert response.status_code == 415
