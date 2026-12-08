import hashlib
import json
import os
import shutil
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from app.analysis import analyze, run_core
from app.models import Capture
from app.store import Store
from app.advice import AdviceService


def create_app(data_dir=None):
    app = FastAPI(title='Camera Pan Guide')
    store = Store(data_dir or os.environ.get('DATA_DIR', 'data'))
    app.state.store = store
    save_lock = threading.Lock()
    advice_lock = threading.Lock()
    advice_cache = {}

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
    def get_video(capture_id: UUID):
        record = get_capture(capture_id)
        return FileResponse(store.root / 'captures' / str(capture_id) / record['video_file'],
                            media_type=record['mime_type'].split(';')[0])

    @app.post('/api/captures')
    def save_capture(metadata: str = Form(...), video: UploadFile = File(...)):
        if len(metadata) > 3_000_000:
            raise HTTPException(413, '센서 기록이 너무 큽니다.')
        try:
            record = Capture.model_validate_json(metadata)
        except ValidationError:
            raise HTTPException(422, '촬영 설정과 센서 기록을 확인해 주세요. 보정 후 다시 촬영할 수 있습니다.')
        capture_id = str(record.id)
        payload = record.model_dump(mode='json')
        canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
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
            with save_lock:
                old, previous_digest = store.get(capture_id)
                if old:
                    if previous_digest != digest.hexdigest():
                        raise HTTPException(409, '같은 촬영 ID에 다른 기록이 있습니다.')
                    return JSONResponse(old, status_code=200)
                payload['analysis'] = analyze(record)
                payload['created'] = datetime.now(timezone.utc).isoformat()
                payload['revision'] = os.environ.get('APP_REVISION', 'local')
                payload['video_file'] = filename
                serialized = json.dumps(payload, ensure_ascii=False, allow_nan=False)
                (folder / 'capture.json').write_text(serialized, encoding='utf-8')
                if destination.exists():
                    raise HTTPException(409, '같은 ID의 촬영 파일이 있습니다.')
                folder.rename(destination)
                try:
                    with store.connect() as conn:
                        conn.execute('INSERT INTO captures VALUES (?,?,?,?)',
                                     (capture_id, payload['created'], digest.hexdigest(), serialized))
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
            if str(capture_id) not in advice_cache:
                result = AdviceService(store).generate(record)
                if result['source'] == 'llm': advice_cache[str(capture_id)] = result
                return result
            return advice_cache[str(capture_id)]

    @app.get('/api/metrics')
    def metrics():
        return store.counters()

    if Path('static').is_dir():
        app.mount('/', StaticFiles(directory='static', html=True), name='static')
    return app


app = create_app()
