import hashlib
import hmac
import json
import os
import re
import shutil
import tempfile
import threading
from concurrent.futures import Future
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.datastructures import UploadFile

from app.analysis import analyze, run_core
from app.models import Capture
from app.store import Store
from app.advice import AdviceService
from app.access import Access, same_origin
from app.corrections import CorrectionQueueFull, Corrections


def create_app(data_dir=None):
    app = FastAPI(title='Camera Pan Guide')
    store = Store(data_dir or os.environ.get('DATA_DIR', 'data'))
    app.state.store = store
    corrections = Corrections(store.root)
    access = Access(store.root)
    save_lock = threading.Lock()
    advice_lock = threading.Lock()
    advice_cache = {}
    advice_pending = {}

    @app.middleware('http')
    async def protect_recordings(request: Request, call_next):
        path = request.url.path
        if path.startswith('/api/'):
            if request.method not in ('GET', 'HEAD', 'OPTIONS') and not same_origin(request):
                return JSONResponse({'detail': '촬영 화면에서 다시 요청해 주세요.'}, status_code=403)
            if path != '/api/access' and not path.startswith('/api/cues/') and not access.allowed(request):
                return JSONResponse({'detail': '접속 코드를 입력해 주세요.'}, status_code=401)
        response = await call_next(request)
        if path.startswith('/api/'):
            response.headers['Cache-Control'] = 'private, no-store'
        return response

    @app.get('/api/access')
    def access_status(request: Request):
        return {'authenticated': access.allowed(request)}

    @app.post('/api/access')
    async def pair_device(request: Request):
        try:
            body = await request.json()
            code = str(body.get('code', '')).strip().upper()
        except (ValueError, AttributeError):
            raise HTTPException(422, '접속 코드 8자리를 입력해 주세요.')
        if not re.fullmatch('[0-9A-F]{8}', code) or not hmac.compare_digest(code, access.code):
            raise HTTPException(401, '접속 코드가 맞지 않습니다.')
        response = JSONResponse({'authenticated': True})
        response.set_cookie('pan_session', access.session(), max_age=7*86400, httponly=True,
                            secure=request.headers.get('X-Forwarded-Proto', request.url.scheme) == 'https',
                            samesite='strict')
        return response

    @app.get('/health')
    def health():
        with store.connect() as conn:
            conn.execute('SELECT COUNT(*) FROM captures').fetchone()
        result = {'status': 'ok', 'revision': os.environ.get('APP_REVISION', 'local'), 'storage': 'ok'}
        if os.environ.get('PAN_SLOT'): result['slot'] = os.environ['PAN_SLOT']
        return result

    @app.get('/api/captures')
    def list_captures():
        return store.summaries()

    @app.get('/api/captures/{capture_id}')
    def get_capture(capture_id: UUID):
        record, _ = store.get(capture_id)
        if not record:
            raise HTTPException(404, '촬영 기록을 찾을 수 없습니다.')
        return record

    @app.get('/api/captures/{capture_id}/video')
    def get_video(capture_id: UUID, download: bool = False):
        record = get_capture(capture_id)
        return FileResponse(store.root / 'captures' / str(capture_id) / record['video_file'],
                            media_type=record['mime_type'].split(';')[0],
                            filename=f"원본-{str(capture_id)[:8]}.{record['video_file'].rsplit('.', 1)[-1]}" if download else None)

    @app.post('/api/captures/{capture_id}/correction')
    def start_correction(capture_id: UUID):
        record = get_capture(capture_id)
        try:
            state = corrections.start(record)
        except CorrectionQueueFull:
            raise HTTPException(503, '영상 보정 작업이 밀려 있습니다. 잠시 후 다시 시도해 주세요.')
        return JSONResponse(state, status_code=200 if state['state'] == 'ready' else 202)

    @app.get('/api/captures/{capture_id}/correction')
    def correction_status(capture_id: UUID):
        get_capture(capture_id)
        return corrections.status(capture_id)

    @app.get('/api/captures/{capture_id}/corrected-video')
    def get_corrected_video(capture_id: UUID, play: bool = False):
        get_capture(capture_id)
        if corrections.status(capture_id)['state'] != 'ready':
            raise HTTPException(409, '보정 영상이 아직 준비되지 않았습니다.')
        return FileResponse(corrections.folder(capture_id) / 'corrected.mp4', media_type='video/mp4',
                            filename=None if play else f'보정-{str(capture_id)[:8]}.mp4')

    @app.post('/api/captures', openapi_extra={'requestBody': {'required': True, 'content': {
        'multipart/form-data': {'schema': {'type': 'object', 'required': ['metadata', 'video'],
            'properties': {'metadata': {'type': 'string'}, 'video': {'type': 'string', 'format': 'binary'}}}},
    }}})
    async def upload_capture(request: Request):
        # 120초 원본 센서 기록은 기본 multipart 필드 한도인 1 MiB를 넘을 수 있다.
        async with request.form(max_files=1, max_fields=1, max_part_size=5_000_000) as form:
            metadata, video = form.get('metadata'), form.get('video')
            if not isinstance(metadata, str) or not isinstance(video, UploadFile):
                raise HTTPException(422, '촬영 설정과 영상 파일을 함께 보내 주세요.')
            return await run_in_threadpool(save_capture, metadata, video)

    def save_capture(metadata: str, video: UploadFile):
        try:
            record = Capture.model_validate_json(metadata)
        except ValidationError:
            raise HTTPException(422, '촬영 설정과 센서 기록을 확인해 주세요. 보정 후 다시 촬영할 수 있습니다.')
        capture_id = str(record.id)
        payload = record.model_dump(mode='json', exclude_none=True)
        # 이전 브라우저가 이미 저장한 업로드를 재시도할 때도 같은 해시를 사용한다.
        canonical_payload = {k: v for k, v in payload.items()
                             if k not in {'orientation', 'completion_reason'} or k in record.model_fields_set}
        canonical = json.dumps(canonical_payload, sort_keys=True, ensure_ascii=False).encode()
        digest = hashlib.sha256(canonical)
        folder = Path(tempfile.mkdtemp(prefix='upload-', dir=store.root))
        destination = store.root / 'captures' / capture_id
        ext = 'mp4' if record.mime_type.startswith('video/mp4') else 'webm'
        filename = 'video.' + ext
        try:
            size = 0
            header = b''
            with (folder / filename).open('wb') as out:
                while chunk := video.file.read(1024 * 1024):
                    if not header: header = chunk[:32]
                    size += len(chunk)
                    if size > 100 * 1024 * 1024:
                        raise HTTPException(413, '영상은 100MB까지 저장할 수 있습니다.')
                    digest.update(chunk); out.write(chunk)
            valid = header.startswith(b'\x1a\x45\xdf\xa3') if ext == 'webm' else header[4:8] == b'ftyp'
            if size < 32 or not valid:
                raise HTTPException(422, '영상 파일을 읽을 수 없습니다. 다시 촬영해 주세요.')
            payload['analysis'] = analyze(record)
            payload['created'] = datetime.now(timezone.utc).isoformat()
            payload['revision'] = os.environ.get('APP_REVISION', 'local')
            payload['video_file'] = filename
            serialized = json.dumps(payload, ensure_ascii=False, allow_nan=False)
            (folder / 'capture.json').write_text(serialized, encoding='utf-8')
            # 배포 중 두 프로세스가 같은 ID를 받더라도 DB 쓰기 잠금으로 순서를 정한다.
            with store.connect() as conn:
                conn.execute('BEGIN IMMEDIATE')
                row = conn.execute('SELECT record,digest FROM captures WHERE id=?', (capture_id,)).fetchone()
                old, previous_digest = (json.loads(row['record']), row['digest']) if row else (None, None)
                if old:
                    if previous_digest != digest.hexdigest():
                        raise HTTPException(409, '같은 촬영 ID에 다른 기록이 있습니다.')
                    return JSONResponse(old, status_code=200)
                if destination.exists():
                    raise HTTPException(409, '같은 ID의 촬영 파일이 있습니다.')
                folder.rename(destination)
                try:
                    conn.execute('INSERT INTO captures VALUES (?,?,?,?)',
                                 (capture_id, payload['created'], digest.hexdigest(), serialized))
                    conn.commit()
                except Exception:
                    shutil.rmtree(destination)
                    raise
                return JSONResponse(payload, status_code=201)
        finally:
            if folder.exists(): shutil.rmtree(folder)

    @app.get('/api/cues/{kind}.wav')
    def cue(kind: str):
        if kind not in ('slow', 'fast'):
            raise HTTPException(404, '안내음을 찾을 수 없습니다.')
        path = store.root / (kind + '.wav')
        with save_lock:
            if not path.exists():
                run_core('wav', path=str(path), frequency=260 if kind == 'slow' else 660, duration=.16)
        return FileResponse(path, media_type='audio/wav')

    @app.post('/api/captures/{capture_id}/advice')
    def advice(capture_id: UUID):
        record = get_capture(capture_id)
        with advice_lock:
            if capture_id in advice_cache:
                return advice_cache[capture_id]
            pending = advice_pending.get(capture_id)
            start_request = pending is None
            if start_request:
                pending = advice_pending[capture_id] = Future()
        # 같은 촬영의 동시 요청만 진행 중인 결과를 기다린다.
        if not start_request:
            return pending.result()
        try:
            result = AdviceService(store).generate(record)
            if result['source'] == 'llm':
                with advice_lock:
                    advice_cache[capture_id] = result
            pending.set_result(result)
            return result
        except BaseException as error:
            pending.set_exception(error)
            raise
        finally:
            with advice_lock:
                del advice_pending[capture_id]

    @app.get('/api/metrics')
    def metrics():
        return store.counters()

    if Path('static').is_dir():
        app.mount('/', StaticFiles(directory='static', html=True), name='static')
    return app


app = create_app()
