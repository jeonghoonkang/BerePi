let docPage = 1;
let docWatchTimer = null;
let docResultSequence = 0;
const docSize = bytes => `${(Number(bytes || 0)/1048576).toFixed(2)} MiB`;
const docDate = value => value ? new Date(Number(value)*1000).toLocaleString() : '미기록';
const docTokens = value => Number.isInteger(value) && value >= 0 ? `${value.toLocaleString()} 토큰` : '미기록';
const docDuration = value => value == null ? '미기록' : `${Math.floor(Number(value)/3600)}시간 ${Math.floor(Number(value)%3600/60)}분 ${(Number(value)%60).toFixed(1)}초`;
function documentStatus(text) { document.getElementById('doc_status').textContent = text; }
async function loadDocumentPage(page = 1) {
  try {
    const data = await api(`/api/documents?page=${Math.max(1, page)}`);
    docPage = data.page;
    document.getElementById('doc_page').textContent = `${data.page} / ${data.pages} · ${data.total_count} / ${data.result_limit}건`;
    document.getElementById('doc_prev').disabled = data.page <= 1;
    document.getElementById('doc_next').disabled = data.page >= data.pages;
    document.getElementById('doc_storage').textContent = `결과 TXT ${docSize(data.text_bytes)} / ${docSize(data.text_limit)} · 파일당 최대 ${docSize(data.chunk_limit)} · 원본 ${data.upload_count}개, ${docSize(data.upload_bytes)} / ${docSize(data.upload_limit)} · 자동 정리 원본 ${data.pruned_uploads}개 / 결과 ${data.pruned_results}건`;
    document.getElementById('doc_rows').innerHTML = data.items.map(row => {
      if (!/^[0-9a-f]{32}$/.test(row.id) || !/^[0-9a-f]{32}$/.test(row.source_id)) return '';
      const usage = row.model_usage || [{model:row.model}];
      const models = [...new Set(usage.map(item=>item.model).filter(Boolean))].map(esc).join('<br>') || '미기록';
      const gpus = row.model_usage?.length ? [...new Set(usage.map(item=>`${item.model ? item.model+' → ' : ''}${item.gpu_basis==='configured' ? (item.gpu || 'GPU 미기록') : item.gpu_basis==='server-auto' ? '서버 자동 선택'+(item.gpu ? ' ('+item.gpu+')' : '') : 'GPU 미기록'}${item.host ? ' · '+item.host+(item.port ? ':'+item.port : '') : ''}`))].map(esc).join('<br>') : '미기록';
      return `<tr><td>${esc(row.name)}${row.partial ? ' · 최종 통합 미완료' : ''}</td><td>${row.task === 'extract' ? '정보 추출' : '요약'}</td><td>${esc(docDate(row.created_at))}</td><td>${esc(docDate(row.started_at))}</td><td>${esc(docDate(row.finished_at))}</td><td>${esc(docDuration(row.duration_seconds))}</td><td>${esc(docTokens(row.output_tokens))}</td><td>${models}</td><td>${gpus || '미기록'}</td><td><button onclick="openDocumentResult('${row.id}')">보기</button> <button class="danger" onclick="deleteDocumentResult('${row.id}')">전체 삭제</button> <button ${row.source_available?'':'disabled'} onclick="deleteDocumentResult('${row.id}', 'source')">원본만 삭제</button> <a href="/api/documents/results/${row.id}/download">TXT 다운로드</a> ${row.source_available ? `<a href="/api/documents/uploads/${row.source_id}">원본 다운로드</a>` : '원본 자동 정리됨'}</td></tr>`;
    }).join('') || '<tr><td colspan="10">저장된 결과가 없습니다.</td></tr>';
    document.getElementById('doc_jobs').innerHTML = data.jobs.map(job => /^[0-9a-f]{32}$/.test(job.id) ? `<div><button onclick="watchDocumentJob('${job.id}')">상태 보기</button> ${esc(job.name)} · ${esc(job.status)} · ${esc(job.error || job.progress)}</div>` : '').join('') || '진행 중이거나 실패한 작업이 없습니다.';
    return data;
  } catch (error) { documentStatus(error.message || String(error)); }
}
async function loadDocumentLibrary() {
  const select = document.getElementById('doc_target');
  const chosen = select.value;
  select.innerHTML = '<option value="">자동 선택</option>' + (state.targets || []).filter(row => row.enabled !== false).map(row => `<option value="${esc(row.id)}">${esc(row.name || row.id)} · ${esc(row.model || '기본 모델')}</option>`).join('');
  if (chosen) select.value = chosen;
  await loadDocumentPage(docPage);
  const last = localStorage.getItem('llmRoutingDocumentJob');
  if (last && /^[0-9a-f]{32}$/.test(last)) watchDocumentJob(last);
}
async function openDocumentResult(id) {
  const sequence = ++docResultSequence;
  try {
    const data = await api(`/api/documents/results/${id}`);
    if (sequence === docResultSequence) {
      document.getElementById('doc_result').textContent = data.result.text;
      document.getElementById('doc_result_finished').textContent = `· 종료 시간: ${docDate(data.result.finished_at)} · 출력 토큰: ${docTokens(data.result.output_tokens)}`;
    }
  } catch (error) { if (sequence === docResultSequence) documentStatus(error.message || String(error)); }
}
let docWatchedId = '';
async function watchDocumentJob(id) {
  if (!/^[0-9a-f]{32}$/.test(id)) return;
  clearTimeout(docWatchTimer);
  docWatchedId = id;
  try {
    const data = await api(`/api/documents/jobs/${id}`);
    if (docWatchedId !== id) return;
    const job = data.job;
    document.getElementById('doc_progress').textContent = job.progress || '';
    if (job.status === 'done' || job.status === 'partial') {
      documentStatus(job.status === 'partial' ? '일부 결과를 저장했습니다. 최종 통합은 완료되지 않았습니다.' : '처리 및 TXT 저장을 완료했습니다.');
      await openDocumentResult(job.result_id);
      await loadDocumentPage(docPage);
    } else if (job.status === 'error') {
      documentStatus('처리 오류: ' + job.error);
      await loadDocumentPage(docPage);
    } else {
      documentStatus('문서를 처리하고 있습니다. 다른 탭을 사용해도 서버 처리는 계속됩니다.');
      docWatchTimer = setTimeout(() => watchDocumentJob(id), 2000);
    }
  } catch (error) { if (docWatchedId === id) documentStatus('상태 확인 실패: ' + (error.message || String(error)) + ' · 새로고침으로 다시 확인하세요.'); }
}
async function submitDocument() {
  const button = document.getElementById('doc_submit');
  if (button.disabled) return;
  button.disabled = true;
  try {
    const file = document.getElementById('doc_file').files[0];
    if (file && (!file.size || file.size > 20*1024*1024)) throw new Error('비어 있지 않은 20MiB 이하 파일 하나를 선택하세요.');
    const task = document.getElementById('doc_task').value;
    const instruction = document.getElementById('doc_instruction').value.trim();
    if (task === 'extract' && !instruction) throw new Error('추출할 항목을 입력하세요.');
    documentStatus('파일을 업로드하고 있습니다.');
    let payload = {task, instruction, target_id:document.getElementById('doc_target').value,
      model:document.getElementById('doc_model').value.trim(), timeout:Number(document.getElementById('doc_timeout').value),
      files:file ? [{name:file.name, content_base64:await promptFileBase64(file)}] : []};
    if (!file) payload = await resolveStoredDocumentFiles(payload);
    const data = await api('/api/documents/jobs', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
    if (file && document.getElementById('doc_file').files[0]===file) document.getElementById('doc_file').value='';
    localStorage.setItem('llmRoutingDocumentJob', data.job.id);
    await watchDocumentJob(data.job.id);
  } catch (error) { documentStatus(error.message || String(error)); }
  finally { button.disabled = false; }
}

const docDeleting = new Set();
async function deleteDocumentResult(id, mode='all') {
  if (!/^[0-9a-f]{32}$/.test(id) || docDeleting.has(id)) return;
  if (!['all','source'].includes(mode)) return;
  const question = mode==='source' ? '업로드 원본 파일만 삭제할까요? 요청 내용과 요약·추출 결과 TXT는 그대로 유지됩니다. 삭제한 원본은 복구할 수 없습니다.' : '이 요약·추출 결과 TXT와 업로드 원본을 함께 삭제할까요? 삭제 후 복구할 수 없습니다.';
  if (!window.confirm(question)) return;
  docDeleting.add(id);
  try {
    const data = await api(`/api/documents/results/${id}/delete`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({confirmed:true, mode})});
    if (mode==='all' && docWatchedId === id) {
      clearTimeout(docWatchTimer);
      docWatchedId = '';
      document.getElementById('doc_progress').textContent = '';
    }
    if (mode==='all' && localStorage.getItem('llmRoutingDocumentJob') === id) localStorage.removeItem('llmRoutingDocumentJob');
    if (mode==='all') {
      ++docResultSequence;
      document.getElementById('doc_result').textContent = '';
      document.getElementById('doc_result_finished').textContent = '';
    }
    await loadDocumentPage(docPage);
    documentStatus(data.message || '삭제했습니다.');
  } catch (error) { documentStatus('삭제 실패: '+(error.message||String(error))); }
  finally { docDeleting.delete(id); }
}
