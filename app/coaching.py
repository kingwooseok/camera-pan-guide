"""센서에서 관측한 움직임을 촬영 연습에 쓸 근거로 묶는다."""
import math


MAX_GAP = .25
WINDOW = .5


def _finite(value):
    return isinstance(value, (int, float)) and math.isfinite(value)


def _vector(value):
    return isinstance(value, (list, tuple)) and len(value) == 3 and all(map(_finite, value))


def _speed_intervals(analysis):
    """실제 시각 간격을 쓰고 표본 공백을 넘어 값을 잇지 않는다."""
    points = analysis.get('points', [])
    intervals = []
    if points:
        for a, b in zip(points, points[1:]):
            start, end, va, vb = a.get('t'), b.get('t'), a.get('fit'), b.get('fit')
            if (all(map(_finite, [start, end, va, vb])) and 0 < end - start <= MAX_GAP + 1e-9
                    and not b.get('break_before', False)):
                intervals.append((start, end, (va + vb) / 2))
    else:
        # 초기 저장 형식에는 분석 구간만 남아 있을 수 있다.
        for segment in analysis.get('segments', []):
            start, end, speed = (segment.get(k) for k in ('start', 'end', 'speed'))
            if all(map(_finite, [start, end, speed])) and end > start:
                intervals.append((start, end, speed))
    return intervals


def _weighted_median(values):
    half = sum(weight for _, weight in values) / 2
    total = 0
    for value, weight in sorted(values):
        total += weight
        if total >= half - 1e-9:
            return value
    return 0


def _windows(intervals):
    """시간 가중 중앙값으로 단발성 센서 튐의 영향을 줄인다."""
    windows = []
    if not intervals:
        return windows
    origin = intervals[0][0]
    bins = {}
    for start, end, value in intervals:
        cursor = start
        while cursor < end - 1e-9:
            index = int(math.floor((cursor - origin + 1e-9) / WINDOW))
            boundary = min(end, origin + (index + 1) * WINDOW)
            bins.setdefault(index, []).append((value, boundary - cursor))
            cursor = boundary
    for index, values in sorted(bins.items()):
        duration = sum(weight for _, weight in values)
        if duration >= .3 - 1e-9:
            windows.append((origin + index * WINDOW, duration, _weighted_median(values)))
    return windows


def _runs(intervals, predicate):
    runs = []
    for interval in intervals:
        start, end, va = interval[:3]
        vb = interval[3] if len(interval) == 4 else va
        # 움직임의 지속은 양 끝 표본이 뒷받침하는 구간만 센다.
        if not predicate(va) or not predicate(vb):
            continue
        energy = (va * va + vb * vb) / 2 * (end - start)
        if runs and abs(runs[-1]['end'] - start) < 1e-7:
            runs[-1]['end'] = end
            runs[-1]['energy'] += energy
        else:
            runs.append({'start': start, 'end': end, 'energy': energy})
    return runs


def _motion_intervals(record):
    calibration = record.get('calibration', {})
    axis, bias = calibration.get('axis'), calibration.get('bias')
    axis_valid = _vector(axis) and _vector(bias)
    norm = math.sqrt(sum(v * v for v in axis)) if axis_valid else 0
    axis_valid = axis_valid and .99 <= norm <= 1.01
    if axis_valid:
        axis = [v / norm for v in axis]

    def perpendicular(sample):
        values = [sample.get(k) for k in ('alpha', 'beta', 'gamma')]
        if not axis_valid or not _vector(values):
            return None
        corrected = [v - b for v, b in zip(values, bias)]
        projection = sum(v * a for v, a in zip(corrected, axis))
        return math.sqrt(max(0, sum(v * v for v in corrected) - projection * projection))

    def acceleration(sample):
        values = sample.get('acceleration')
        return math.sqrt(sum(v * v for v in values)) if _vector(values) else None

    off_axis, linear = [], []
    samples = record.get('samples', [])
    observed, gaps = 0, 0
    for a, b in zip(samples, samples[1:]):
        start, end = a.get('t'), b.get('t')
        if not all(map(_finite, [start, end])) or end <= start:
            continue
        if end - start > MAX_GAP + 1e-9:
            gaps += 1
            continue
        observed += end - start
        for measure, collection in ((perpendicular, off_axis), (acceleration, linear)):
            va, vb = measure(a), measure(b)
            if va is not None and vb is not None:
                # 원래 두 표본을 보존해 단발성 튐과 지속 움직임을 나눈다.
                collection.append((start, end, va, vb))
    return off_axis, linear, observed, gaps


def _duration(intervals):
    return sum(interval[1] - interval[0] for interval in intervals)


def build_coaching_evidence(record):
    """회전 속도·축 바깥 회전·가속도에서 실제 관측한 구간만 제시한다."""
    analysis = record.get('analysis', {})
    target = analysis.get('target_speed', 0)
    target = target if _finite(target) and target > 0 else 0
    intervals = _speed_intervals(analysis)
    observed = _duration(intervals)
    start, end = (intervals[0][0], intervals[-1][1]) if intervals else (0, 0)
    mean = sum((b - a) * speed for a, b, speed in intervals) / observed if observed else 0
    windows = _windows(intervals)
    window_time = sum(weight for _, weight, _ in windows)
    center = sum(weight * value for _, weight, value in windows) / window_time if window_time else 0
    variance = sum(weight * (value - center) ** 2 for _, weight, value in windows) / window_time if window_time else 0
    cv = math.sqrt(variance) / max(abs(center), target * .25, 1)
    low = min((v for _, _, v in windows), default=mean)
    high = max((v for _, _, v in windows), default=mean)

    off_axis, acceleration, sensor_time, detected_gaps = _motion_intervals(record)
    duration = record.get('duration', end - start)
    duration = duration if _finite(duration) and duration > 0 else max(end - start, observed)
    coverage = analysis.get('coverage_percent', 100 * observed / duration if duration else 0)
    coverage = min(100, max(0, coverage)) if _finite(coverage) else 0
    if record.get('samples'):
        coverage = min(coverage, 100 * sensor_time / duration if duration else 0)
    gaps = analysis.get('gap_count', 0)
    gaps = max(detected_gaps, int(gaps)) if _finite(gaps) else detected_gaps
    axis_time, acceleration_time = _duration(off_axis), _duration(acceleration)
    quality = {'coverage_percent': round(coverage, 2), 'gap_count': gaps,
               'axis_available': axis_time >= .4 - 1e-9,
               'acceleration_available': acceleration_time >= .4 - 1e-9,
               'acceleration_coverage_percent': round(min(100, 100 * acceleration_time / duration), 2) if duration else 0}
    summary = {'target_speed': target, 'observed_duration': observed, 'mean_speed': mean, 'speed_cv': cv}
    findings = []

    def add(kind, a, b, observation, metrics, techniques):
        findings.append({'id': 'f_' + kind, 'kind': kind, 'start': a, 'end': b,
                         'observation': observation, 'metrics': metrics, 'allowed_techniques': techniques})

    if observed < .5 or coverage < 90 or gaps:
        text = (f'센서 기록에 공백 {gaps}곳이 있고 관측 비율은 {coverage:.0f}%입니다.' if gaps else
                f'분석 가능한 회전 기록은 {observed:.1f}초이며 관측 비율은 {coverage:.0f}%입니다.')
        add('insufficient', start, end, text, {'coverage_percent': coverage, 'gap_count': gaps}, ['recalibrate'])

    # 수치는 움직임을 검토할 구간을 고르는 기준이며 자세나 화질을 판정하지 않는다.
    cross_runs = [r for r in _runs(off_axis, lambda v: v >= max(4, target * .25))
                  if r['end'] - r['start'] >= .5 - 1e-9]
    if quality['axis_available'] and cross_runs:
        longest = max(cross_runs, key=lambda r: r['end'] - r['start'])
        dt = longest['end'] - longest['start']
        add('off_axis', longest['start'], longest['end'],
            f"{longest['start']:.1f}~{longest['end']:.1f}초에 보정한 회전축 바깥 움직임이 {dt:.1f}초 이어졌습니다.",
            {'duration': dt, 'rms_deg_s': math.sqrt(longest['energy'] / dt)}, ['support_phone', 'body_turn'])

    impact_runs = [r for r in _runs(acceleration, lambda v: v >= 3)
                   if r['end'] - r['start'] >= .08 - 1e-9]
    impact_time = sum(r['end'] - r['start'] for r in impact_runs)
    if quality['acceleration_available'] and impact_runs and (
            max(r['end'] - r['start'] for r in impact_runs) >= .35 - 1e-9
            or len(impact_runs) >= 3 and impact_time >= .3 - 1e-9):
        add('impact', impact_runs[0]['start'], impact_runs[-1]['end'],
            f"중력을 제외한 이동 가속도가 크게 측정된 구간이 {len(impact_runs)}곳, 합계 {impact_time:.1f}초입니다.",
            {'duration': impact_time, 'event_count': len(impact_runs),
             'rms_m_s2': math.sqrt(sum(r['energy'] for r in impact_runs) / impact_time)},
            ['support_phone', 'rehearse_path', 'body_turn'])

    for kind, predicate, minimum, techniques in (
            ('reversal', lambda v: v < -.5, .25, ['keep_heading', 'rehearse_path']),
            ('pause', lambda v: abs(v) <= max(1, target * .1), .5, ['follow_through', 'rehearse_path'])):
        runs = [r for r in _runs(intervals, predicate) if r['end'] - r['start'] >= minimum - 1e-9]
        if runs:
            longest = max(runs, key=lambda r: r['end'] - r['start'])
            dt = longest['end'] - longest['start']
            label = '설정한 방향과 반대 방향의 회전이' if kind == 'reversal' else '회전이 거의 멈춘 상태가'
            add(kind, longest['start'], longest['end'],
                f"{longest['start']:.1f}~{longest['end']:.1f}초에 {label} {dt:.1f}초 이어졌습니다.",
                {'duration': dt, 'event_count': len(runs)}, techniques)

    if len(windows) >= 3 and window_time >= 1.2 and cv >= .22 and high - low >= max(4, target * .3):
        add('pace_variation', start, end,
            f'관측 구간별 대표 회전 속도가 {low:.1f}~{high:.1f}°/s로 바뀌었습니다.',
            {'speed_cv': cv, 'low_deg_s': low, 'high_deg_s': high},
            ['body_turn', 'rehearse_path', 'soften_start', 'follow_through'])

    if not findings:
        if observed >= .5 and len(windows) >= 2:
            add('steady', start, end,
                f'관측 구간의 대표 회전 속도가 {low:.1f}~{high:.1f}°/s 범위로 유지됐습니다.',
                {'mean_speed': mean, 'speed_cv': cv}, ['keep_setup'])
        else:
            add('insufficient', start, end, '연습 방법을 고를 만큼 연속된 회전 기록이 모이지 않았습니다.',
                {'observed_duration': observed}, ['recalibrate'])
    return {'quality': quality, 'findings': findings, 'summary': summary}
