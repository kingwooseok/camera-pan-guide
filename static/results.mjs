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
