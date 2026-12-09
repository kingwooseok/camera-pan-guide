// 센서 구간에만 녹화 시작 차이를 적용한다. 대표 사진의 시각은 이미 영상 기준이다.
export function playbackTime(time,mediaOffset=0,source='sensor') {
  const at=Number.isFinite(time)?time:0;
  const offset=source==='sensor' && Number.isFinite(mediaOffset)?mediaOffset:0;
  return Math.max(0,at+offset);
}

// 조언은 동작 안내와 측정 근거를 나누고, 유효한 시각만 원본 재생에 쓴다.
export function adviceViewModel(result) {
  const text=value=>typeof value==='string'?value.trim():'';
  const jpeg=/^data:image\/jpeg;base64,(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/;
  const frames=[];
  if(result?.mode==='vision' && Array.isArray(result.frames)) {
    const seen=new Set();
    for(const frame of result.frames) {
      const id=text(frame?.id),image=text(frame?.image),time=frame?.time;
      if(!id || seen.has(id) || !Number.isFinite(time) || time<0 || image.length<=23 || !jpeg.test(image))continue;
      seen.add(id);frames.push({id,time,image,label:`${time.toFixed(1)}초`});
      if(frames.length===4)break;
    }
  }
  const frameIds=new Set(frames.map(frame=>frame.id));
  const items=(Array.isArray(result?.items)?result.items:[]).filter(item=>text(item?.text)).slice(0,3).map(item=>{
    const validRange=Number.isFinite(item.start) && Number.isFinite(item.end) && item.start>=0 && item.end>item.start;
    const linkedFrames=Array.isArray(item.frame_ids)?[...new Set(item.frame_ids.filter(id=>frameIds.has(id)))]:[];
    return {
      title:text(item.title) || '다음 촬영에서',
      observation:text(item.observation),instruction:text(item.text),reason:text(item.reason),
      visualCue:linkedFrames.length?text(item.visual_cue):'',frameIds:linkedFrames,
      range:validRange?{start:item.start,end:item.end,label:`${item.start.toFixed(1)}–${item.end.toFixed(1)}초 보기`}:null,
    };
  });
  return {
    label:result?.source==='llm'?'AI 촬영 코치':'기록 기반 촬영 코치',
    context:frames.length?'대표 장면과 움직임 기록으로 만든 조언':'움직임 기록으로 만든 조언',
    frames,items,emptyMessage:items.length?'':'이 기록에서 표시할 촬영 조언이 없습니다.',
  };
}

// 조언과 영상 보정을 동시에 시작하고 현재 촬영 화면에만 결과를 전달한다.
export async function startResultTasks(id,{request,onAdvice,onCorrection,isCurrent,only,wait=ms=>new Promise(r=>setTimeout(r,ms))}) {
  const base=`/api/captures/${encodeURIComponent(id)}`;
  const advice=async()=>{
    if(!isCurrent())return;
    onAdvice({state:'loading'});
    try {
      const result=await request(`${base}/advice`,{method:'POST'});
      if(isCurrent())onAdvice({...result,state:'ready'});
    }catch(error){if(isCurrent())onAdvice({state:'failed',error:error.message});}
  };
  const correction=async()=>{
    if(!isCurrent())return;
    onCorrection({state:'queued'});
    try {
      let result=await request(`${base}/correction`,{method:'POST'});
      for(let attempt=0;isCurrent();attempt++){
        onCorrection(result);
        if(['ready','failed'].includes(result.state))return;
        await wait(attempt<120?1000:5000);
        if(!isCurrent())return;
        result=await request(`${base}/correction`);
      }
    }catch(error){if(isCurrent())onCorrection({state:'failed',error:error.message});}
  };
  await Promise.all([only==='correction'?null:advice(),only==='advice'?null:correction()]);
}
