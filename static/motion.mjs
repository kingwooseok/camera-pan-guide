export function projectRate(rate, config, direction) {
  const values = [rate?.alpha, rate?.beta, rate?.gamma];
  if (!values.every(v => typeof v === 'number' && Number.isFinite(v))) return null;
  return values.reduce((sum, value, i) => sum + (value - config.bias[i]) * config.axis[i], 0) * (direction === 'left' ? -1 : 1);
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
    if (ratio < .8) this.state = 'slow';
    else if (ratio > 1.2) this.state = 'fast';
    else if (ratio >= .85 && ratio <= 1.15) this.state = 'steady';
    const play = this.state !== 'steady' && time - this.lastPlayed >= .8;
    if (play) this.lastPlayed = time;
    return {state:this.state, play};
  }
}
