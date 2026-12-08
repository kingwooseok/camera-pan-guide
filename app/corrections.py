"""공유 촬영 폴더에 보정 진행 상태와 완료 영상을 저장한다."""
import fcntl
import json
import logging
import shutil
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore

from app import retime

_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='video-correction')
_slots = BoundedSemaphore(4)
_active_states = {'queued', 'processing'}
_interrupted = {'state': 'failed', 'error': '보정이 중단됐습니다. 보정을 다시 시작해 주세요.'}


class CorrectionQueueFull(Exception):
    pass


def _try_lock(path):
    lock = path.open('a+b')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        return None
    except OSError:
        lock.close()
        raise
    return lock


def _read_status(folder):
    try:
        state = json.loads((folder / 'correction.json').read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'state': 'idle'}
    except ValueError:
        return _interrupted
    if not isinstance(state, dict) or state.get('state') not in _active_states | {'ready', 'failed'}:
        return _interrupted
    if state['state'] == 'ready' and not (folder / 'corrected.mp4').is_file():
        return _interrupted
    return state


def _write_status(folder, status):
    temporary = folder / '.correction.json.tmp'
    temporary.write_text(json.dumps(status, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    temporary.replace(folder / 'correction.json')


class Corrections:
    def __init__(self, root):
        self.root = root

    def folder(self, capture_id):
        return self.root / 'captures' / str(capture_id)

    def status(self, capture_id):
        folder = self.folder(capture_id)
        state = _read_status(folder)
        if state['state'] in _active_states | {'failed'}:
            lock = _try_lock(folder / '.correction.lock')
            if lock is not None:
                with lock:
                    state = _read_status(folder)
                    if state['state'] in _active_states:
                        return _interrupted
            elif state['state'] == 'failed':
                return {'state': 'processing'}
        return state

    def start(self, record):
        folder = self.folder(record['id'])
        lock = _try_lock(folder / '.correction.lock')
        if lock is None:
            state = _read_status(folder)
            return state if state['state'] in _active_states | {'ready'} else {'state': 'queued'}
        scheduled = False
        acquired_slot = False
        try:
            state = _read_status(folder)
            if state['state'] == 'ready':
                return state
            acquired_slot = _slots.acquire(blocking=False)
            if not acquired_slot:
                raise CorrectionQueueFull
            queued = {'state': 'queued'}
            _write_status(folder, queued)
            _worker.submit(self._run, record, folder, lock)
            scheduled = True
            return queued
        finally:
            if not scheduled:
                lock.close()
                if acquired_slot:
                    _slots.release()

    def _run(self, record, folder, lock):
        work = folder / '.correction-work'
        try:
            # 두 배포 컨테이너가 같은 볼륨을 쓰므로 인코더도 한 번에 하나만 돌린다.
            with (self.root / '.encoder.lock').open('a+b') as encoder_lock:
                fcntl.flock(encoder_lock, fcntl.LOCK_EX)
                _write_status(folder, {'state': 'processing'})
                shutil.rmtree(work, ignore_errors=True)
                work.mkdir()
                output = work / 'video.mp4'
                details = retime.render_corrected(record, folder / record['video_file'], output)
                output.replace(folder / 'corrected.mp4')
                shutil.rmtree(work, ignore_errors=True)
                _write_status(folder, {'state': 'ready', 'details': details,
                                       'download_url': f"/api/captures/{record['id']}/corrected-video"})
        except Exception as error:
            logging.getLogger(__name__).warning('Video correction failed (%s)', type(error).__name__)
            _write_status(folder, {'state': 'failed', 'error': '영상을 보정하지 못했습니다. 다시 시도해 주세요.'})
        finally:
            shutil.rmtree(work, ignore_errors=True)
            lock.close()
            _slots.release()
