import base64
import json
from pathlib import Path
import shutil
import subprocess
from uuid import uuid4

import pytest

from app.coaching_frames import extract_coaching_frames, select_frame_times


def record():
    return {'id': str(uuid4()), 'duration': 4, 'media_offset': .25,
            'video_file': 'video.mp4', 'analysis': {'target_speed': 15, 'segments': [
                {'start': 0, 'end': 1, 'speed': 10},
                {'start': 1, 'end': 3, 'speed': 25},
                {'start': 3, 'end': 4, 'speed': 24}]}}


def test_representatives_include_original_video_times_and_largest_pace_change():
    times = select_frame_times(record(), 4)
    assert times == pytest.approx([0, 1.25, 2, 3.9])
    assert len(times) <= 4


def test_close_frames_are_not_repeated_and_out_of_video_events_are_excluded():
    take = record()
    take['media_offset'] = 1
    take['analysis']['segments'][0]['end'] = 1
    take['analysis']['segments'][1]['start'] = 1
    assert select_frame_times(take, 4) == pytest.approx([0, 2, 3.9])
    assert select_frame_times(take, .05) == [0]
    for duration in [0, -1, float('nan'), float('inf')]:
        assert select_frame_times(take, duration) == []


def test_missing_video_never_launches_media_tools(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('No media process for a missing file')
    monkeypatch.setattr(subprocess, 'run', forbidden)
    assert extract_coaching_frames(record(), tmp_path) == []


@pytest.mark.parametrize('field,value', [('id', '../../elsewhere'), ('video_file', '../../outside.mp4'),
                                        ('video_file', 'https://example.com/video.mp4')])
def test_record_paths_cannot_escape_the_capture_folder(tmp_path, monkeypatch, field, value):
    take = record()
    folder = tmp_path / 'captures' / take['id']
    folder.mkdir(parents=True)
    (folder / 'video.mp4').write_bytes(b'fixture')
    take[field] = value
    def forbidden(*args, **kwargs):
        raise AssertionError('Unsafe path must not be opened')
    monkeypatch.setattr(subprocess, 'run', forbidden)
    assert extract_coaching_frames(take, tmp_path) == []


def test_probe_timeout_is_a_usable_no_image_result(tmp_path, monkeypatch):
    take = record()
    folder = tmp_path / 'captures' / take['id']
    folder.mkdir(parents=True)
    (folder / 'video.mp4').write_bytes(b'fixture')
    def timeout(args, **kwargs):
        assert 0 < kwargs['timeout'] <= 10
        raise subprocess.TimeoutExpired(args, kwargs['timeout'])
    monkeypatch.setattr(subprocess, 'run', timeout)
    assert extract_coaching_frames(take, tmp_path) == []


@pytest.mark.parametrize('shape,live', [('800x450', False), ('450x800', True)])
def test_actual_jpeg_frames_preserve_orientation_and_original(tmp_path, shape, live):
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        pytest.skip('FFmpeg is provided by the test Docker image')
    take = record()
    take.update(duration=2, video_file='video.webm' if live else 'video.mp4')
    folder = tmp_path / 'captures' / take['id']
    folder.mkdir(parents=True)
    source = folder / take['video_file']
    encoding = ['-c:v', 'libvpx', '-live', '1'] if live else ['-c:v', 'libx264', '-pix_fmt', 'yuv420p']
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                    f'testsrc2=size={shape}:rate=8:duration=2', *encoding, str(source)], check=True)
    original = source.read_bytes()
    result = extract_coaching_frames(take, tmp_path)
    assert 3 <= len(result) <= 4
    assert len({f['id'] for f in result}) == len(result)
    assert all(0 <= f['time'] < 2 for f in result)
    for frame in result:
        assert frame['data_url'].startswith('data:image/jpeg;base64,')
        jpeg = base64.b64decode(frame['data_url'].split(',', 1)[1], validate=True)
        assert jpeg.startswith(b'\xff\xd8') and jpeg.endswith(b'\xff\xd9')
        probe = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=width,height',
                                '-of', 'json', 'pipe:0'], input=jpeg, capture_output=True, check=True)
        info = json.loads(probe.stdout)['streams'][0]
        width, height = info['width'], info['height']
        expected_w, expected_h = map(int, shape.split('x'))
        assert max(width, height) <= 640
        assert width / height == pytest.approx(expected_w / expected_h, abs=.02)
    assert source.read_bytes() == original
    assert list(folder.iterdir()) == [source]
