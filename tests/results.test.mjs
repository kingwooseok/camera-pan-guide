import test from 'node:test';
import assert from 'node:assert/strict';
import {startResultTasks} from '../static/results.mjs';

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
