import copy
import hashlib
import json

import pytest
from pydantic import ValidationError

from app.models import Capture, Sample
from app.store import Store
from test_capture import authorized_app, capture, upload


def test_sample_accepts_optional_gravity_removed_acceleration():
    sample = {'t': 0, 'alpha': 15, 'beta': 0, 'gamma': 0}
    assert Sample.model_validate(sample).acceleration is None
    assert Sample.model_validate(sample | {'acceleration': [0, -1.2, .4]}).acceleration == (0, -1.2, .4)
    assert Sample.model_validate(sample | {'acceleration': None}).acceleration is None


@pytest.mark.parametrize('value', [[1, 2], [1, 2, 3, 4], [None, 0, 0],
                                  [float('nan'), 0, 0], [float('inf'), 0, 0], [201, 0, 0]])
def test_invalid_acceleration_is_rejected(value):
    with pytest.raises(ValidationError):
        Sample.model_validate({'t': 0, 'alpha': 15, 'beta': 0, 'gamma': 0, 'acceleration': value})


def test_acceleration_upload_survives_restart_and_identical_retry(tmp_path):
    payload = capture()
    for sample in payload['samples']:
        sample['acceleration'] = [.2, -.4, 1.5]
    with authorized_app(tmp_path) as client:
        assert upload(client, payload).status_code == 201
    with authorized_app(tmp_path) as client:
        assert upload(client, payload).status_code == 200
        saved = client.get('/api/captures/' + payload['id']).json()
        assert saved['samples'][0]['acceleration'] == [.2, -.4, 1.5]
        changed = copy.deepcopy(payload)
        changed['samples'][0]['acceleration'][0] = .3
        assert upload(client, changed).status_code == 409
        assert len(client.get('/api/captures').json()) == 1


def test_old_upload_digest_and_retry_stay_compatible_after_optional_sensor_added(tmp_path):
    payload = capture()
    video = b'\x1a\x45\xdf\xa3' + b'fixture' * 10
    normalized = Capture.model_validate(payload).model_dump(mode='json')
    # Reproduce the digest written before acceleration was a field in Sample.
    for sample in normalized['samples']:
        sample.pop('acceleration', None)
    normalized.pop('orientation')
    normalized.pop('completion_reason')
    old_digest = hashlib.sha256(json.dumps(normalized, sort_keys=True, ensure_ascii=False).encode() + video).hexdigest()
    with authorized_app(tmp_path) as client:
        first = upload(client, payload, video)
        assert first.status_code == 201
        assert all('acceleration' not in sample for sample in first.json()['samples'])
        store = Store(tmp_path)
        assert store.get(payload['id'])[1] == old_digest
        with store.connect() as conn:
            conn.execute('UPDATE captures SET digest=? WHERE id=?', (old_digest, payload['id']))
        assert upload(client, payload, video).status_code == 200


def test_null_acceleration_is_stored_as_missing_not_as_zero(tmp_path):
    payload = capture()
    for sample in payload['samples']:
        sample['acceleration'] = None
    with authorized_app(tmp_path) as client:
        response = upload(client, payload)
        assert response.status_code == 201
        assert all('acceleration' not in sample for sample in response.json()['samples'])
