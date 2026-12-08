from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Barrier
import pytest

from fastapi.testclient import TestClient

from app.main import create_app
import app.main as main
from test_capture import capture, upload


SECRET = 'a3' * 32
HEADERS = {'X-Pan-Request': '1', 'X-Pan-Access': SECRET}


def prepare(root):
    (root / '.access-key').write_text(SECRET)


def test_recording_apis_require_access_code(tmp_path):
    prepare(tmp_path)
    with TestClient(create_app(tmp_path)) as client:
        assert client.get('/health').status_code == 200
        assert client.get('/api/captures').status_code == 401
        assert client.get('/api/metrics').status_code == 401
        assert upload(client, capture()).status_code in (401, 403)


def test_pairing_cookie_survives_application_restart(tmp_path):
    prepare(tmp_path)
    with TestClient(create_app(tmp_path), headers={'X-Pan-Request': '1'}) as client:
        assert client.post('/api/access', json={'code': 'wrong'}).status_code == 401
        response = client.post('/api/access', json={'code': SECRET[:8].upper()})
        assert response.status_code == 200
        assert 'httponly' in response.headers['set-cookie'].lower()
        assert client.get('/api/captures').status_code == 200
        cookie = client.cookies.get('pan_session')
    with TestClient(create_app(tmp_path), cookies={'pan_session': cookie}) as client:
        assert client.get('/api/captures').status_code == 200
        client.cookies.set('pan_session', cookie + 'changed')
        assert client.get('/api/captures').status_code == 401


def test_external_origin_and_missing_request_header_are_rejected(tmp_path):
    prepare(tmp_path)
    with TestClient(create_app(tmp_path), headers=HEADERS) as client:
        client.headers['Origin'] = 'https://unrelated.invalid'
        assert upload(client, capture()).status_code == 403
        assert client.post('/api/captures/' + capture()['id'] + '/advice').status_code == 403
        del client.headers['Origin']
        del client.headers['X-Pan-Request']
        assert upload(client, capture()).status_code == 403
        assert client.get('/api/captures').json() == []


def test_two_app_instances_accept_identical_upload_once(tmp_path, monkeypatch):
    prepare(tmp_path)
    barrier = Barrier(2)
    original = main.analyze
    def together(record):
        result = original(record)
        barrier.wait(timeout=10)
        return result
    monkeypatch.setattr(main, 'analyze', together)
    payload = capture()
    with ExitStack() as stack:
        clients = [stack.enter_context(TestClient(create_app(tmp_path), headers=HEADERS,
                                                  raise_server_exceptions=False)) for _ in range(2)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda client: upload(client, payload), clients))
        assert sorted(r.status_code for r in results) == [200, 201]
        assert len(clients[0].get('/api/captures').json()) == 1
        assert clients[0].get('/api/captures/' + payload['id'] + '/video').status_code == 200


@pytest.mark.parametrize('code', ['가나다라마바사아', '１２３４５６７８'])
def test_non_ascii_access_code_returns_guidance(tmp_path, code):
    prepare(tmp_path)
    with TestClient(create_app(tmp_path), headers={'X-Pan-Request': '1'},
                    raise_server_exceptions=False) as client:
        assert client.post('/api/access', json={'code': code}).status_code == 401


def test_malformed_origin_is_rejected(tmp_path):
    prepare(tmp_path)
    with TestClient(create_app(tmp_path), headers=HEADERS,
                    raise_server_exceptions=False) as client:
        response = client.post('/api/access', json={'code': SECRET[:8]}, headers={'Origin': 'http://['})
        assert response.status_code == 403
