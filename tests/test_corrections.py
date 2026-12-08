import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from test_capture import authorized_app, capture, upload


def wait_for_state(client, url, state):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        response = client.get(url)
        assert response.status_code == 200
        answer = response.json()
        if answer['state'] == state:
            return answer
        time.sleep(.02)
    pytest.fail(f'Expected {state}; received {answer}')


def test_correction_runs_once_across_apps_and_preserves_download(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    calls = []
    output = b'corrected video fixture'

    def render(record, source, destination):
        calls.append(record['id'])
        assert source.read_bytes().startswith(b'\x1a\x45\xdf\xa3')
        entered.set()
        assert release.wait(5)
        destination.write_bytes(output)
        return {'mode': 'angle', 'reached_target': True, 'fps': 30, 'duration': 2, 'frames': 60}

    monkeypatch.setattr('app.retime.render_corrected', render)
    take = capture()
    base = f"/api/captures/{take['id']}"
    url = base + '/correction'
    with authorized_app(tmp_path) as client, authorized_app(tmp_path) as other:
        assert upload(client, take).status_code == 201
        assert client.get(url).json() == {'state': 'idle'}
        assert client.post(url).json()['state'] in ('queued', 'processing')
        try:
            assert entered.wait(5)
            assert other.get(url).json()['state'] == 'processing'
            assert other.post(url).json()['state'] == 'processing'
            assert other.get('/health').json()['status'] == 'ok'
            assert client.get(base + '/corrected-video').status_code == 409
        finally:
            release.set()
        ready = wait_for_state(other, url, 'ready')
        assert ready['details']['fps'] == 30
        assert calls == [take['id']]
    with authorized_app(tmp_path) as restarted:
        assert restarted.post(url).json() == ready
        response = restarted.get(ready['download_url'])
        assert response.content == output
        assert response.headers['content-type'] == 'video/mp4'
        assert response.headers['content-disposition'].startswith('attachment;')
        original = restarted.get(base + '/video?download=1')
        assert original.content.startswith(b'\x1a\x45\xdf\xa3')
        assert original.headers['content-disposition'].startswith('attachment;')


def test_failed_correction_retries_without_publishing_partial_output(tmp_path, monkeypatch):
    calls = 0

    def render(record, source, destination):
        nonlocal calls
        calls += 1
        if calls == 1:
            destination.write_bytes(b'incomplete')
            raise ValueError('internal error must not leak')
        destination.write_bytes(b'corrected')
        return {'mode': 'angle', 'reached_target': False, 'observed_angle': 24, 'fps': 30}

    monkeypatch.setattr('app.retime.render_corrected', render)
    take = capture()
    base = f"/api/captures/{take['id']}"
    url = base + '/correction'
    with authorized_app(tmp_path) as client:
        assert upload(client, take).status_code == 201
        assert client.post(url).status_code == 202
        failed = wait_for_state(client, url, 'failed')
        assert failed['error'] and 'internal error' not in failed['error']
        assert client.get(base + '/corrected-video').status_code == 409
        assert client.post(url).status_code == 202
        ready = wait_for_state(client, url, 'ready')
        assert ready['details']['observed_angle'] == 24
        assert client.get(ready['download_url']).content == b'corrected'
        assert calls == 2


def test_correction_routes_require_access(tmp_path):
    base = f"/api/captures/{capture()['id']}"
    with TestClient(create_app(tmp_path)) as client:
        for method, route in [('GET', '/correction'), ('POST', '/correction'), ('GET', '/corrected-video')]:
            assert client.request(method, base + route, headers={'X-Pan-Request': '1'}).status_code == 401


def test_retries_interrupted_correction_after_restart(tmp_path, monkeypatch):
    def render(record, source, destination):
        destination.write_bytes(b'new file')
        return {'mode': 'duration', 'reached_target': False, 'fps': 30}

    monkeypatch.setattr('app.retime.render_corrected', render)
    take = capture()
    base = f"/api/captures/{take['id']}"
    url = base + '/correction'
    with authorized_app(tmp_path) as client:
        assert upload(client, take).status_code == 201

    # 중단된 작업은 상태 파일과 미완성 파일만 남기고 잠금은 풀린다.
    directory = tmp_path / 'captures' / take['id']
    (directory / 'correction.json').write_text('{"state":"processing"}', encoding='utf-8')
    work = directory / '.correction-work'
    work.mkdir()
    (work / 'stranded.mp4').write_bytes(b'incomplete')

    with authorized_app(tmp_path) as restarted:
        assert restarted.get(url).json()['state'] == 'failed'
        assert restarted.post(url).status_code == 202
        ready = wait_for_state(restarted, url, 'ready')
        assert restarted.get(ready['download_url']).content == b'new file'
        assert not work.exists()


def test_capture_preserves_portrait_and_recording_longer_than_target(tmp_path):
    take = capture()
    take.update(duration=120, orientation='portrait', completion_reason='target_reached')
    take['samples'] = [{'t': i*.02, 'alpha': .25, 'beta': 0, 'gamma': 0} for i in range(6001)]
    with authorized_app(tmp_path) as client:
        response = upload(client, take)
        assert response.status_code == 201
        record = response.json()
        assert record['orientation'] == 'portrait'
        assert record['completion_reason'] == 'target_reached'
        assert record['target_duration'] == 2
        assert record['duration'] == 120
        assert record['analysis']['angle'] == pytest.approx(30)
        take['duration'] = 120.01
        assert upload(client, take).status_code == 422


def test_capture_accepts_long_sensor_form_above_one_megabyte(tmp_path):
    take = capture()
    take['duration'] = 120
    take['samples'] = [{'t': 120*i/29999, 'alpha': .25, 'beta': .01, 'gamma': .02} for i in range(30000)]
    with authorized_app(tmp_path) as client:
        response = upload(client, take)
        assert response.status_code == 201
        assert len(response.json()['samples']) == 30000
