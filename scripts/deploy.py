"""새 컨테이너를 검사한 뒤 프록시를 전환하고 연속 응답을 기록한다."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading
import time
from datetime import datetime, timezone
from urllib.request import urlopen, Request

PREFIX = 'camera-pan-guide'
URL = 'http://127.0.0.1:8080'
ACCESS_TOKEN = ''


def docker(*args, check=True):
    result = subprocess.run(['docker', *args], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300 if args[0]=='pull' else 90)
    if check and result.returncode:
        raise RuntimeError(result.stderr[-1600:])
    return result.stdout.strip()


def get_json(path, base=URL):
    request = Request(base + path, headers={'X-Pan-Access': ACCESS_TOKEN})
    with urlopen(request, timeout=4) as response:
        return json.load(response)


def access_token(name):
    probe = "from pathlib import Path; p=Path('/data/.access-key'); print(p.read_text().strip() if p.exists() else '')"
    return docker('exec', name, 'python', '-c', probe)


def alive(name):
    return docker('inspect', '-f', '{{.State.Running}}', name, check=False) == 'true'


def wait_ready(name, revision, attempts=45, run=subprocess.run, pause=time.sleep):
    probe = "import urllib.request,json; h=json.load(urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=3)); assert h['revision']==" + repr(revision)
    for attempt in range(attempts):
        try:
            checked = run(['docker','exec',name,'python','-c',probe], capture_output=True, timeout=5)
            if checked.returncode == 0: return
        except subprocess.TimeoutExpired:
            pass
        if attempt + 1 < attempts: pause(1)
    raise RuntimeError('새 컨테이너 상태 검사 실패')


def nginx_config(name, tls):
    tls_block = '''listen 443 ssl;
    ssl_certificate /certs/server.crt;
    ssl_certificate_key /certs/server.key;''' if tls else ''
    return f'''server {{
    listen 80;
    {tls_block}
    client_max_body_size 110m;
    location /setup/ {{ alias /certs/public/; }}
    location / {{
        proxy_pass http://{name}:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 65s;
        add_header Cache-Control "no-store";
    }}
}}
'''


class Monitor:
    def __init__(self):
        self.rows = []
        self.stage = 'before'
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def sample(self):
        start = datetime.now(timezone.utc).isoformat()
        clock = time.monotonic()
        stage = self.stage
        row = {'id': len(self.rows) + 1, 'stage': stage, 'start': start}
        try:
            health = get_json('/health')
            captures = get_json('/api/captures')
            row.update(ok=health['status'] == 'ok' and isinstance(captures, list),
                       http=200, revision=health['revision'], captures=len(captures))
        except Exception as error:
            row.update(ok=False, http=getattr(error, 'code', None), error=type(error).__name__)
        row['end'] = datetime.now(timezone.utc).isoformat()
        row['elapsed_ms'] = round((time.monotonic() - clock) * 1000, 2)
        self.rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)

    def run(self):
        while not self.stop.is_set():
            self.sample()
            self.stop.wait(.5)

    def finish(self):
        self.stop.set()
        if self.thread.is_alive(): self.thread.join(timeout=10)


def summarize(monitor, result, before_ids, after_ids, revision, note):
    out = Path('artifacts'); out.mkdir(exist_ok=True)
    (out / 'requests.jsonl').write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in monitor.rows), encoding='utf-8')
    passed = sum(r['ok'] for r in monitor.rows)
    try: final_revision = get_json('/health')['revision']
    except Exception: final_revision = '응답 없음'
    lines = ['# Camera Pan Guide 배포 검증', '', f'**결과: {result}** · 주소: {URL}', '',
             f'요청 {len(monitor.rows)}회 / 성공 {passed}회 / 실패 {len(monitor.rows)-passed}회',
             f'저장 기록: 배포 전 {len(before_ids)}개 → 배포 후 {len(after_ids)}개 · 기존 기록 유지: {before_ids <= after_ids}',
             f'배포 대상: `{revision}` · 최종 실행 버전: `{final_revision}`', '', '| 단계 | 성공/전체 | 대표 요청 | UTC 시작 | HTTP | 응답 버전 |',
             '|---|---:|---:|---|---:|---|']
    for stage, label in [('before','배포 전'),('during','배포 중'),('after','배포 후')]:
        rows = [r for r in monitor.rows if r['stage'] == stage]
        r = rows[len(rows)//2] if rows else {}
        lines.append(f"| {label} | {sum(x['ok'] for x in rows)}/{len(rows)} | {r.get('id','—')} | {r.get('start','—')} | {r.get('http','—')} | {str(r.get('revision','—'))[:12]} |")
    if monitor.rows:
        starts=[datetime.fromisoformat(r['start']).timestamp() for r in monitor.rows]
        gap=max((b-a for a,b in zip(starts,starts[1:])),default=0)
        after_rows = [r for r in monitor.rows if r['stage'] == 'after']
        after_seconds = (datetime.fromisoformat(after_rows[-1]['end']) - datetime.fromisoformat(after_rows[0]['start'])).total_seconds() if after_rows else 0
        lines += ['', f'측정 구간: {monitor.rows[0]["start"]} ~ {monitor.rows[-1]["end"]}',
                  f'요청 번호 연속: {all(r["id"]==i+1 for i,r in enumerate(monitor.rows))} · 최대 요청 시작 간격: {gap:.3f}초',
                  f'각 요청에서 `/health`와 촬영 목록 API를 조회했습니다. 배포 후 실제 관측 범위: {after_seconds:.2f}초.']
    lines += ['', note]
    (out / 'deploy-summary.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def deploy(image, revision, runtime, pull=True):
    global ACCESS_TOKEN
    runtime.mkdir(parents=True, exist_ok=True)
    proxy_dir = runtime / 'proxy'; proxy_dir.mkdir(exist_ok=True)
    certs = runtime / 'certs'; certs.mkdir(exist_ok=True)
    state_path = runtime / 'active.json'
    old = json.loads(state_path.read_text()) if state_path.exists() else None
    active = old['name'] if old else None
    candidate = PREFIX + ('-green' if active == PREFIX + '-blue' else '-blue')
    before_ids, after_ids = set(), set()
    monitor = Monitor()
    result, note, mutated = 'FAILED', '', False
    proxy = PREFIX + '-proxy'
    config_path = proxy_dir / 'default.conf'
    previous_config = config_path.read_text(encoding='utf-8') if config_path.exists() else None
    try:
        if active:
            health = get_json('/health')
            if health['status'] != 'ok': raise RuntimeError('기존 서비스 상태 검사 실패')
            if health['revision'] != old['revision'] or health.get('slot', active) != active:
                raise RuntimeError('실행 중인 버전과 배포 상태 기록이 일치하지 않습니다. 현재 서비스를 유지합니다.')
            ACCESS_TOKEN = access_token(active)
            before_ids = {r['id'] for r in get_json('/api/captures')}
            monitor.sample(); monitor.stage = 'during'; monitor.thread.start()
        mutated = True
        if pull: docker('pull', image)
        docker('network', 'inspect', '-f', '{{.Name}}', PREFIX, check=False) or docker('network', 'create', PREFIX)
        docker('volume', 'create', PREFIX + '-data')
        docker('rm', '-f', candidate, check=False)
        args = ['run', '-d', '--name', candidate, '--network', PREFIX, '--restart', 'unless-stopped',
                '--mount', f'type=volume,source={PREFIX}-data,target=/data',
                '-e', 'FACTCHAT_API_KEY', '-e', 'FACTCHAT_MODEL', '-e', 'FACTCHAT_BASE_URL', '-e', 'PAN_SLOT=' + candidate, image]
        docker(*args)
        # 실제 FastAPI 프로세스와 DB 조회가 준비될 때까지 기다린다.
        wait_ready(candidate, revision)
        ACCESS_TOKEN = access_token(candidate)
        # 컨테이너 교체와 무관하게 볼륨의 기존 파일이 유지되는지 검사한다.
        marker = "from pathlib import Path; p=Path('/data/.deployment-marker'); p.touch(exist_ok=True); print(p.stat().st_ino)"
        if active:
            old_marker = docker('exec', active, 'python', '-c', marker)
            if old_marker != docker('exec', candidate, 'python', '-c', marker):
                raise RuntimeError('촬영 데이터 볼륨 검사 실패')
        tls = (certs / 'server.crt').exists() and (certs / 'server.key').exists()
        config_path.write_text(nginx_config(candidate, tls), encoding='utf-8')
        if alive(proxy):
            docker('exec', proxy, 'nginx', '-t'); docker('exec', proxy, 'nginx', '-s', 'reload')
        else:
            docker('rm', '-f', proxy, check=False)
            args = ['run','-d','--name',proxy,'--network',PREFIX,'--restart','unless-stopped',
                    '-p','8080:80','-p','8443:443','--mount',f'type=bind,source={proxy_dir},target=/etc/nginx/conf.d,readonly',
                    '--mount',f'type=bind,source={certs},target=/certs,readonly','nginx:1.28-alpine']
            docker(*args)
        for attempt in range(15):
            try:
                if get_json('/health')['revision'] == revision: break
            except Exception: pass
            if attempt == 14: raise RuntimeError('프록시 전환 검사 실패')
            time.sleep(1)
        after_ids = {r['id'] for r in get_json('/api/captures')}
        if not before_ids <= after_ids: raise RuntimeError('기존 촬영 기록이 누락됨')
        temp_state = state_path.with_suffix('.tmp')
        temp_state.write_text(json.dumps({'name':candidate,'image':image,'revision':revision}), encoding='utf-8')
        temp_state.replace(state_path)
        monitor.stage = 'after'
        if not monitor.thread.is_alive(): monitor.thread.start()
        time.sleep(30)
        monitor.finish()
        if any(not row['ok'] for row in monitor.rows): raise RuntimeError('연속 응답 검사 실패')
        result = 'SUCCESS'
        note = '배포 전·중·후 관측한 모든 요청이 성공했습니다.' if active else '첫 배포를 완료하고 서비스 응답을 검사했습니다.'
    except Exception as error:
        note = str(error)
        if mutated and active and previous_config is not None:
            config_path.write_text(previous_config, encoding='utf-8')
            try:
                if not alive(proxy): docker('start', proxy)
                docker('exec', proxy, 'nginx', '-t')
                docker('exec', proxy, 'nginx', '-s', 'reload')
                for attempt in range(10):
                    try:
                        if get_json('/health')['revision'] == old['revision']: break
                    except Exception: pass
                    if attempt == 9: raise RuntimeError('이전 버전 복구 상태 검사 실패')
                    time.sleep(1)
                note += '\n이전 컨테이너 복구 후 상태와 버전을 확인했습니다.'
                temp_state = state_path.with_suffix('.tmp')
                temp_state.write_text(json.dumps(old), encoding='utf-8')
                temp_state.replace(state_path)
            except Exception:
                note += '\n이전 버전 복구 검사에 실패했습니다.'
                raise
        raise
    finally:
        monitor.finish()
        summarize(monitor, result, before_ids, after_ids, revision, note)


if __name__ == '__main__':
    env_file = Path('.env')
    if env_file.exists():
        for line in env_file.read_text(encoding='utf-8-sig').splitlines():
            key, sep, value = line.partition('=')
            if sep and key.strip() in ('FACTCHAT_API_KEY','FACTCHAT_BASE_URL','FACTCHAT_MODEL'):
                os.environ.setdefault(key.strip(), value.strip())
    parser = argparse.ArgumentParser()
    parser.add_argument('--image', required=True)
    parser.add_argument('--revision', required=True)
    parser.add_argument('--runtime-dir', default=os.environ.get('PAN_RUNTIME_DIR', str(Path.home() / '.camera-pan-guide')))
    parser.add_argument('--no-pull', action='store_true')
    args = parser.parse_args()
    deploy(args.image, args.revision, Path(args.runtime_dir).resolve(), pull=not args.no_pull)
