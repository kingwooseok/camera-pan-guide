export function projectRate(rate, config, direction) {
  const values = [rate?.alpha, rate?.beta, rate?.gamma];
  if (!values.every(v => typeof v === 'number' && Number.isFinite(v))) return null;
  return values.reduce((sum, value, i) => sum + (value - config.bias[i]) * config.axis[i], 0) * (direction === 'left' ? -1 : 1);
}

export function extractLinearAcceleration(event) {
  // accelerationIncludingGravity는 자세에 따라 중력이 섞이므로 대체 값으로 쓰지 않는다.
  const acceleration = event?.acceleration;
  const values = [acceleration?.x, acceleration?.y, acceleration?.z];
  return values.every(value => typeof value === 'number' && Number.isFinite(value) && Math.abs(value) <= 200)
    ? values : null;
}

export function calibration(still, turn) {
  if (still.length < 15 || turn.length < 15) throw new Error('회전 센서 기록이 부족합니다. 휴대폰에서 다시 시도해 주세요.');
  const mean = rows => [0,1,2].map(i => rows.reduce((sum,r) => sum + r[i],0) / rows.length);
  const bias = mean(still), movement = mean(turn).map((v,i) => v - bias[i]);
  const jitter = Math.sqrt(still.reduce((sum,row) => sum + row.reduce((s,v,i) => s + (v - bias[i]) ** 2,0),0) / still.length);
  const length = Math.hypot(...movement);
  if (jitter > 3 || Math.max(...bias.map(Math.abs)) > 10) throw new Error('정지 보정 중 움직임이 컸습니다. 휴대폰을 멈추고 다시 해 주세요.');
  if (length < 3) throw new Error('오른쪽 회전이 작았습니다. 같은 자세로 조금 더 돌려 주세요.');
  return {bias, axis: movement.map(v => v / length)};
}

export class CueState {
  constructor(target) { this.target = target; this.state = 'steady'; this.lastPlayed = -Infinity; }
  update(speed, time) {
    const ratio = speed / this.target;
    if (speed < -.5) this.state = 'reverse';
    else if (ratio < .8) this.state = 'slow';
    else if (ratio > 1.2) this.state = 'fast';
    else if ((this.state === 'fast' && ratio <= 1.15) || (this.state === 'slow' && ratio >= .85) || this.state === 'reverse') this.state = 'steady';
    const play = ['slow','fast'].includes(this.state) && time - this.lastPlayed >= .8;
    if (play) this.lastPlayed = time;
    return {state:this.state, play};
  }
}

export function canCollect(recording, now) {
  return Boolean(recording && recording.start !== null && recording.stopped == null && now >= recording.start);
}
export function canStart({busy, ready, pending, recording}) {
  return Boolean(ready && !busy && !pending && !recording);
}

export const sensorTimeoutMs = 1100;

export function sampleTimestamp(eventTime, now, previousTime = -Infinity) {
  // 이벤트 시각을 사용해 메인 스레드의 콜백 대기 시간을 적분에서 뺀다.
  if (!Number.isFinite(eventTime) || eventTime < 0 || eventTime > now ||
      now - eventTime > sensorTimeoutMs || eventTime <= previousTime) return null;
  return eventTime;
}

export class PanProgress {
  constructor(targetAngle) {
    this.targetAngle = targetAngle;
    this.angle = 0;
    this.previous = null;
    this.samples = 0;
    this.firstTime = null;
  }

  update(time, speed) {
    const previous = this.previous;
    if (!Number.isFinite(time) || time < 0 || !Number.isFinite(speed) || (previous && time <= previous.time)) {
      return {angle: this.angle, reached: false};
    }
    const dt = previous ? time - previous.time : 0;
    if (previous && dt <= .25000001) this.angle += dt * (previous.speed + speed) / 2;
    this.previous = {time, speed};
    this.firstTime ??= time;
    this.samples++;
    const reached = this.samples >= 10 && time - this.firstTime >= .4 && time >= .5 &&
      this.angle + 1e-8 >= this.targetAngle;
    return {angle: this.angle, reached};
  }
}
