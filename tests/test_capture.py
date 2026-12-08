import copy
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.analysis import analyze


def authorized_app(tmp_path):
    app = create_app(tmp_path)
    secret = (tmp_path / '.access-key').read_text().strip()
    return TestClient(app, headers={'X-Pan-Access': secret, 'X-Pan-Request': '1'})


def capture():
    return {
        "id": str(uuid.uuid4()), "title": "팬 촬영",
        "target_angle": 30, "target_duration": 2, "direction": "right", "audio": True,
        "duration": 2, "media_offset": 0, "mime_type": "video/webm",
        "calibration": {"bias": [0, 0, 0], "axis": [1, 0, 0]},
        "samples": [{"t": i / 50, "alpha": 15, "beta": 0, "gamma": 0} for i in range(101)],
    }


def upload(client, payload, video=b'\x1a\x45\xdf\xa3' + b'fixture' * 10):
    return client.post('/api/captures', data={"metadata": json.dumps(payload)},
                       files={"video": ("capture.webm", video, "video/webm")})


def test_analysis_constant_speed_and_all_window_sizes():
    result = analyze(capture())
    assert result['angle'] == pytest.approx(30)
    assert result['mae'] == pytest.approx(0, abs=1e-8)
    assert result['in_band_percent'] == pytest.approx(100)
    assert result['coverage_percent'] == pytest.approx(100)
    assert [r['window'] for r in result['windows']] == [.2, .5, 1]


def test_missing_second_is_excluded_from_angle_and_coverage():
    payload = capture()
    payload['samples'] = [s for s in payload['samples'] if s['t'] <= .5 or s['t'] >= 1.5]
    result = analyze(payload)
    assert result['gap_count'] == 1
    assert result['coverage_percent'] == pytest.approx(50)
    assert result['angle'] == pytest.approx(15)


def test_reverse_motion_does_not_become_positive_speed():
    payload = capture()
    payload['direction'] = 'left'
    result = analyze(payload)
    assert result['angle'] == pytest.approx(-30)
    assert result['mae'] == pytest.approx(30)


def test_exact_tolerance_boundary_is_steady_after_line_fit():
    payload = capture()
    for sample in payload['samples']:
        sample['alpha'] = 18
    result = analyze(payload)
    assert result['in_band_percent'] == pytest.approx(100)
    assert all(s['state'] == 'steady' for s in result['segments'])


def test_difference_and_least_squares_agree_for_constant_rotation():
    result = analyze(capture())
    assert all(p['difference'] == pytest.approx(15) for p in result['points'])
    assert [m['method'] for m in result['methods']] == ['difference', 'least_squares']
    assert all(m['mae'] == pytest.approx(0, abs=1e-8) for m in result['methods'])


def test_sparse_samples_keep_missing_fit_endpoints_and_valid_interior():
    payload = capture()
    payload['samples'] = [s for i, s in enumerate(payload['samples']) if i % 10 == 0]
    result = analyze(payload)
    assert result['angle'] == pytest.approx(30)
    assert result['points'][0]['fit'] is None
    assert result['points'][0]['acceleration'] is None
    assert result['points'][5]['acceleration'] == pytest.approx(0, abs=1e-8)


def test_acceleration_tracks_a_gradually_faster_turn():
    payload = capture()
    for sample in payload['samples']:
        sample['alpha'] = 3 + 2 * sample['t']
    result = analyze(payload)
    assert result['angle'] == pytest.approx(10)
    assert result['points'][50]['acceleration'] == pytest.approx(2, abs=1e-7)


def test_method_comparison_uses_the_same_observed_time():
    payload = capture()
    payload['samples'] = [s for i, s in enumerate(payload['samples']) if i % 10 == 0]
    payload['samples'][0]['alpha'] = 100
    direct, fitted = analyze(payload)['methods']
    assert direct['observed_duration'] == pytest.approx(fitted['observed_duration'])
    assert direct['mae'] == pytest.approx(fitted['mae'])


def test_capture_survives_new_application_and_retry_is_idempotent(tmp_path):
    payload = capture()
    with authorized_app(tmp_path) as client:
        response = upload(client, payload)
        assert response.status_code == 201
        assert upload(client, payload).status_code == 200
    with authorized_app(tmp_path) as client:
        items = client.get('/api/captures').json()
        assert len(items) == 1
        assert items[0]['id'] == payload['id']
        result = client.get('/api/captures/' + payload['id']).json()
        assert result['analysis']['angle'] == pytest.approx(30)
        assert client.get('/api/captures/' + payload['id'] + '/video').status_code == 200


@pytest.mark.parametrize('change', ['duplicate_time', 'nan', 'axis', 'duration', 'unknown_direction'])
def test_invalid_input_is_rejected_without_storing_anything(tmp_path, change):
    payload = capture()
    if change == 'duplicate_time': payload['samples'][1]['t'] = 0
    if change == 'nan': payload['samples'][0]['alpha'] = float('nan')
    if change == 'axis': payload['calibration']['axis'] = [0, 0, 0]
    if change == 'duration': payload['duration'] = 0
    if change == 'unknown_direction': payload['direction'] = 'up'
    with authorized_app(tmp_path) as client:
        assert upload(client, payload).status_code == 422
        assert client.get('/api/captures').json() == []


def test_reusing_id_with_changed_record_returns_conflict(tmp_path):
    payload = capture()
    with authorized_app(tmp_path) as client:
        assert upload(client, payload).status_code == 201
        payload['audio'] = False
        assert upload(client, payload).status_code == 409
        assert len(client.get('/api/captures').json()) == 1


def test_invalid_video_and_unknown_id(tmp_path):
    with authorized_app(tmp_path) as client:
        assert upload(client, capture(), b'not a video').status_code == 422
        assert client.get('/api/captures/' + str(uuid.uuid4())).status_code == 404


def test_health_reports_revision_and_persistent_store(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_REVISION', 'test-revision')
    with authorized_app(tmp_path) as client:
        assert client.get('/health').json() == {'status': 'ok', 'revision': 'test-revision', 'storage': 'ok'}
