let serviceActivityData = null;
let serviceActivityReceived = 0;
let serviceActivityLoading = false;
function serviceDuration(seconds) {
  seconds = Math.max(0, Math.floor(Number(seconds)||0));
  return `${Math.floor(seconds/3600)}시간 ${Math.floor(seconds%3600/60)}분 ${seconds%60}초`;
}
function renderServiceActivity() {
  const opened = new Set(Array.from(document.querySelectorAll?.('#service_activity_rows details[open], #service_activity_recent details[open]') || []).map(node=>node.dataset.activityId));
  const data = serviceActivityData || {requests:[],recent:[],features:[]};
  const names = Object.fromEntries(data.features.map(row=>[row.id,row.name]));
  const statuses = {queued:'대기',preparing:'파일 전처리·모델 선택',running:'모델 실행 중',done:'완료',error:'오류'};
  const elapsed = row => serviceDuration(Number(row.elapsed_seconds||0) + (['queued','preparing','running'].includes(row.status) ? Math.max(0,Date.now()-serviceActivityReceived)/1000 : 0));
  const gpu = row => row.gpu_basis === 'configured' ? row.gpu : `서버 자동 선택 (${row.gpu || 'GPU 미확인'})`;
  document.getElementById('service_priorities').innerHTML = (data.priorities || []).map(row => `<tr>
    <td>${Number(row.rank)}위</td><td><strong>${Number(row.score).toFixed(2)}점</strong></td>
    <td>${esc(row.model)}</td><td>${esc(gpu(row))}</td><td>${esc(row.host)}:${esc(row.port)}</td>
    <td>${Number(row.count)}건</td><td>${Number(row.average_seconds).toFixed(3)}초</td>
    <td>${Number(row.total_seconds).toFixed(3)}초</td></tr>`).join('') ||
    '<tr><td colspan="8">성공한 모델 호출 기록이 없습니다.</td></tr>';
  const outcomes = {retry:'전환',failed:'최종 실패',success:'완료'};
  document.getElementById('service_failovers').innerHTML = (data.failovers || []).map(item=>`<article class="history-item">
    <strong>${esc(item.time)} · ${esc(outcomes[item.status])}</strong> · 요청 ${esc(item.request_id.slice(0,8))} · ${Number(item.attempt)}차
    <br>${esc(item.source)}${item.next?' → '+esc(item.next):''}
    ${item.error?'<div class="error">'+esc(item.error)+'</div>':' · 실행 모델 '+esc(item.model)}</article>`).join('') || '모델 전환 기록이 없습니다.';
  const prompt = row => `<details data-activity-id="${esc(row.id||'')}" ${opened.has(row.id)?'open':''}><summary>요청 프롬프트${row.prompt_truncated?' (앞 8,000자)':''}</summary><pre style="white-space:pre-wrap;max-height:300px;overflow:auto">${esc(row.prompt||'텍스트 없음')}</pre></details>`;
  document.getElementById('service_activity_rows').innerHTML = data.requests.map(row => `<tr>
    <td>${esc(names[row.feature]||row.feature)}<br><small>${esc(row.stage||'')}<br>${esc(row.client||'')}</small></td>
    <td>${esc(row.target_name)}<br>${esc(row.host)}:${esc(row.port)}<br><strong>${esc(gpu(row))}</strong></td>
    <td>${esc(row.model)}</td><td>${esc(statuses[row.status]||row.status)}</td>
    <td>${row.model_started_at?esc(new Date(row.model_started_at*1000).toLocaleString()):'모델 호출 전'}<br><small>작업 시작: ${row.started_at?esc(new Date(row.started_at*1000).toLocaleString()):'대기 중'}</small></td>
    <td><span data-service-clock="${esc(row.id||'')}">${elapsed(row)}</span><br><small>큐 대기 ${serviceDuration(row.queue_wait_seconds)}</small></td><td>${prompt(row)}</td></tr>`).join('') || '<tr><td colspan="7">현재 이 라우터에서 실행·대기 중인 LLM 요청이 없습니다.</td></tr>';
  document.getElementById('service_feature_rows').innerHTML = data.features.map(row=>`<tr><td>${esc(row.name)}</td><td>${esc(row.description)}</td><td>${Number(row.active)||0}</td><td>${Number(row.queued)||0}</td></tr>`).join('');
  document.getElementById('service_activity_recent').innerHTML = data.recent.map(row=>`<article class="history-item"><strong>${esc(statuses[row.status]||row.status)} · ${esc(names[row.feature]||row.feature)}</strong> · ${esc(row.target_name)} · ${esc(gpu(row))} · ${esc(row.model)} · 소요 ${elapsed(row)}<br>시작 ${row.model_started_at?esc(new Date(row.model_started_at*1000).toLocaleString()):'모델 호출 전'} · 종료 ${row.finished_at?esc(new Date(row.finished_at*1000).toLocaleString()):'-'}${row.error?`<div class="error">${esc(row.error)}</div>`:''}${prompt(row)}</article>`).join('') || '최근 완료된 요청이 없습니다.';
}
async function loadServiceActivity() {
  if (serviceActivityLoading) return;
  serviceActivityLoading = true;
  try {
    serviceActivityData = await api('/api/service/activity');
    serviceActivityReceived = Date.now();
    renderServiceActivity();
    document.getElementById('service_activity_status').textContent = `라우터 추적 요청 ${serviceActivityData.requests.length}건 · 2초마다 갱신 · 프롬프트는 관리자에게만 표시 · 최근 기록은 서버 재시작 시 초기화`;
  } catch (error) {
    serviceActivityData = null;
    renderServiceActivity();
    document.getElementById('service_activity_status').textContent = '실행 상태 조회 실패: '+(error.message||String(error));
  } finally { serviceActivityLoading = false; }
}
setInterval(()=>{
  if (document.getElementById('service')?.classList.contains('active')) loadServiceActivity();
},2000);
setInterval(()=>{
  if (!serviceActivityData || !document.getElementById('service')?.classList.contains('active')) return;
  for (const node of document.querySelectorAll?.('[data-service-clock]') || []) {
    const row = serviceActivityData.requests.find(item=>item.id===node.dataset.serviceClock);
    if (row) node.textContent = serviceDuration(Number(row.elapsed_seconds||0)+Math.max(0,Date.now()-serviceActivityReceived)/1000);
  }
},1000);

let routingRankBusy = false;
async function loadRoutingRanks() {
  if (routingRankBusy) return;
  routingRankBusy = true;
  const status = document.getElementById('routing_feedback');
  const save = document.getElementById('routing_save');
  save.disabled = true;
  status.textContent = '순위 조회 중…';
  try {
    const {targets} = await api('/api/service/priorities');
    targets.sort((a,b)=>(a.rank ?? Infinity)-(b.rank ?? Infinity));
    document.getElementById('routing_rank_rows').innerHTML = targets.map(t=>`<tr>
      <td><input type="number" min="1" max="99999" step="1" style="width:100px" placeholder="자동"
        aria-label="${esc(t.name)} 순위" data-target="${esc(t.id)}" value="${esc(t.rank ?? '')}"></td>
      <td>${esc(t.name)}${t.enabled?'':' (비활성)'}</td><td>${esc(t.model||'서버 기본 모델')}</td>
      <td>${esc(t.gpu)}</td><td>${esc(t.host)}:${esc(t.port)}</td></tr>`).join('') ||
      '<tr><td colspan="5">등록된 대상이 없습니다.</td></tr>';
    save.disabled = !targets.length;
    status.textContent = '';
  } catch(error) { status.textContent = error.message; }
  finally { routingRankBusy = false; }
}
async function saveRoutingRanks() {
  if (routingRankBusy) return;
  const inputs = [...document.querySelectorAll('#routing_rank_rows input')];
  const ranks = Object.fromEntries(inputs.map(input=>[input.dataset.target,input.value===''?null:Number(input.value)]));
  const status = document.getElementById('routing_feedback');
  routingRankBusy = true;
  inputs.forEach(input=>input.disabled=true);
  try {
    await api('/api/service/priorities',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ranks})});
    status.textContent = '저장했습니다. 다음 자동 요청부터 적용됩니다.';
  } catch(error) { status.textContent = error.message; }
  finally { routingRankBusy = false; inputs.forEach(input=>input.disabled=false); }
}
