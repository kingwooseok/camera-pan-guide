import json
import os
import subprocess

from app.models import Capture


def run_core(operation, **values):
    completed = subprocess.run(
        [os.environ.get('PAN_CORE', 'build/pan_core')],
        input=json.dumps({'operation': operation, **values}, allow_nan=False),
        text=True, capture_output=True, check=True, timeout=15,
    )
    return json.loads(completed.stdout)


def analyze(capture):
    """원본 회전 값을 보정한 뒤 C++ 수치 코어로 분석한다."""
    record = capture if isinstance(capture, Capture) else Capture.model_validate(capture)
    sign = 1 if record.direction == 'right' else -1
    bias, axis = record.calibration.bias, record.calibration.axis
    rates = [sign * sum((v - b) * a for v, b, a in zip((s.alpha, s.beta, s.gamma), bias, axis))
             for s in record.samples]
    result = run_core('series', times=[s.t for s in record.samples], values=rates,
                      target=record.target_angle / record.target_duration, duration=record.duration)
    result['angle_error'] = result['angle'] - record.target_angle
    result['segments'] = segments(result['points'], result['target_speed'])
    return result


def segments(points, target):
    """같은 속도 상태가 이어지는 구간을 묶는다."""
    result = []
    for a, b in zip(points, points[1:]):
        if b['break_before'] or a['fit'] is None or b['fit'] is None:
            continue
        speed = (a['fit'] + b['fit']) / 2
        tolerance = 1e-8 * max(1, target)
        state = 'reverse' if speed < -.5 else 'slow' if speed < target * .8 - tolerance else 'fast' if speed > target * 1.2 + tolerance else 'steady'
        dt = b['t'] - a['t']
        if result and result[-1]['state'] == state and abs(result[-1]['end'] - a['t']) < 1e-6:
            item = result[-1]
            old_dt = item['end'] - item['start']
            item['speed'] = (item['speed'] * old_dt + speed * dt) / (old_dt + dt)
            item['end'] = b['t']
        else:
            result.append({'id': 's' + str(len(result) + 1), 'start': a['t'], 'end': b['t'],
                           'speed': speed, 'state': state})
    return result
