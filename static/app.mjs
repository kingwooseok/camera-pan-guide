import {projectRate, calibration, CueState, canCollect, canStart, PanProgress,
        sampleTimestamp, sensorTimeoutMs, extractLinearAcceleration} from './motion.mjs';

import {startResultTasks, adviceViewModel, playbackTime} from './results.mjs';

const $ = id => document.getElementById(id);
const labels = {slow:'조금 더 빠르게',steady:'적정 속도',fast:'조금 더 천천히',reverse:'회전 방향 확인'};
const esc = value => String(value).replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const fmt = (v, n=1) => typeof v === 'number' && Number.isFinite(v) ? v.toFixed(n) : '—';
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const maxCaptureSeconds = 120;
const maxSamples = 30000;
const portraitScreen = window.matchMedia('(orientation: portrait)');
const screenPose = () => screen.orientation?.type ?? (portraitScreen.matches ? 'portrait' : 'landscape');
const orientation = () => screenPose().startsWith('portrait') ? 'portrait' : 'landscape';
let stream, config, motionRows=[], recent=[], recording, recorder, stopTimer, pending;
let audioContext, buffers={}, currentRecord, busy=false, calibratedPose;

function message(text) { $('message').textContent=text; $('message').hidden=!text; }
async function api(path, options) {
  const response = await fetch(path, {...options, headers:{'X-Pan-Request':'1',...options?.headers}});
  const data = await response.json();
  if (response.status===401) $('access-dialog').showModal();
  if (!response.ok) throw new Error(typeof data.detail==='string' ? data.detail : '요청을 처리하지 못했습니다. 다시 시도해 주세요.');
  return data;
}
$('access-form').onsubmit=async event=>{
  event.preventDefault(); $('access-submit').disabled=true;
  try {
    await api('/api/access',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code:$('access-code').value})});
    $('access-code').value='';$('access-error').textContent='';$('access-dialog').close();route();
  } catch(error) {$('access-error').textContent=error.message;}
  finally {$('access-submit').disabled=false;}
};
$('access-dialog').addEventListener('cancel',event=>event.preventDefault());
function target() { return Number($('angle').value) / Number($('duration').value); }
for (const id of ['angle','duration']) $(id).addEventListener('input', () => {
  $('target-speed').textContent=fmt(target());
  if (!recording) updateGuide(0, Number($('angle').value));
});

function updateGuide(angle, goal, state, speedRatio = 1) {
  const progress = goal > 0 ? Math.max(0, Math.min(1, angle / goal)) : 0;
  const dotPosition = 50 + Math.max(-1, Math.min(1, (speedRatio - 1) / .5)) * 43;
  $('pan-guide').style.setProperty('--pan-progress', `${progress * 100}%`);
  $('pan-guide').style.setProperty('--guide-dot', `${dotPosition}%`);
  $('pan-guide').dataset.state=state ?? 'ready';
  $('pan-guide-label').textContent=state ? labels[state] : '촬영 준비 완료';
  $('pan-guide-angle').textContent=`${fmt(angle,0)} / ${fmt(goal,0)}°`;
}

function refreshPose() {
  $('viewfinder').dataset.orientation=orientation();
  if (recording && recording.pose !== screenPose()) stopRecording('orientation_changed');
  if (config && calibratedPose !== screenPose()) {
    config=null; recent=[];
    $('pan-guide').hidden=true;
    $('record').disabled=true;
    $('ready-badge').textContent='센서 보정';
    if (!recording && !pending) $('prepare-help').textContent='자세가 바뀌었습니다. 회전 센서를 다시 보정해 주세요.';
  }
}
refreshPose();
if (screen.orientation?.addEventListener) screen.orientation.addEventListener('change', refreshPose);
else portraitScreen.addEventListener('change', refreshPose);

window.addEventListener('devicemotion', event => {
  const r = event.rotationRate;
  if (!r || ![r.alpha,r.beta,r.gamma].every(v => typeof v==='number' && Number.isFinite(v))) return;
  const at=sampleTimestamp(event.timeStamp,performance.now(),motionRows.at(-1)?.at);
  if (at===null) return;
  motionRows.push({at, vector:[r.alpha,r.beta,r.gamma]});
  motionRows=motionRows.filter(row => at-row.at<5000);
  if (!config) return;
  const speed=projectRate(r,config,recording?.direction ?? $('direction').value);
  recent.push({at,speed}); recent=recent.filter(row => at-row.at<200);
  const average=recent.reduce((sum,row)=>sum+row.speed,0)/recent.length;
  $('live-speed').textContent=fmt(average);
  $('meter-fill').style.width=`${Math.min(100,Math.max(0,average/(recording?.targetSpeed ?? target())*50))}%`;
  if (canCollect(recording, at)) {
    const t=(at-recording.start)/1000;
    if (t >= maxCaptureSeconds || recording.samples.length >= maxSamples) {
      stopRecording('time_limit');
      return;
    }
    const acceleration=extractLinearAcceleration(event);
    recording.samples.push({t,alpha:r.alpha,beta:r.beta,gamma:r.gamma,
      ...(acceleration ? {acceleration} : {})});
    recording.lastSampleAt=at;
    const {angle,reached}=recording.progress.update(t,speed);
    const cue=recording.cue.update(average,t);
    $('live-state').textContent=labels[cue.state];
    $('elapsed').textContent=fmt(t);
    updateGuide(angle,recording.target_angle,cue.state,average/recording.targetSpeed);
    if (reached) {
      stopRecording('target_reached');
      return;
    }
    if (cue.play && recording.audio) playCue(cue.state);
  }
});

async function prepareAudio() {
  audioContext ??= new (window.AudioContext || window.webkitAudioContext)();
  await audioContext.resume();
  for (const kind of ['slow','fast']) if (!buffers[kind]) {
    const response=await fetch(`/api/cues/${kind}.wav`);
    if (!response.ok) throw new Error('안내음을 준비하지 못했습니다. 다시 시도해 주세요.');
    buffers[kind]=await audioContext.decodeAudioData(await response.arrayBuffer());
  }
}
function playCue(kind) {
  if (!audioContext || !buffers[kind]) return;
  const source=audioContext.createBufferSource();
  source.buffer=buffers[kind]; source.connect(audioContext.destination); source.start();
}
$('prepare').onclick=async () => {
  if (busy || pending) return;
  busy=true; $('prepare').disabled=true; message('');
  config=null; $('pan-guide').hidden=true; $('record').disabled=true; $('calibrate').disabled=true;
  try {
    if (!window.isSecureContext) throw new Error('휴대폰에서는 HTTPS 접속 주소를 열어 주세요.');
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) throw new Error('Android Chrome에서 열어 주세요.');
    const permission = typeof window.DeviceMotionEvent?.requestPermission==='function' ? window.DeviceMotionEvent.requestPermission() : Promise.resolve('granted');
    const audioReady=prepareAudio().then(()=>null,error=>error);
    if (await permission!=='granted') throw new Error('촬영을 위해 동작 센서 권한을 허용해 주세요.');
    stream?.getTracks().forEach(track=>track.stop());
    // 카메라 해상도는 기본 센서 방향으로 요청하고 브라우저가 촬영 화면을 회전한다.
    stream=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:'environment'},width:{ideal:1280},height:{ideal:720},frameRate:{ideal:30,max:30}},audio:false});
    $('preview').srcObject=stream; await $('preview').play();
    const audioError=await audioReady;
    if(audioError)throw audioError;
    $('preview-empty').hidden=true; $('calibrate').disabled=false;
    refreshPose();
    $('prepare').textContent='카메라 다시 준비';
    $('prepare-help').textContent='가로 또는 세로 자세를 정하고 회전 센서를 보정해 주세요.';
  } catch (error) { message(error.name==='NotAllowedError' ? '주소 옆 권한 설정에서 카메라와 동작 센서를 허용해 주세요.' : error.message); }
  finally { busy=false; $('prepare').disabled=false; }
};

$('calibrate').onclick=async () => {
  if (busy || pending) return;
  busy=true; $('calibrate').disabled=true; $('record').disabled=true; $('prepare').disabled=true;
  const pose = screenPose();
  config=null; message(''); $('pan-guide').hidden=true; $('calibration-overlay').hidden=false;
  try {
    $('calibration-title').textContent='휴대폰을 멈춰 주세요';
    $('calibration-help').textContent='촬영할 자세를 그대로 유지합니다.';
    await sleep(800); let started=performance.now(); await sleep(1500);
    const still=motionRows.filter(r=>r.at>=started).map(r=>r.vector);
    $('calibration-title').textContent='오른쪽으로 천천히 돌려 주세요';
    $('calibration-help').textContent='화면을 위아래로 기울이지 않고 조금만 회전합니다.';
    await sleep(400); started=performance.now(); await sleep(1800);
    const turn=motionRows.filter(r=>r.at>=started).map(r=>r.vector);
    if (pose !== screenPose()) throw new Error('자세가 바뀌었습니다. 다시 보정해 주세요.');
    config=calibration(still,turn);
    calibratedPose=pose;
    recent=[]; $('record').disabled=false; $('ready-badge').textContent='촬영 가능';
    $('prepare-help').textContent='시작 방향으로 돌아온 뒤 촬영을 시작하세요.';
    $('live-state').textContent='준비 완료';
    updateGuide(0,Number($('angle').value));
    $('pan-guide').hidden=false;
  } catch(error) { message(error.message); }
  finally { busy=false; $('calibration-overlay').hidden=true; $('calibrate').disabled=false; $('prepare').disabled=false; }
};

function lockSettings(locked) {
  locked = locked || Boolean(pending);
  for (const id of ['title','angle','duration','direction','audio-enabled','prepare','calibrate']) $(id).disabled=locked;
  $('record').hidden=Boolean(recording); $('record').disabled=locked || !config; $('stop').hidden=!recording;
}
$('record').onclick=async () => {
  if (!canStart({busy,ready:config && stream,pending,recording})) return;
  refreshPose();
  if (!config) return;
  const angle=Number($('angle').value), duration=Number($('duration').value);
  if (!(angle>=10 && angle<=360 && duration>=2 && duration<=30)) {message('각도는 10–360°, 시간은 2–30초로 입력해 주세요.');return;}
  if (!motionRows.length || performance.now()-motionRows.at(-1).at>500) {message('동작 센서가 멈췄습니다. 센서 권한을 확인하고 다시 보정해 주세요.');return;}
  busy=true; $('record').disabled=true;
  try {
    await audioContext?.resume();
    refreshPose();
    if (!config) return;
    const mime=['video/webm;codecs=vp8','video/webm','video/mp4'].find(v=>MediaRecorder.isTypeSupported(v));
    recorder=new MediaRecorder(stream,mime?{mimeType:mime,videoBitsPerSecond:2500000}:undefined);
    const chunks=[];
    recording={id:crypto.randomUUID(),title:$('title').value.trim() || '팬 촬영',target_angle:angle,target_duration:duration,
      direction:$('direction').value,audio:$('audio-enabled').checked,calibration:config,samples:[],
      orientation:orientation(),pose:calibratedPose,progress:new PanProgress(angle),
      targetSpeed:angle/duration,cue:new CueState(angle/duration),start:null};
    recent=[]; message(''); lockSettings(true); $('record-indicator').hidden=false;
    $('elapsed').textContent='0.0';
    updateGuide(0,angle,'steady');
    const activeRecorder=recorder, activeCapture=recording;
    recorder.ondataavailable=e=>{if(e.data.size)chunks.push(e.data);};
    recorder.onstart=()=>{
      const now=performance.now();
      activeCapture.start=now; activeCapture.lastSampleAt=now;
      stopTimer=setInterval(()=>{
        if (recording!==activeCapture) return;
        const now=performance.now();
        if (now-activeCapture.start>=maxCaptureSeconds*1000) stopRecording('time_limit');
        else if (now-activeCapture.lastSampleAt>sensorTimeoutMs) stopRecording('sensor_lost');
      },200);
      if (activeCapture.pose!==screenPose()) stopRecording('orientation_changed');
    };
    recorder.onerror=()=>stopRecording('error');
    recorder.onstop=()=>{
      const r=activeCapture; if (recording===activeCapture) recording=null;
      clearInterval(stopTimer);
      $('record-indicator').hidden=true; $('stop').disabled=false;
      const duration=r.start===null ? 0 : Math.min(maxCaptureSeconds,((r.stopped ?? performance.now())-r.start)/1000);
      const span=r.samples.length ? r.samples.at(-1).t-r.samples[0].t : 0;
      const blob=new Blob(chunks,{type:activeRecorder.mimeType});
      if (duration<.5 || r.samples.length<10 || span<.4 || !blob.size) {
        lockSettings(false);
        message('촬영 기록이 너무 짧습니다. 센서 보정 후 다시 촬영해 주세요.');
        return;
      }
      pending={blob,metadata:{
        id:r.id,title:r.title,target_angle:r.target_angle,target_duration:r.target_duration,direction:r.direction,audio:r.audio,
        calibration:r.calibration,samples:r.samples,duration,
        media_offset:Math.min(1,(r.start-r.called)/1000),mime_type:activeRecorder.mimeType,
        orientation:r.orientation,completion_reason:r.completionReason ?? 'error',
      }};
      savePending();
    };
    recording.called=performance.now();
    recorder.start(250);
    if (portraitScreen.matches && window.innerWidth<650) $('viewfinder').scrollIntoView({block:'start'});
  } catch(error) {recording=null;lockSettings(false);$('record-indicator').hidden=true;message(error.message);}
  finally {busy=false; if(!recording)$('record').disabled=Boolean(pending) || !config;}
};
function stopRecording(reason = 'manual') {
  if (!recording || !recorder || recorder.state==='inactive') return;
  clearInterval(stopTimer); recording.stopped=performance.now(); recording.completionReason=reason;
  recorder.stop(); $('record-indicator').hidden=true; $('stop').disabled=true;
}
$('stop').onclick=()=>stopRecording('manual');
document.addEventListener('visibilitychange',()=>{if(document.hidden && recording)stopRecording('hidden');});

async function savePending() {
  if (!pending) return;
  busy=true; $('retry').hidden=true; $('discard').hidden=true; $('prepare-help').textContent='촬영을 저장하고 분석하고 있습니다.';
  const form=new FormData();form.append('metadata',JSON.stringify(pending.metadata));form.append('video',pending.blob,'capture');
  try {
    const record=await api('/api/captures',{method:'POST',body:form});
    pending=null; location.hash=`/capture/${record.id}`;
  } catch(error) {message(error.message);$('retry').hidden=false;$('discard').hidden=false;}
  finally {busy=false;lockSettings(false);$('stop').disabled=false;$('prepare-help').textContent=pending?'현재 화면에서 저장을 다시 시도할 수 있습니다.':'다음 촬영을 시작할 수 있습니다.';}
}
$('retry').onclick=savePending;
$('discard').onclick=()=>{
  if(busy || !pending || !window.confirm('아직 저장되지 않은 촬영을 지울까요?'))return;
  pending=null;$('retry').hidden=true;$('discard').hidden=true;lockSettings(false);message('');
  $('prepare-help').textContent='다시 촬영할 수 있습니다.';
};
window.addEventListener('beforeunload',e=>{if(recording || pending){e.preventDefault();e.returnValue='';}});

async function recordsPage() {
  const items=await api('/api/captures');
  $('record-list').innerHTML=items.length?items.map(r=>`<article class="record-row"><input type="checkbox" aria-label="${esc(r.title)} 비교 선택" data-id="${r.id}"><div><a href="#/capture/${r.id}"><strong>${esc(r.title)}</strong></a><div class="meta">${esc(new Date(r.created).toLocaleString('ko-KR'))} · ${r.target_angle}° / ${r.target_duration}초 · 안내음 ${r.audio?'ON':'OFF'}</div></div><div class="metric"><small>속도 오차</small>${fmt(r.mae)} <small>°/s</small></div><div class="metric"><small>적정 속도</small>${fmt(r.in_band_percent)}%</div><div class="metric"><small>누적 각도</small>${fmt(r.angle)}°</div><a class="text-link" href="#/capture/${r.id}">결과 보기 →</a></article>`).join(''):'<div class="empty-state"><h2>첫 촬영을 남겨 보세요.</h2><p>저장한 영상과 분석 결과가 여기에 모입니다.</p></div>';
  $('compare-panel').hidden=true;
  $('record-list').onchange=e=>{
    const selected=[...$('record-list').querySelectorAll('input:checked')];
    if (selected.length>2) {e.target.checked=false;message('두 기록을 선택해 주세요.');return;}
    $('compare-panel').hidden=selected.length!==2;
    if(selected.length!==2)return;
    const [a,b]=selected.map(el=>items.find(r=>r.id===el.dataset.id));
    const matched=['target_angle','target_duration','direction'].every(key=>a[key]===b[key]);
    $('compare-panel').innerHTML=`<div class="card compare"><h2>두 촬영 비교</h2>${matched?'':'<p class="hint">목표 각도·시간·방향이 서로 다른 촬영입니다.</p>'}<table><thead><tr><th>측정 항목</th><th>${esc(a.title)} · ${a.audio?'안내음 ON':'안내음 OFF'}</th><th>${esc(b.title)} · ${b.audio?'안내음 ON':'안내음 OFF'}</th></tr></thead><tbody>${[['속도 MAE','mae','°/s'],['적정 속도 시간','in_band_percent','%'],['누적 각도','angle','°'],['센서 관측 비율','coverage_percent','%']].map(([name,key,unit])=>`<tr><th>${name}</th><td>${fmt(a[key])}${unit}</td><td>${fmt(b[key])}${unit}</td></tr>`).join('')}</tbody></table></div>`;
  };
}

function chart(points, duration, key, targetValue, title, id) {
  const W=640,H=180,L=42,R=16,T=15,B=26;
  const values=points.flatMap(p=>key==='fit'?[p.difference??p.speed,p.fit]:[p[key]]).filter(Number.isFinite);
  const low=Math.min(0,...values), high=Math.max(targetValue*1.35,1,...values), span=high-low || 1;
  const x=t=>L+t/duration*(W-L-R), y=v=>T+(high-v)/span*(H-T-B);
  const path=k=>points.map((p,i)=>!Number.isFinite(p[k])?'':`${i===0 || p.break_before || !Number.isFinite(points[i-1][k])?'M':'L'}${x(p.t).toFixed(2)},${y(p[k]).toFixed(2)}`).join(' ');
  return `<div class="card chart-card"><h2>${title}</h2><div class="chart-legend">${key==='fit'?'<span class="raw">누적 각도 차분</span><span>최소제곱 0.5초</span>':key==='acceleration'?'<span>속도의 중앙차분</span>':'<span>누적 회전각</span>'}<span class="target">${key==='acceleration'?'일정 속도':'목표'}</span></div><svg id="${id}" viewBox="0 0 ${W} ${H}" role="img" aria-label="${title} 그래프. 선택한 시각부터 영상 재생"><line x1="${L}" x2="${W-R}" y1="${y(targetValue)}" y2="${y(targetValue)}" stroke="#b68c60" stroke-dasharray="4 5"/>${[0,.5,1].map(f=>`<line x1="${L}" x2="${W-R}" y1="${T+f*(H-T-B)}" y2="${T+f*(H-T-B)}" stroke="#ecece7"/><text x="${L-7}" y="${T+f*(H-T-B)+4}" text-anchor="end">${fmt(high-f*span,0)}</text>`).join('')}${key==='fit'?`<path d="${path(points.some(p=>Number.isFinite(p.difference))?'difference':'speed')}" stroke="#b7b7b0" stroke-width="1" fill="none"/>`:''}<path d="${path(key)}" stroke="#252525" stroke-width="2" fill="none"/><line class="playhead" x1="${L}" x2="${L}" y1="${T}" y2="${H-B}" stroke="#9f5338"/><text x="${L}" y="${H-5}">0초</text><text x="${W-R}" y="${H-5}" text-anchor="end">${fmt(duration)}초</text></svg></div>`;
}

function seek(t,source='sensor') {const video=$('result-video');video.currentTime=playbackTime(t,currentRecord.media_offset,source);video.play().catch(()=>{});}
async function resultPage(id) {
  const r=await api(`/api/captures/${encodeURIComponent(id)}`);
  if(location.hash!==`#/capture/${id}`)return;
  currentRecord=r;
  const a=r.analysis;
  const stopNotes={target_reached:'목표 각도에 도달해 촬영을 마쳤습니다.',time_limit:'120초에 도달해 촬영을 마쳤습니다.',sensor_lost:'회전 센서가 멈춰 현재 영상을 저장했습니다.',orientation_changed:'휴대폰 방향이 바뀌어 현재 영상을 저장했습니다.',hidden:'촬영 화면을 벗어나 현재 영상을 저장했습니다.',error:'녹화가 멈추기 전까지의 영상을 저장했습니다.'};
  $('result-page').innerHTML=`<div class="page-title"><div><p class="eyebrow">TAKE RESULT</p><h1>${esc(r.title)}</h1><p class="subtle">${r.target_angle}° / ${r.target_duration}초 · ${r.direction==='right'?'오른쪽':'왼쪽'} · 안내음 ${r.audio?'ON':'OFF'} · ${esc(new Date(r.created).toLocaleString('ko-KR'))}</p></div><div class="result-heading-actions"><a href="#/" class="button primary">다시 촬영</a><a href="#/records" class="text-link">촬영 기록으로</a></div></div>
    <div class="metrics">${[['속도 오차 MAE',a.mae,'°/s'],['적정 속도 시간',a.in_band_percent,'%'],['누적 회전각',a.angle,'°'],['센서 관측 비율',a.coverage_percent,'%']].map(([name,value,unit])=>`<div class="metric-card"><span>${name}</span><strong>${fmt(value)}<small> ${unit}</small></strong></div>`).join('')}</div>
    ${stopNotes[r.completion_reason]?`<p class="hint">${stopNotes[r.completion_reason]} 실제 촬영 ${fmt(r.duration)}초.</p>`:''}
    ${a.coverage_percent<95?`<div class="notice">센서 공백 ${a.gap_count}개 · 전체 ${fmt(r.duration)}초 중 ${fmt(a.observed_duration)}초를 분석했습니다.</div>`:''}
    <div class="result-grid"><div class="result-original"><video id="result-video" class="result-video" controls playsinline preload="metadata" src="/api/captures/${r.id}/video"></video>${chart(a.points,r.duration,'fit',a.target_speed,'회전 속도 · °/s','speed-chart')}${chart(a.points,r.duration,'angle',r.target_angle,'누적 회전각 · °','angle-chart')}${chart(a.points,r.duration,'acceleration',0,'속도 변화 · °/s²','acceleration-chart')}</div>
    <div class="result-details"><div class="card advice-box"><div class="card-heading"><h2>다음 촬영은 이렇게 해보세요</h2></div><div id="advice-content" role="status"><p class="subtle">다음 촬영에 도움이 될 동작을 정리하고 있습니다.</p></div><button id="request-advice" class="button secondary wide" hidden>조언 다시 받기</button></div>
    <div class="card correction-card"><div class="card-heading"><h2>${fmt(r.target_duration,0)}초 보정 영상</h2><span class="badge">30fps MP4</span></div><div id="correction-content" role="status"><p class="subtle">회전 기록에 맞춰 영상 속도를 보정합니다.</p></div><button id="retry-correction" class="button secondary wide" hidden>영상 보정 다시 시도</button><a class="text-link" href="/api/captures/${r.id}/video?download=1">원본 영상 다운로드</a></div>
    <div class="card segment-card"><div class="card-heading"><h2>구간 다시 보기</h2><span class="small subtle">누르면 영상으로 이동</span></div><div class="segments">${a.segments.map(s=>`<button class="segment ${s.state}" data-time="${s.start}"><div><strong>${labels[s.state]}</strong><br><span>${fmt(s.start)}–${fmt(s.end)}초</span></div><span>${fmt(s.speed)} °/s ↗</span></button>`).join('') || '<p class="subtle small">분석할 연속 구간이 짧습니다.</p>'}</div></div>
    ${a.methods?`<div class="card chart-card"><h2>속도 계산 비교</h2><table><thead><tr><th>방법</th><th>목표 대비 MAE</th><th>적정 시간</th></tr></thead><tbody>${a.methods.map(m=>`<tr><td>${m.method==='difference'?'중앙차분':'최소제곱 0.5초'}</td><td>${fmt(m.mae)} °/s</td><td>${fmt(m.in_band_percent)}%</td></tr>`).join('')}</tbody></table><p class="hint">두 방법이 모두 계산된 ${fmt(a.methods[0].observed_duration)}초 구간에서 목표 속도와 비교합니다.</p></div>`:''}<div class="card chart-card"><h2>분석 창 비교</h2><table><thead><tr><th>창</th><th>분석 시간</th><th>속도 MAE</th><th>적정 시간</th></tr></thead><tbody>${a.windows.map(w=>`<tr><td>${w.window}초</td><td>${fmt(w.observed_duration)}초</td><td>${fmt(w.mae)} °/s</td><td>${fmt(w.in_band_percent)}%</td></tr>`).join('')}</tbody></table><p class="hint">누적 각도에 직선을 맞춰 구한 속도입니다. 그래프는 0.5초 창을 사용합니다.</p></div></div></div>`;
  $('result-page').querySelectorAll('[data-time]').forEach(el=>el.onclick=()=>seek(Number(el.dataset.time)));
  for(const id of ['speed-chart','angle-chart','acceleration-chart']) $(id).onclick=e=>{
    const bounds=$(id).getBoundingClientRect();const x=(e.clientX-bounds.left)/bounds.width*640;
    seek(Math.max(0,Math.min(r.duration,(x-42)/(640-42-16)*r.duration)));
  };
  $('result-video').ontimeupdate=()=>{
    const t=Math.max(0,Math.min(r.duration,$('result-video').currentTime-r.media_offset)),x=42+t/r.duration*582;
    $('result-page').querySelectorAll('.playhead').forEach(el=>{el.setAttribute('x1',x);el.setAttribute('x2',x);});
  };
  const adviceButton=$('request-advice'),adviceContent=$('advice-content');
  const corrected=$('correction-content'),retryCorrection=$('retry-correction');
  const ownsPanel=()=>adviceContent.isConnected && currentRecord?.id===r.id && location.hash===`#/capture/${r.id}`;
  const showAdvice=advice=>{
    adviceButton.hidden=advice.state!=='failed';
    if(advice.state==='loading'){adviceContent.textContent='다음 촬영에 도움이 될 동작을 정리하고 있습니다.';return;}
    if(advice.state==='failed'){adviceContent.textContent=advice.error;return;}
    const view=adviceViewModel(advice);
    const element=(tag,className,text)=>{
      const node=document.createElement(tag);node.className=className;
      if(text)node.textContent=text;
      return node;
    };
    adviceContent.replaceChildren();
    if(!view.items.length){adviceContent.append(element('p','subtle',view.emptyMessage));return;}
    adviceContent.append(element('span','badge',view.label),element('p','coaching-context',view.context));
    if(view.frames.length){
      const strip=element('div','coaching-frames');
      for(const frame of view.frames){
        const button=element('button','coaching-frame');button.type='button';
        const image=element('img','');image.src=frame.image;image.alt=`촬영 ${frame.label} 대표 장면`;
        button.append(image,element('span','',`${frame.label} 보기`));button.onclick=()=>seek(frame.time,'video');strip.append(button);
      }
      adviceContent.append(strip);
    }
    const list=element('ol','coaching-list');
    for(const item of view.items){
      const card=element('li','coaching-item');
      card.append(element('h3','coaching-title',item.title),element('p','coaching-instruction',item.instruction));
      if(item.reason)card.append(element('p','coaching-reason',item.reason));
      if(item.observation || item.range){
        const evidence=element('div','coaching-evidence');
        if(item.observation)evidence.append(element('p','',item.observation));
        if(item.range){const button=element('button','coaching-time',item.range.label);button.type='button';button.onclick=()=>seek(item.range.start);evidence.append(button);}
        card.append(evidence);
      }
      if(item.visualCue)card.append(element('p','coaching-scene',`장면 참고 · ${item.visualCue}`));
      list.append(card);
    }
    adviceContent.append(list);
  };
  const showCorrection=job=>{
    retryCorrection.hidden=job.state!=='failed';
    if(job.state==='ready'){
      const d=job.details;
      const note=d.mode==='angle'?`측정된 ${fmt(d.observed_angle)}°의 회전 흐름을 ${fmt(d.duration)}초로 맞췄습니다.`:`촬영한 영상을 ${fmt(d.duration)}초로 맞췄습니다.`;
      corrected.innerHTML=`<p>${note}</p><p class="hint">원본 ${fmt(r.duration)}초 → 보정 ${fmt(d.duration)}초 · 프레임 보간 적용</p><video class="result-video" controls playsinline preload="metadata" src="${esc(job.download_url)}?play=1"></video><a class="button primary wide" href="${esc(job.download_url)}" download>보정 영상 다운로드</a>`;
    }else if(job.state==='failed'){corrected.textContent=job.error;}
    else{corrected.innerHTML=`<p class="subtle">${job.state==='processing'?'영상 속도를 맞추고 중간 프레임을 생성하고 있습니다.':'영상 보정을 준비하고 있습니다.'}</p>`;}
  };
  const loadExtras=only=>startResultTasks(r.id,{request:api,onAdvice:showAdvice,onCorrection:showCorrection,isCurrent:ownsPanel,only});
  adviceButton.onclick=()=>loadExtras('advice');retryCorrection.onclick=()=>loadExtras('correction');
  void loadExtras();
}

async function route() {
  if (recording || busy) {location.hash='/';return;}
  message('');
  const path=location.hash.slice(1) || '/';
  const page=path==='/records'?'records':path.startsWith('/capture/')?'result':'shoot';
  for(const name of ['shoot','records','result']) $(`${name}-page`).hidden=name!==page;
  $('nav-shoot').classList.toggle('active',page==='shoot');$('nav-records').classList.toggle('active',page!=='shoot');
  try {if(page==='records')await recordsPage();if(page==='result')await resultPage(path.split('/')[2]);}
  catch(error){message(error.message);}
}
window.addEventListener('hashchange',route);
api('/api/access').then(status=>{if(!status.authenticated)$('access-dialog').showModal();else route();}).catch(error=>message(error.message));
