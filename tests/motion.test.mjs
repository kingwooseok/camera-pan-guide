import {test} from 'node:test';
import assert from 'node:assert/strict';
import {projectRate, calibration, CueState} from '../static/motion.mjs';
import * as motion from '../static/motion.mjs';

test('보정 축에 투영하며 왼쪽 촬영은 부호를 바꾼다', () => {
  const config = {axis: [0,1,0], bias: [1,2,3]};
  assert.equal(projectRate({alpha:1,beta:17,gamma:3}, config, 'right'), 15);
  assert.equal(projectRate({alpha:1,beta:17,gamma:3}, config, 'left'), -15);
});
test('역회전에서는 속도를 올리라는 안내음을 내지 않는다', () => {
  const cue = new CueState(15);
  assert.deepEqual(cue.update(-15,0), {state:'reverse',play:false});
  assert.deepEqual(cue.update(15,.1), {state:'steady',play:false});
});
test('종료 요청 후 센서 표본을 더 받지 않는다', () => {
  assert.equal(motion.canCollect({start:10},20), true);
  assert.equal(motion.canCollect({start:10,stopped:15},20), false);
});
test('저장 대기 영상이 있으면 다음 촬영을 막는다', () => {
  assert.equal(motion.canStart({busy:false,ready:true,pending:true,recording:false}), false);
  assert.equal(motion.canStart({busy:false,ready:true,pending:false,recording:false}), true);
});
test('빠름과 느림은 각자의 해제 경계를 넘어가면 적정으로 돌아온다', () => {
  const cue=new CueState(15);
  cue.update(19,0);
  assert.deepEqual(cue.update(12.3,1), {state:'steady',play:false});
  cue.update(11,2);
  assert.deepEqual(cue.update(17.7,3), {state:'steady',play:false});
});
test('센서 null과 결측값을 0으로 바꾸지 않는다', () => {
  assert.equal(projectRate({alpha:null,beta:2,gamma:3}, {axis:[1,0,0],bias:[0,0,0]}, 'right'), null);
});
test('정지 편향과 오른쪽 회전으로 촬영 축을 구한다', () => {
  const c = calibration(Array(30).fill([1,2,3]), Array(40).fill([1,12,3]));
  assert.deepEqual(c.bias, [1,2,3]);
  assert.deepEqual(c.axis, [0,1,0]);
  assert.throws(() => calibration(Array(30).fill([1,2,3]), Array(40).fill([1,2,3])));
});
test('허용 범위 경계에서 안내음이 반복되지 않고 재생 간격을 지킨다', () => {
  const cue = new CueState(15);
  assert.deepEqual(cue.update(15,0), {state:'steady',play:false});
  assert.deepEqual(cue.update(19,.1), {state:'fast',play:true});
  assert.deepEqual(cue.update(17.5,.3), {state:'fast',play:false});
  assert.deepEqual(cue.update(17,.4), {state:'steady',play:false});
  assert.deepEqual(cue.update(11,.5), {state:'slow',play:false});
  assert.deepEqual(cue.update(11,1), {state:'slow',play:true});
});
test('목표 시간과 관계없이 4초 또는 9초에 목표 각도에서 촬영을 끝낸다', () => {
  for (const seconds of [4, 9]) {
    const pan = new motion.PanProgress(90);
    for (let step = 0; step < seconds * 10; step++) {
      assert.equal(pan.update(step / 10, 90 / seconds).reached, false);
    }
    assert.equal(pan.update(seconds, 90 / seconds).reached, true);
    assert.ok(Math.abs(pan.angle - 90) < 1e-8);
  }
});
test('실제 센서 간격으로 적분하며 역회전은 각도를 줄인다', () => {
  const pan = new motion.PanProgress(10);
  pan.update(0, 20);
  assert.equal(pan.update(.1, 40).angle, 3);
  assert.ok(Math.abs(pan.update(.3, -20).angle - 5) < 1e-8);
  assert.ok(Math.abs(pan.update(.5, -20).angle - 1) < 1e-8);
  assert.equal(pan.update(.7, -100).reached, false);
  assert.ok(pan.angle < 0);
});
test('센서 공백과 유효하지 않은 표본을 목표 각도에 합산하지 않는다', () => {
  const pan = new motion.PanProgress(20);
  pan.update(0, 40);
  assert.equal(pan.update(.1, 40).angle, 4);
  assert.equal(pan.update(.4, 40).angle, 4);
  assert.equal(pan.update(.2, 400).angle, 4);
  assert.equal(pan.update(.45, null).angle, 4);
  assert.ok(Math.abs(pan.update(.5, 40).angle - 8) < 1e-8);
});
test('유효한 녹화 길이와 표본 수가 된 뒤에 자동 종료한다', () => {
  const pan = new motion.PanProgress(10);
  for (let step = 0; step < 5; step++) {
    assert.equal(pan.update(step * .1, 100).reached, false);
  }
  assert.equal(pan.update(.5, 100).reached, false);
  for (let step = 6; step < 9; step++) {
    assert.equal(pan.update(step * .1, 100).reached, false);
  }
  assert.equal(pan.update(.9, 100).reached, true);
});
test('콜백이 늦게 실행돼도 이벤트 시각으로 회전각을 계산한다', () => {
  const recording = {start: 1000};
  const pan = new motion.PanProgress(90);
  const beforeStart = motion.sampleTimestamp(995, 1020);
  assert.equal(motion.canCollect(recording, beforeStart), false);
  const first = motion.sampleTimestamp(1000, 1040, beforeStart);
  const second = motion.sampleTimestamp(1100, 1200, first);
  pan.update((first - recording.start) / 1000, 20);
  assert.equal(pan.update((second - recording.start) / 1000, 40).angle, 3);
});
test('중복되거나 역순이거나 너무 늦게 도착한 센서 이벤트는 버린다', () => {
  assert.equal(motion.sampleTimestamp(1000, 1050, 1000), null);
  assert.equal(motion.sampleTimestamp(990, 1050, 1000), null);
  assert.equal(motion.sampleTimestamp(1000, 2200), null);
  assert.equal(motion.sampleTimestamp(1100, 1050), null);
  assert.equal(motion.sampleTimestamp(undefined, 1050), null);
});

test('중력을 제외한 가속도 세 축을 그대로 기록한다', () => {
  assert.deepEqual(motion.extractLinearAcceleration({acceleration:{x:.4,y:-1.2,z:0}}), [.4,-1.2,0]);
  assert.deepEqual(motion.extractLinearAcceleration({acceleration:{x:0,y:0,z:0}}), [0,0,0]);
});

test('가속도 결측을 중력 포함 값이나 영으로 대체하지 않는다', () => {
  for (const acceleration of [undefined, null, {x:null,y:1,z:2}, {x:1,y:2},
    {x:NaN,y:0,z:0}, {x:Infinity,y:0,z:0}, {x:'1',y:0,z:0}, {x:201,y:0,z:0}]) {
    assert.equal(motion.extractLinearAcceleration({acceleration,accelerationIncludingGravity:{x:0,y:0,z:9.81}}), null);
  }
  assert.equal(motion.extractLinearAcceleration({}), null);
});
