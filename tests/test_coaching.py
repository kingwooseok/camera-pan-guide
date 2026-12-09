import json
import math

import pytest

from app.coaching import build_coaching_evidence


def take(speeds, *, dt=.1, transverse=0, axis=(1, 0, 0), bias=(0, 0, 0)):
    samples = []
    points = []
    for i, speed in enumerate(speeds):
        # Orthogonal component is on gamma for both tested pan axes.
        vector = [speed * a + b for a, b in zip(axis, bias)]
        vector[2] += transverse if isinstance(transverse, (int, float)) else transverse[i]
        samples.append(dict(t=i * dt, alpha=vector[0], beta=vector[1], gamma=vector[2]))
        points.append(dict(t=i * dt, fit=speed, break_before=False))
    return {'id': 'coaching-test', 'duration': (len(speeds) - 1) * dt,
            'target_angle': 90, 'target_duration': 6, 'direction': 'right',
            'calibration': {'axis': list(axis), 'bias': list(bias)}, 'samples': samples,
            'analysis': {'target_speed': 15, 'coverage_percent': 100, 'gap_count': 0,
                         'points': points, 'segments': []}}


def finding(result, kind):
    return next(item for item in result['findings'] if item['kind'] == kind)


def test_even_pan_keeps_setup_without_inventing_posture_or_shake():
    result = build_coaching_evidence(take([15] * 41))
    assert [item['kind'] for item in result['findings']] == ['steady']
    assert finding(result, 'steady')['allowed_techniques'] == ['keep_setup']
    assert result['summary']['mean_speed'] == pytest.approx(15)
    assert result['summary']['speed_cv'] == pytest.approx(0)
    assert '팔' not in finding(result, 'steady')['observation']
    assert '화질' not in json.dumps(result, ensure_ascii=False)


def test_repeated_pace_changes_offer_a_whole_body_turn_and_rehearsal():
    result = build_coaching_evidence(take([8] * 11 + [24] * 10 + [8] * 10 + [24] * 10))
    item = finding(result, 'pace_variation')
    assert {'body_turn', 'rehearse_path'} <= set(item['allowed_techniques'])
    assert item['metrics']['speed_cv'] > .3
    assert '속도' in item['observation']
    assert '흔들' not in item['observation']


def test_pause_and_reverse_are_sustained_measured_events():
    result = build_coaching_evidence(take([15] * 11 + [0] * 10 + [-5] * 10 + [15] * 10))
    pause = finding(result, 'pause')
    reverse = finding(result, 'reversal')
    assert pause['end'] - pause['start'] >= .5
    assert 'follow_through' in pause['allowed_techniques']
    assert 'keep_heading' in reverse['allowed_techniques']
    assert reverse['metrics']['duration'] >= .25


@pytest.mark.parametrize('axis', [(1, 0, 0), (0, 1, 0)])
def test_off_axis_motion_uses_calibrated_axis_and_subtracts_bias(axis):
    result = build_coaching_evidence(take([15] * 41, transverse=8, axis=axis, bias=(2, 3, 4)))
    item = finding(result, 'off_axis')
    assert item['metrics']['rms_deg_s'] == pytest.approx(8)
    assert 'support_phone' in item['allowed_techniques']
    assert '회전축 바깥' in item['observation']
    assert '흐려' not in item['observation']
    assert result['quality']['axis_available'] is True
    assert not any(item['kind'] == 'steady' for item in result['findings'])


def test_isolated_sensor_spikes_do_not_become_a_practice_diagnosis():
    rates = [15] * 41
    rates[20] = 100
    off_axis = [0] * 41
    off_axis[20] = 80
    result = build_coaching_evidence(take(rates, transverse=off_axis))
    assert not {'off_axis', 'pace_variation'} & {item['kind'] for item in result['findings']}


def test_time_weighted_summary_is_not_changed_by_dense_samples():
    record = take([10] * 21)
    times = [i / 100 for i in range(101)] + [1 + i / 10 for i in range(1, 11)]
    record['samples'] = [{'t': t, 'alpha': 10 + 10 * t, 'beta': 0, 'gamma': 0} for t in times]
    record['analysis']['points'] = [{'t': t, 'fit': 10 + 10 * t, 'break_before': False} for t in times]
    result = build_coaching_evidence(record)
    assert result['summary']['mean_speed'] == pytest.approx(20)
    assert result['summary']['observed_duration'] == pytest.approx(2)


def test_sensor_gap_is_excluded_and_cannot_be_presented_as_steady():
    record = take([15] * 41)
    record['samples'] = [s for s in record['samples'] if s['t'] <= 1 or s['t'] >= 2]
    record['analysis']['points'] = [p for p in record['analysis']['points'] if p['t'] <= 1 or p['t'] >= 2]
    record['analysis'].update(coverage_percent=75, gap_count=1)
    result = build_coaching_evidence(record)
    assert result['summary']['observed_duration'] == pytest.approx(3)
    assert result['quality']['gap_count'] == 1
    assert 'recalibrate' in finding(result, 'insufficient')['allowed_techniques']
    assert not any(item['kind'] == 'steady' for item in result['findings'])


def test_old_segment_only_record_remains_supported_without_axis_claim():
    record = {'id': 'old-take', 'analysis': {'target_speed': 15, 'segments': [
        {'id': 's1', 'start': 0, 'end': 1, 'speed': 6, 'state': 'slow'},
        {'id': 's2', 'start': 1, 'end': 2, 'speed': 24, 'state': 'fast'},
        {'id': 's3', 'start': 2, 'end': 3, 'speed': 6, 'state': 'slow'}]}}
    result = build_coaching_evidence(record)
    assert finding(result, 'pace_variation')
    assert result['quality']['axis_available'] is False
    assert not any(item['kind'] == 'off_axis' for item in result['findings'])


def test_empty_record_has_finite_quality_and_no_false_performance_claim():
    result = build_coaching_evidence({'id': 'empty', 'analysis': {'target_speed': 15, 'segments': []}})
    assert [item['kind'] for item in result['findings']] == ['insufficient']
    json.dumps(result, allow_nan=False)
    assert math.isfinite(result['summary']['mean_speed'])


def test_sustained_linear_acceleration_supports_motion_advice_without_axis_claim():
    record = take([15] * 41)
    for sample in record['samples']:
        sample['acceleration'] = [4 if 1 <= sample['t'] <= 2 else 0, 0, 0]
    result = build_coaching_evidence(record)
    item = finding(result, 'impact')
    assert item['metrics']['duration'] >= .5
    assert item['metrics']['rms_m_s2'] > 3
    assert 'support_phone' in item['allowed_techniques']
    assert result['quality']['acceleration_available'] is True
    assert result['quality']['acceleration_coverage_percent'] == pytest.approx(100)
    assert not any(word in item['observation'] for word in ['상하', '걷', '발', '흐려'])


def test_repeated_acceleration_pulses_are_evidence_but_single_spike_is_not():
    record = take([15] * 61, dt=.05)
    for sample in record['samples']:
        t = sample['t']
        sample['acceleration'] = [0, 0, 4 if any(start <= t <= start + .15 for start in [.5, 1.5, 2.5]) else 0]
    result = build_coaching_evidence(record)
    assert finding(result, 'impact')['metrics']['event_count'] >= 3
    for sample in record['samples']:
        sample['acceleration'] = [0, 0, 20 if sample['t'] == 1.5 else 0]
    assert not any(item['kind'] == 'impact' for item in build_coaching_evidence(record)['findings'])


@pytest.mark.parametrize('acceleration', [None, [None, None, None]])
def test_missing_acceleration_does_not_create_a_motion_diagnosis(acceleration):
    record = take([15] * 41)
    for i, sample in enumerate(record['samples']):
        if i % 2:
            sample['acceleration'] = acceleration
    result = build_coaching_evidence(record)
    assert result['quality']['acceleration_available'] is False
    assert result['quality']['acceleration_coverage_percent'] == 0
    assert not any(item['kind'] == 'impact' for item in result['findings'])


def test_acceleration_gap_is_not_counted_as_sustained_movement():
    record = take([15] * 41)
    for sample in record['samples']:
        sample['acceleration'] = [0, 0, 4] if sample['t'] in [1, 2] else None
    result = build_coaching_evidence(record)
    assert result['quality']['acceleration_available'] is False
    assert not any(item['kind'] == 'impact' for item in result['findings'])


@pytest.mark.parametrize('dt', [.05, .1, .2, .25])
def test_single_motion_spike_is_rejected_at_every_supported_sample_interval(dt):
    record = take([15] * 21, dt=dt)
    for index, sample in enumerate(record['samples']):
        sample['gamma'] = 80 if index == 10 else 0
        sample['acceleration'] = [20 if index == 10 else 0, 0, 0]
    result = build_coaching_evidence(record)
    assert result['quality']['axis_available'] is True
    assert result['quality']['acceleration_available'] is True
    assert not {'off_axis', 'impact'} & {item['kind'] for item in result['findings']}


@pytest.mark.parametrize('kind,metric', [('off_axis', 'rms_deg_s'), ('impact', 'rms_m_s2')])
def test_motion_rms_integrates_squared_sample_values_before_taking_root(kind, metric):
    record = take([15] * 21)
    for index, sample in enumerate(record['samples']):
        magnitude = 4 if index % 2 == 0 else 20
        sample['gamma'] = magnitude
        sample['acceleration'] = [magnitude, 0, 0]
    result = build_coaching_evidence(record)
    assert finding(result, kind)['metrics'][metric] == pytest.approx(math.sqrt((4 ** 2 + 20 ** 2) / 2))
