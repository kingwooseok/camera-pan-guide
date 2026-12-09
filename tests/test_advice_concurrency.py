from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier, Event

from app.advice import AdviceService
from test_capture import authorized_app, capture, upload


def keep_pace(payload):
    finding = payload['findings'][0]
    return json.dumps({'items': [{'finding_id': finding['id'], 'technique': 'keep_setup',
                                  'tip': '지금의 손 위치와 회전 동작을 유지하고 같은 시작 구도에서 다시 촬영해 보세요.'}]})


def test_separate_captures_request_advice_concurrently(tmp_path, monkeypatch):
    barrier = Barrier(2)

    def request(_, payload):
        barrier.wait(timeout=4)
        return keep_pace(payload)

    monkeypatch.setenv('FACTCHAT_API_KEY', 'test')
    monkeypatch.setattr(AdviceService, '_request', request)
    takes = [capture(), capture()]
    with authorized_app(tmp_path) as client:
        for take in takes:
            assert upload(client, take).status_code == 201
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda take: client.post(f"/api/captures/{take['id']}/advice"), takes))
        assert [(r.status_code, r.json()['source']) for r in responses] == [(200, 'llm'), (200, 'llm')]
        assert client.get('/api/metrics').json()['calls'] == 2


def test_concurrent_advice_for_one_capture_uses_one_model_call(tmp_path, monkeypatch):
    requested, release = Event(), Event()

    def request(_, payload):
        requested.set()
        assert release.wait(timeout=4)
        return keep_pace(payload)

    monkeypatch.setenv('FACTCHAT_API_KEY', 'test')
    monkeypatch.setattr(AdviceService, '_request', request)
    take = capture()
    url = f"/api/captures/{take['id']}/advice"
    with authorized_app(tmp_path) as client:
        assert upload(client, take).status_code == 201
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(client.post, url)
            try:
                assert requested.wait(timeout=4)
                second = pool.submit(client.post, url)
            finally:
                release.set()
            responses = [first.result(timeout=4), second.result(timeout=4)]
        assert [(r.status_code, r.json()['source']) for r in responses] == [(200, 'llm'), (200, 'llm')]
        assert responses[0].json() == responses[1].json() == client.post(url).json()
        assert client.get('/api/metrics').json()['calls'] == 1
