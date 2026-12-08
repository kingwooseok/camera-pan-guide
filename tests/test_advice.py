import json

from app.advice import AdviceService
from app.store import Store


def record():
    return {'id': 'advice-test', 'analysis': {'target_speed': 15, 'segments': [
        {'id': 's1', 'start': 1, 'end': 2.5, 'speed': 23, 'state': 'fast'},
        {'id': 's2', 'start': 2.5, 'end': 4, 'speed': 9, 'state': 'slow'},
    ]}}


def valid():
    return {'segment_id': 's1', 'action': 'slow_down', 'tip': '이 구간에서는 팔을 천천히 돌리세요.'}


def test_valid_advice_uses_server_timestamps_and_numbers(tmp_path):
    store = Store(tmp_path)
    service = AdviceService(store, send=lambda _: json.dumps({'items': [valid()]}), key='test')
    result = service.generate(record())
    assert result['source'] == 'llm'
    assert result['items'][0]['start'] == 1
    assert result['items'][0]['speed'] == 23
    assert store.counters() == {'calls': 1, 'failures': 0, 'discarded': 0, 'fallbacks': 0}


def test_non_json_retries_exactly_once(tmp_path):
    store = Store(tmp_path)
    replies = iter(['not json', json.dumps({'items': [valid()]})])
    result = AdviceService(store, send=lambda _: next(replies), key='test').generate(record())
    assert result['source'] == 'llm'
    assert store.counters()['calls'] == 2


def test_two_non_json_replies_fall_back(tmp_path):
    store = Store(tmp_path)
    result = AdviceService(store, send=lambda _: 'not json', key='test').generate(record())
    assert result['source'] == 'rules'
    assert store.counters()['calls'] == 2
    assert store.counters()['fallbacks'] == 1


def test_unknown_segment_wrong_action_and_invented_number_are_discarded(tmp_path):
    store = Store(tmp_path)
    reply = {'items': [valid(), valid() | {'segment_id': 's999'},
                       valid() | {'action': 'speed_up'}, valid() | {'tip': '속도를 30도로 바꾸세요.'}]}
    result = AdviceService(store, send=lambda _: json.dumps(reply), key='test').generate(record())
    assert len(result['items']) == 1
    assert store.counters()['discarded'] == 3


def test_timeout_falls_back_without_leaking_exception(tmp_path):
    store = Store(tmp_path)
    def timeout(_): raise TimeoutError('secret-value')
    result = AdviceService(store, send=timeout, key='test').generate(record())
    assert result['source'] == 'rules'
    assert 'secret-value' not in json.dumps(result)
    assert store.counters() == {'calls': 1, 'failures': 1, 'discarded': 0, 'fallbacks': 1}


def test_missing_key_never_calls_network_and_counters_persist(tmp_path):
    def forbidden(_): raise AssertionError('network must not run')
    result = AdviceService(Store(tmp_path), send=forbidden, key='').generate(record())
    assert result['source'] == 'rules'
    assert result['items'][0]['action'] == 'slow_down'
    assert Store(tmp_path).counters()['calls'] == 0
    assert Store(tmp_path).counters()['fallbacks'] == 1
