"""원본 영상에서 구도 조언에 쓸 대표 장면을 작게 추출한다."""
import base64
import json
import math
from pathlib import Path
import subprocess
import time
from uuid import UUID


_FORMATS = 'matroska,webm,mov,mp4,m4a,3gp,3g2,mj2'
_BUDGET = 10.0
_MAX_JPEG = 500_000


def _number(value, default=None):
    try:
        value = float(value)
        return value if math.isfinite(value) else default
    except (ValueError, TypeError):
        return default


def select_frame_times(record, duration):
    """처음·중간·끝과 속도 변화가 가장 큰 지점을 영상 시각으로 고른다."""
    duration = _number(duration)
    if duration is None or duration <= 0:
        return []
    times = [0., duration / 2, max(0., duration - .1)]
    analysis = record.get('analysis') or {}
    offset = _number(record.get('media_offset'), 0.)
    target = _number(analysis.get('target_speed'), 0.)
    largest, change_time = max(2., abs(target) * .2), None
    segments = analysis.get('segments') or []
    for a, b in zip(segments, segments[1:]):
        start, end = _number(b.get('start')), _number(a.get('end'))
        before, after = _number(a.get('speed')), _number(b.get('speed'))
        if None in (start, end, before, after) or abs(start - end) > .25:
            continue
        t = start + offset
        if 0 <= t < duration and abs(after - before) > largest:
            largest, change_time = abs(after - before), t
    if change_time is not None:
        times.append(change_time)
    selected = []
    for t in sorted(times):
        if not selected or t - selected[-1] >= .2:
            selected.append(t)
    return selected[:4]


def _run(args, deadline, limit):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('frame extraction budget exhausted')
    return subprocess.run(args, check=True, capture_output=True,
                          timeout=min(limit, remaining)).stdout


def _probe(source, deadline):
    # 브라우저 WebM에는 길이 헤더가 없어서 영상 패킷의 시각으로 길이를 구한다.
    raw = _run(['ffprobe', '-v', 'error', '-protocol_whitelist', 'file',
                '-format_whitelist', _FORMATS, '-select_streams', 'v:0',
                '-read_intervals', '%+#32000', '-show_entries',
                'stream=width,height:packet=pts_time,duration_time', '-of', 'json', str(source)],
               deadline, 3.)
    data = json.loads(raw)
    streams = data.get('streams') or []
    if not streams:
        raise ValueError('no video stream')
    width, height = streams[0].get('width', 0), streams[0].get('height', 0)
    if min(width, height) < 16 or max(width, height) > 4096 or width * height > 4096 * 2160:
        raise ValueError('unsupported frame size')
    packets = []
    for packet in data.get('packets') or []:
        pts = _number(packet.get('pts_time'))
        length = _number(packet.get('duration_time'), 0.)
        if pts is not None:
            packets.append((pts, min(.2, max(0., length))))
    if not packets:
        raise ValueError('no video packets')
    first = min(p[0] for p in packets)
    last = max(p[0] for p in packets)
    end = max(p[0] + p[1] for p in packets)
    if end <= last:
        ordered = sorted(set(p[0] for p in packets))
        end = last + (min(.2, ordered[-1] - ordered[-2]) if len(ordered) > 1 else 1 / 30)
    duration = end - first
    if not 0 < duration <= 125:
        raise ValueError('unsupported video span')
    return duration, max(0., last - first)


def extract_coaching_frames(record, root):
    """최대 네 장의 JPEG를 메모리로 반환하며 원본 파일은 바꾸지 않는다."""
    deadline = time.monotonic() + _BUDGET
    frames = []
    try:
        capture_id = str(UUID(str(record['id'])))
        filename = record['video_file']
        if filename not in ('video.mp4', 'video.webm'):
            return []
        root = Path(root).resolve()
        captures = (root / 'captures').resolve()
        folder = (captures / capture_id).resolve()
        source = (folder / filename).resolve()
        if (not captures.is_relative_to(root) or folder.parent != captures or
                source.parent != folder or not source.is_file() or source.stat().st_size > 100 * 1024 * 1024):
            return []
        duration, last_frame = _probe(source, deadline)
        selected = []
        for t in select_frame_times(record, duration):
            t = min(t, last_frame)
            if not selected or t - selected[-1] >= .1:
                selected.append(t)
        for t in selected:
            # 자동 회전 후의 비율을 유지하며 모델에 보낼 이미지를 640px 안에 맞춘다.
            scale = "scale=w='trunc(iw*min(1,640/max(iw,ih))/2)*2':h=-2"
            jpeg = _run(['ffmpeg', '-nostdin', '-v', 'error', '-protocol_whitelist', 'file',
                         '-format_whitelist', _FORMATS, '-threads', '1', '-ss', f'{t:.6f}',
                         '-i', str(source), '-map', '0:v:0', '-an', '-sn', '-dn',
                         '-frames:v', '1', '-vf', scale, '-q:v', '6', '-c:v', 'mjpeg',
                         '-threads', '1', '-f', 'image2pipe', 'pipe:1'], deadline, 2.)
            if not (jpeg.startswith(b'\xff\xd8') and jpeg.endswith(b'\xff\xd9') and len(jpeg) <= _MAX_JPEG):
                continue
            frames.append({'id': f'frame{len(frames) + 1}', 'time': round(t, 4),
                           'data_url': 'data:image/jpeg;base64,' + base64.b64encode(jpeg).decode('ascii')})
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError, TimeoutError):
        pass
    return frames
