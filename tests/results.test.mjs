import test from 'node:test';
import assert from 'node:assert/strict';
import {startResultTasks, adviceViewModel, playbackTime} from '../static/results.mjs';

test('대표 장면의 영상 시각에는 센서 보정값을 다시 더하지 않는다',()=>{
  assert.equal(playbackTime(1.25,.25,'video'),1.25);
  assert.equal(playbackTime(1.25,.25,'sensor'),1.5);
  assert.equal(playbackTime(0,-.25,'sensor'),0);
  assert.equal(playbackTime(1.25,undefined,'sensor'),1.25);
});

test('촬영 코치는 측정 근거와 다음 촬영 동작을 별도로 보여 준다',()=>{
  const view=adviceViewModel({source:'llm',items:[{
    finding_id:'f1',kind:'off_axis',start:1.25,end:3.75,
    title:'휴대폰을 몸 가까이 받쳐 보세요',
    observation:'이 구간에서 촬영 축 바깥 움직임이 이어졌습니다.',
    reason:'휴대폰을 받치는 위치를 일정하게 유지하면 회전축을 유지하기 쉽습니다.',
    text:'양손으로 휴대폰을 잡고 팔꿈치를 몸 가까이 붙여 보세요. 그 자세로 몸통을 천천히 돌려 촬영해 보세요.',
  }]});
  assert.equal(view.label,'AI 촬영 코치');
  assert.equal(view.emptyMessage,'');
  assert.equal(view.items.length,1);
  assert.match(view.items[0].instruction,/팔꿈치/);
  assert.match(view.items[0].observation,/축 바깥/);
  assert.match(view.items[0].reason,/회전축/);
  assert.deepEqual(view.items[0].range,{start:1.25,end:3.75,label:'1.3–3.8초 보기'});
});

test('대체 조언도 같은 촬영 동작과 근거를 표시하고 기존 응답도 읽는다',()=>{
  const view=adviceViewModel({source:'rules',items:[
    {start:0,end:2,text:'촬영 전에 끝 지점까지 몸을 돌려 연습해 보세요.'},
  ]});
  assert.equal(view.label,'기록 기반 촬영 코치');
  assert.equal(view.items[0].title,'다음 촬영에서');
  assert.equal(view.items[0].observation,'');
  assert.equal(view.items[0].reason,'');
  assert.match(view.items[0].instruction,/연습/);
  assert.equal(view.items[0].range.start,0);
});

test('잘못된 구간 시각은 재생 버튼을 만들지 않는다',()=>{
  for(const times of [[],[null,2],['1',2],[-1,2],[2,1],[2,2],[NaN,2],[1,Infinity]]){
    const view=adviceViewModel({source:'llm',items:[{start:times[0],end:times[1],text:'양손으로 휴대폰을 받쳐 보세요.'}]});
    assert.equal(view.items[0].range,null);
  }
});

test('비어 있거나 잘못된 조언에서 촬영이 안정적이었다고 지어내지 않는다',()=>{
  for(const value of [null,{}, {source:'llm',items:[]}, {items:[null,{}, {text:[]}, {text:'  '}]}]){
    const view=adviceViewModel(value);
    assert.deepEqual(view.items,[]);
    assert.equal(view.emptyMessage,'이 기록에서 표시할 촬영 조언이 없습니다.');
  }
});

test('조언의 문자열은 텍스트로 전달하고 객체를 문장으로 변환하지 않는다',()=>{
  const view=adviceViewModel({source:'llm',items:[{
    title:{bad:true},observation:42,reason:['bad'],text:'<img src=x onerror=alert(1)> 양손으로 받쳐 보세요.',
  }]});
  assert.equal(view.items[0].title,'다음 촬영에서');
  assert.equal(view.items[0].observation,'');
  assert.equal(view.items[0].reason,'');
  assert.equal(view.items[0].instruction,'<img src=x onerror=alert(1)> 양손으로 받쳐 보세요.');
});

test('실제 대표 장면과 장면 참고를 촬영 동작 옆에 표시한다',()=>{
  const image='data:image/jpeg;base64,/9j/AA==';
  const view=adviceViewModel({source:'llm',mode:'vision',frames:[{id:'f1',time:1.25,image}],items:[{
    title:'기둥이 지나가는 속도를 일정하게 유지해 보세요',
    text:'가운데 기둥을 기준으로 화면을 지나는 속도가 일정하도록 몸을 돌려 보세요.',
    observation:'중간 구간에서 회전 속도 변화가 커졌습니다.',
    visual_cue:'화면 가운데 기둥을 기준으로 삼아 보세요.',frame_ids:['f1','missing'],
  }]});
  assert.equal(view.context,'대표 장면과 움직임 기록으로 만든 조언');
  assert.equal(view.frames.length,1);
  assert.equal(view.frames[0].image,image);
  assert.equal(view.frames[0].label,'1.3초');
  assert.match(view.items[0].visualCue,/기둥/);
  assert.deepEqual(view.items[0].frameIds,['f1']);
});

test('대표 장면에는 JPEG 데이터와 유효한 시각만 허용한다',()=>{
  const image='data:image/jpeg;base64,/9j/AA==';
  const invalid=[
    {id:'url',time:1,image:'https://external.invalid/track.jpg'},
    {id:'svg',time:1,image:'data:image/svg+xml,<svg onload="bad()"/>'},
    {id:'bad',time:1,image:'data:image/jpeg;base64,@@'},
    {id:'time',time:-1,image}, {id:'string',time:'1',image},
    {id:'null',time:null,image}, {id:'infinite',time:Infinity,image},
  ];
  const view=adviceViewModel({source:'llm',mode:'vision',frames:invalid,items:[{
    text:'양손으로 휴대폰을 받쳐 보세요.',visual_cue:'기둥이 보입니다.',frame_ids:['url'],
  }]});
  assert.deepEqual(view.frames,[]);
  assert.equal(view.context,'움직임 기록으로 만든 조언');
  assert.equal(view.items[0].visualCue,'');
  assert.deepEqual(view.items[0].frameIds,[]);
});

test('결과를 열면 조언과 영상 보정을 함께 시작하고 다운로드까지 갱신한다',async()=>{
  const calls=[],advice=[],correction=[];
  await startResultTasks('take-id',{
    request:async(path,options)=>{
      calls.push([path,options?.method]);
      if(path.endsWith('/advice'))return {source:'llm',items:[{text:'현재 속도를 유지하세요.'}]};
      return options?.method==='POST'?{state:'processing'}:{state:'ready',download_url:'/clip.mp4',details:{duration:6}};
    },onAdvice:v=>advice.push(v),onCorrection:v=>correction.push(v),isCurrent:()=>true,wait:async()=>{},
  });
  assert.deepEqual(calls.slice(0,2),[['/api/captures/take-id/advice','POST'],['/api/captures/take-id/correction','POST']]);
  assert.equal(advice.at(-1).source,'llm');assert.equal(correction.at(-1).download_url,'/clip.mp4');
});

test('다른 기록으로 이동한 뒤 도착한 조언과 보정 결과는 표시하지 않는다',async()=>{
  let active=true,resolveAdvice,resolveCorrection;
  const displayed=[];
  const work=startResultTasks('old',{
    request:path=>new Promise(resolve=>{if(path.endsWith('/advice'))resolveAdvice=resolve;else resolveCorrection=resolve;}),
    onAdvice:v=>displayed.push(v),onCorrection:v=>displayed.push(v),isCurrent:()=>active,wait:async()=>{},
  });
  active=false; const before=displayed.length;
  resolveAdvice({source:'llm',items:[]});resolveCorrection({state:'ready',download_url:'/old.mp4'});
  await work;assert.equal(displayed.length,before);
});

test('영상 보정이 실패해도 촬영 조언은 표시한다',async()=>{
  let advice,correction;
  await startResultTasks('take-id',{
    request:async path=>{if(path.endsWith('/correction'))throw Error('영상 파일을 읽을 수 없습니다.');return {source:'rules',items:[]};},
    onAdvice:v=>advice=v,onCorrection:v=>correction=v,isCurrent:()=>true,wait:async()=>{},
  });
  assert.equal(advice.state,'ready');assert.equal(correction.state,'failed');
  assert.match(correction.error,/영상 파일/);
});

test('앞 작업이 오래 걸려도 대기 중인 보정을 실패로 바꾸지 않는다',async()=>{
  let polls=0,correction;
  await startResultTasks('queued',{
    request:async path=>path.endsWith('/advice')?{source:'rules',items:[]}:
      ++polls>700?{state:'ready',download_url:'/ready.mp4'}:{state:'queued'},
    onAdvice:()=>{},onCorrection:v=>correction=v,isCurrent:()=>true,wait:async()=>{},
  });
  assert.equal(correction.state,'ready');
});

test('보정 재시도는 이미 받은 조언을 다시 요청하지 않는다',async()=>{
  const calls=[];
  await startResultTasks('retry',{
    request:async path=>{calls.push(path);return {state:'ready'};},
    onAdvice:()=>assert.fail('기존 조언 유지'),onCorrection:()=>{},isCurrent:()=>true,
    only:'correction',
  });
  assert.deepEqual(calls,['/api/captures/retry/correction']);
});
