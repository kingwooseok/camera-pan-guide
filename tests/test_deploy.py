import subprocess
from types import SimpleNamespace
import pytest
import json
from scripts import deploy as deployment
from scripts.deploy import wait_ready


def test_unresponsive_candidate_exhausts_finite_attempts():
    calls = []
    def stuck(args, **kwargs):
        calls.append(kwargs['timeout'])
        raise subprocess.TimeoutExpired(args, kwargs['timeout'])
    with pytest.raises(RuntimeError, match='상태 검사 실패'):
        wait_ready('candidate', 'new-revision', attempts=3, run=stuck, pause=lambda _: None)
    assert calls == [5, 5, 5]


def test_candidate_can_become_ready_after_startup():
    results = iter([1, 1, 0])
    wait_ready('candidate', 'new-revision', attempts=3,
               run=lambda *a, **k: SimpleNamespace(returncode=next(results)), pause=lambda _: None)


def test_stale_state_never_removes_serving_container(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    runtime = tmp_path / 'runtime'
    (runtime / 'proxy').mkdir(parents=True)
    (runtime / 'active.json').write_text(json.dumps({'name': 'camera-pan-guide-blue', 'revision': 'old', 'image': 'old'}))
    (runtime / 'proxy' / 'default.conf').write_text('previous config')
    operations = []
    monkeypatch.setattr(deployment, 'docker', lambda *args, **kwargs: operations.append(args))
    monkeypatch.setattr(deployment, 'get_json', lambda path: {'status': 'ok', 'revision': 'new', 'slot': 'camera-pan-guide-green'})
    with pytest.raises(RuntimeError, match='상태 기록이 일치하지'):
        deployment.deploy('next-image', 'next', runtime, pull=False)
    assert operations == []
    summary = (tmp_path / 'artifacts' / 'deploy-summary.md').read_text()
    assert '최종 실행 버전: `new`' in summary
    assert '복구 후' not in summary
