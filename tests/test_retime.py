"""카메라 센서의 각도와 보정된 MP4의 실제 프레임 시각을 검산한다."""
import json
import subprocess

import pytest

from app.retime import build_timeline, render_corrected


def record(knots, target=90, duration=6, offset=0):
    return {'target_angle': target, 'target_duration': duration, 'duration': knots[-1][0],
            'media_offset': offset, 'analysis': {'coverage_percent': 100, 'gap_count': 0,
            'points': [{'t': t, 'angle': a} for t, a in knots]}}


@pytest.mark.parametrize('end', [4, 9])
def test_target_angle_finishes_fast_and_slow_takes_at_six_seconds(end):
    timeline = build_timeline(record([(0, 0), (end, 90)]))
    assert timeline.output_time(end) == pytest.approx(6)
    assert timeline.reached_target


def test_variable_speed_uses_angle_and_recorder_offset():
    timeline = build_timeline(record([(0, 0), (2, 60), (6, 90), (7, 110)], offset=.15))
    assert timeline.output_time(.15) == 0
    assert timeline.output_time(2.15) == pytest.approx(4, abs=.1)
    assert timeline.end == pytest.approx(6.15)


def test_reversals_remain_monotone_and_early_stop_reports_actual_angle():
    timeline = build_timeline(record([(0, 0), (1, 25), (2, 10), (3, 25), (5, 58)]))
    times = [timeline.output_time(n/8) for n in range(41)]
    assert times == sorted(times)
    assert not timeline.reached_target and timeline.observed_angle == pytest.approx(58)
    assert times[-1] == pytest.approx(6)


def test_gap_retimes_by_duration_without_claiming_measured_target():
    take = record([(0, 0), (3, 80), (6, 90)])
    take['analysis'].update(coverage_percent=60, gap_count=1)
    timeline = build_timeline(take)
    assert timeline.mode == 'duration' and not timeline.reached_target
    assert timeline.output_time(3) == pytest.approx(3)


@pytest.mark.parametrize('shape', ['96x64', '64x96'])
def test_mp4_frames_duration_orientation_and_interpolation(tmp_path, shape):
    width, height = map(int, shape.split('x'))
    source, dest = tmp_path/'source.mp4', tmp_path/'corrected.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i',
                    f'testsrc2=size={shape}:rate=8:duration=2','-c:v','libx264',
                    '-pix_fmt','yuv420p',str(source)],check=True)
    original = source.read_bytes()
    result = render_corrected(record([(0,0),(.5,60),(2,90)],duration=3), source, dest)
    info = json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams',
                                               '-of','json',str(dest)]))['streams'][0]
    assert (info['codec_name'], info['pix_fmt']) == ('h264','yuv420p')
    assert (info['width'], info['height']) == (width,height)
    assert info['avg_frame_rate'] == '30/1' and int(info['nb_frames']) == 90
    assert float(info['duration']) == pytest.approx(3,abs=.001)
    assert result['mode'] == 'angle' and result['reached_target']
    assert source.read_bytes() == original
    decoded = subprocess.check_output(['ffmpeg','-v','error','-i',str(dest),'-pix_fmt',
                                       'gray','-f','rawvideo','pipe:1'])
    frames = [decoded[i:i+width*height] for i in range(0,len(decoded),width*height)]
    # Eight source frames/sec stretch further during the quick first quarter.
    # Verify substantial luma changes between interpolated frames (not encoder noise).
    differences = [sum(abs(x-y) for x,y in zip(a,b))/len(a) for a,b in zip(frames,frames[1:])]
    assert sum(d>.35 for d in differences) > 16


def test_encoded_image_reaches_marker_at_its_angle_fraction(tmp_path):
    # The scene changes at 1 of 4 source seconds, when 2/3 of the pan is complete.
    # In the 3 s output it must therefore still be black at 1.5 s, white at 2.5 s.
    source, dest = tmp_path/'marker.webm', tmp_path/'marker.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=black:size=96x64:rate=20:duration=4',
                    '-vf',"drawbox=color=white:t=fill:enable='gte(t,1)'",'-c:v','libvpx',
                    str(source)],check=True)
    render_corrected(record([(0,0),(1,60),(4,90)],duration=3), source, dest)
    for t, white in [(1.5,False),(2.5,True)]:
        pixel = subprocess.check_output(['ffmpeg','-v','error','-ss',str(t),'-i',str(dest),
                                         '-frames:v','1','-vf','scale=1:1','-pix_fmt','gray','-f','rawvideo','pipe:1'])
        assert (pixel[0] > 128) == white
