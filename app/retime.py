"""회전각 진행률에 맞춰 원본 프레임의 시각을 바꾸고 동작 보간 영상을 만든다."""
from bisect import bisect_right
from dataclasses import dataclass
import json
import math
from pathlib import Path
import subprocess
import tempfile

FPS = 30


@dataclass
class Timeline:
    times: list
    mapped: list
    mode: str
    reached_target: bool
    observed_angle: float

    @property
    def end(self):
        return self.times[-1]

    def output_time(self, t):
        i = bisect_right(self.times, t) - 1
        if i < 0:
            return 0.
        if i >= len(self.times)-1:
            return self.mapped[-1]
        fraction = (t-self.times[i]) / (self.times[i+1]-self.times[i])
        return self.mapped[i] + fraction*(self.mapped[i+1]-self.mapped[i])


def build_timeline(record):
    out = float(record['target_duration'])
    goal, length, offset = (float(record[k]) for k in ('target_angle','duration','media_offset'))
    if not (2 <= out <= 30 and 0 < goal <= 360 and 0 < length <= 125 and abs(offset) <= 1):
        raise ValueError('보정할 촬영 시간과 각도를 확인해 주세요.')
    if length + offset <= max(offset,0):
        raise ValueError('영상과 센서 기록의 시간이 겹치지 않습니다.')
    a = record['analysis']
    times, angles = [], []
    frontier, reached = 0., False
    for p in a['points']:
        t, angle = float(p['t'])+offset, float(p['angle'])
        if not math.isfinite(angle) or not math.isfinite(t):
            raise ValueError('회전각을 읽을 수 없습니다.')
        if t < 0:
            continue
        if times and t <= times[-1]:
            raise ValueError('센서 시각 순서가 맞지 않습니다.')
        if times and frontier < goal and prev_angle < goal <= angle:
            # 바로 앞의 실제 각도에서 최초 도달 시각을 보간한다.
            t = times[-1] + (t-times[-1]) * (goal-prev_angle)/(angle-prev_angle)
            frontier, reached = goal, True
        else:
            frontier = max(frontier, angle)
        times.append(t)
        angles.append(frontier)
        prev_angle = angle
        if reached:
            break
    if (len(times) < 2 or a.get('gap_count',0) or a.get('coverage_percent',0)<90
            or frontier < 1 or times[-1]-times[0]<.1 or angles[0] >= frontier):
        return Timeline([max(offset,0),length+offset],[0.,out],'duration',False,frontier)
    start, end = times[0], times[-1]
    # 2%의 실제 시간 성분으로 정지·역회전 구간도 영상 순서를 유지한다.
    mapped = [out*(.98*(v-angles[0])/(frontier-angles[0]) + .02*(t-start)/(end-start))
              for t,v in zip(times,angles)]
    return Timeline(times,mapped,'angle',reached,frontier)


def _pts_expression(curve):
    # 미세한 센서 오차는 1/4 프레임 이하로 단순화한다. 복잡한 기록도 식 길이를 제한한다.
    ts, ys = curve.times, curve.mapped
    spans = [(0,len(ts)-1)]
    keep = {0,len(ts)-1}
    while spans and len(keep)<160:
        level = []
        for left,right in spans:
            if right-left<=1:
                continue
            slope=(ys[right]-ys[left])/(ts[right]-ts[left])
            i=max(range(left+1,right), key=lambda i: abs(ys[i]-ys[left]-slope*(ts[i]-ts[left])))
            if abs(ys[i]-ys[left]-slope*(ts[i]-ts[left])) > .25/FPS:
                keep.add(i)
                level.extend([(left,i),(i,right)])
                if len(keep)>=160:
                    break
        spans=level
    indices=sorted(keep)
    def tree(lo,hi):
        i,j=indices[lo],indices[hi]
        if hi==lo+1:
            slope=(ys[j]-ys[i])/(ts[j]-ts[i])
            return f'({ys[i]:.9f}+(T-{ts[i]:.9f})*{slope:.9f})'
        mid=(lo+hi)//2
        return f'if(lt(T,{ts[indices[mid]]:.9f}),{tree(lo,mid)},{tree(mid,hi)})'
    return tree(0,len(indices)-1)


def _checked(args, timeout):
    try:
        return subprocess.run(args, check=True, capture_output=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError('영상 파일을 처리하지 못했습니다. 원본을 확인해 주세요.') from error


_FORMATS = 'matroska,webm,mov,mp4,m4a,3gp,3g2,mj2'


def _info(path):
    data = _checked(['ffprobe','-v','error','-protocol_whitelist','file','-format_whitelist',_FORMATS,
                     '-select_streams','v:0','-show_entries',
                     'stream=width,height,codec_name,r_frame_rate,nb_frames,duration,avg_frame_rate',
                     '-of','json',str(path)],15)
    streams = json.loads(data).get('streams') or []
    if not streams:
        raise ValueError('영상 트랙을 찾을 수 없습니다.')
    return streams[0]


def _video_span(path):
    # MediaRecorder WebM에는 duration 헤더가 없는 경우가 있다. 영상 패킷의 표시 시각을 비교한다.
    raw = _checked(['ffprobe','-v','error','-protocol_whitelist','file','-format_whitelist',_FORMATS,
                    '-select_streams','v:0','-read_intervals','%+#32000','-show_entries',
                    'packet=pts_time,duration_time','-of','csv=p=0',str(path)],30)
    first, end = math.inf, -math.inf
    for row in raw.decode().splitlines():
        cols = row.split(',')
        try:
            pts = float(cols[0])
        except ValueError:
            continue
        try:
            duration = float(cols[1])
        except (IndexError, ValueError):
            duration = 0.
        if math.isfinite(pts):
            first = min(first,pts)
            end = max(end,pts+min(.2,max(0.,duration)))
    if not math.isfinite(end-first) or end<=first:
        raise ValueError('원본 영상의 재생 시간을 읽을 수 없습니다.')
    return end-first


def render_corrected(record, source, destination):
    """실제 출력 프레임 수를 검증한 뒤 완성된 MP4만 공개한다."""
    source, destination = Path(source), Path(destination)
    if source.resolve()==destination.resolve():
        raise ValueError('원본과 보정본 저장 경로가 같습니다.')
    info = _info(source)
    w,h = info.get('width',0),info.get('height',0)
    if min(w,h)<32 or max(w,h)>4096 or w*h>4096*2160:
        raise ValueError('보정 가능한 영상 해상도를 벗어났습니다.')
    curve = build_timeline(record)
    # 마지막 영상 프레임과 녹화 중지 이벤트의 작은 차이만 허용한다.
    if _video_span(source)+.2 < curve.end:
        raise ValueError('원본 영상이 회전 기록보다 짧아 해당 구간을 보정할 수 없습니다.')
    frames = round(curve.mapped[-1]*FPS)
    # 자동 회전 적용 후 긴 변 1280·짧은 변 720 이내로 원본 종횡비를 유지한다.
    scale = "scale=w='trunc(iw*min(1,min(1280/max(iw,ih),720/min(iw,ih)))/2)*2':h=-2"
    graph = ','.join(['settb=AVTB','setpts=PTS-STARTPTS',
                      f'trim=start={curve.times[0]:.9f}:end={curve.end+.001:.9f}',scale,
                      f"setpts='max(0,{_pts_expression(curve)})/TB'",
                      # 마지막 입력 프레임 뒤에도 보간기의 참조 프레임을 공급한다.
                      f'tpad=stop_mode=clone:stop_duration={curve.mapped[-1]+1:.6f}',
                      'minterpolate=fps=30:mi_mode=mci:me_mode=bidir:me=hexbs:mb_size=8:search_param=12',
                      'format=yuv420p'])
    fd = tempfile.NamedTemporaryFile(dir=destination.parent,suffix='.mp4',delete=False)
    tmp = Path(fd.name)
    fd.close()
    try:
        _checked(['ffmpeg','-nostdin','-v','error','-y','-protocol_whitelist','file',
                  '-format_whitelist',_FORMATS,'-threads','2',
                  '-t',str(curve.end+.25),'-i',str(source),'-map','0:v:0','-an','-sn','-dn',
                  '-map_metadata','-1','-filter_threads','2','-vf',graph,'-frames:v',str(frames),
                  '-c:v','libx264','-threads','2','-preset','veryfast','-crf','19',
                  '-movflags','+faststart',str(tmp)],600)
        output = _info(tmp)
        if (output.get('codec_name')!='h264' or output.get('avg_frame_rate')!='30/1' or
                int(output.get('nb_frames',0))!=frames or abs(float(output['duration'])-frames/FPS)>.001):
            raise ValueError('완성된 영상의 프레임 수와 길이가 맞지 않습니다.')
        tmp.replace(destination)
        return {'mode': curve.mode,'reached_target':curve.reached_target,
                'observed_angle':curve.observed_angle,'fps':FPS,'frames':frames,
                'duration':frames/FPS,'width':output['width'],'height':output['height'],
                'interpolation':'motion-compensated'}
    finally:
        tmp.unlink(missing_ok=True)
