from fastapi.testclient import TestClient
from main import app


def test_screenshot_ohlc_endpoint_rejects_invalid_image_payload():
    client = TestClient(app)
    response = client.post('/vision/reconstruct-candles', json={
        'image_base64': 'x' * 120,
        'roi': {'x': 0.1, 'y': 0.1, 'width': 0.8, 'height': 0.8},
        'price_at_top': 2.0, 'price_at_bottom': 1.0,
        'timeframe_seconds': 60, 'rightmost_timestamp': 1700000000,
        'bullish_color': '#00FF00', 'bearish_color': '#FF0000'
    })
    assert response.status_code == 422
    assert 'decode' in response.json()['detail'].lower()


def test_screenshot_ohlc_endpoint_rejects_overlapping_or_invalid_roi():
    client = TestClient(app)
    response = client.post('/vision/reconstruct-candles', json={
        'image_base64': 'A' * 120,
        'roi': {'x': 0.8, 'y': 0.1, 'width': 0.8, 'height': 0.8},
        'price_at_top': 2.0, 'price_at_bottom': 1.0,
        'timeframe_seconds': 60, 'rightmost_timestamp': 1700000000,
        'bullish_color': '#00FF00', 'bearish_color': '#FF0000'
    })
    assert response.status_code == 422


def test_screen_analysis_requires_explicit_user_confirmation():
    client = TestClient(app)
    response = client.post('/analyze-screen', json={
        'symbol': 'EUR/USD', 'timeframe': '1m', 'mode': 'forex',
        'candles': [{'timestamp': 1700000000 + i * 60, 'open': 1.1, 'high': 1.101,
                     'low': 1.099, 'close': 1.1005} for i in range(60)],
        'capture_confirmed': False,
    })
    assert response.status_code == 400
    assert 'consent' in response.json()['detail'].lower()


def test_screen_analysis_labels_reconstructed_candles_as_unverified_and_non_live():
    client = TestClient(app)
    candles = []
    for i in range(80):
        close = 1.1 + (i % 7 - 3) * 0.0001 + i * 0.00001
        candles.append({'timestamp': 1700000000 + i * 60, 'open': close - 0.00005,
                        'high': close + 0.0001, 'low': close - 0.0001, 'close': close})
    response = client.post('/analyze-screen', json={
        'symbol': 'EUR/USD', 'timeframe': '1m', 'mode': 'forex',
        'candles': candles, 'capture_confirmed': True,
    })
    assert response.status_code == 200
    payload = response.json()
    assert payload['data_source'] == 'User-calibrated screenshot OHLC (unverified)'
    assert payload['is_live_data'] is False



def test_synthetic_calibrated_chart_reconstructs_candidate_candles():
    import base64
    import pytest
    import numpy as np
    cv2 = pytest.importorskip("cv2", reason="optional OpenCV chart reconstruction dependency")
    from candle_vision import reconstruct_candles

    image = np.full((320, 1000, 3), (24, 24, 24), dtype=np.uint8)
    for index in range(100):
        x = 8 + index * 9
        center = 155 + int(35 * np.sin(index / 7))
        top = max(5, center - 18 - (index % 4) * 2)
        bottom = min(310, center + 16 + (index % 3) * 2)
        color = (120, 200, 0) if index % 2 == 0 else (80, 80, 255)
        cv2.line(image, (x + 2, top - 8), (x + 2, bottom + 8), color, 1)
        cv2.rectangle(image, (x, center - 7), (x + 4, center + 7), color, -1)
    ok, encoded_image = cv2.imencode('.png', image)
    assert ok
    result = reconstruct_candles(
        image_base64=base64.b64encode(encoded_image).decode('ascii'),
        roi={'x': 0.0, 'y': 0.0, 'width': 1.0, 'height': 1.0},
        price_at_top=2.0, price_at_bottom=1.0, timeframe_seconds=60,
        rightmost_timestamp=1700000000, bullish_color='#00C878',
        bearish_color='#FF5050',
    )
    assert result['count'] == 100
    assert result['execution'] == 'research_only_no_broker_orders'
    assert result['confidence'] == 'calibrated_pixel_heuristic_not_verified_market_data'
    assert all(c['high'] >= max(c['open'], c['close']) for c in result['candles'])
    assert all(c['low'] <= min(c['open'], c['close']) for c in result['candles'])


def test_screen_analysis_applies_one_way_safety_gate_and_labels_unverified_data():
    client = TestClient(app)
    candles = []
    for i in range(100):
        close = 1.1 + i * 0.00002 + (0.00012 if i % 2 else -0.00012)
        candles.append({'timestamp': 1700000000 + i * 60, 'open': close - 0.00003,
                        'high': close + 0.00010, 'low': close - 0.00010, 'close': close})
    response = client.post('/analyze-screen', json={
        'symbol': 'EUR/USD', 'timeframe': '1m', 'mode': 'forex',
        'candles': candles, 'capture_confirmed': True,
    })
    assert response.status_code == 200
    body = response.json()
    gate = body['signal_intelligence']
    assert body['execution'] == 'analysis_only'
    assert body['data_quality']['broker_quote_verified'] is False
    assert body['base_direction'] == gate['candidate_direction']
    assert body['direction'] == gate['direction']
    assert gate['can_upgrade_base_signal'] is False
    if gate['decision'] == 'WAIT':
        assert body['direction'] == 'WAIT'
