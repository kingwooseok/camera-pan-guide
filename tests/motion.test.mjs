import {test} from 'node:test';
import assert from 'node:assert/strict';
import {projectRate, calibration, CueState} from '../static/motion.mjs';

test('보정 축에 투영하며 왼쪽 촬영은 부호를 바꾼다', () => {
  const config = {axis: [0,1,0], bias: [1,2,3]};
  assert.equal(projectRate({alpha:1,beta:17,gamma:3}, config, 'right'), 15);
  assert.equal(projectRate({alpha:1,beta:17,gamma:3}, config, 'left'), -15);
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
