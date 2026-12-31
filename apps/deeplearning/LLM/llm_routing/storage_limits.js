const storageLimitFields = {memory:['max_file_bytes','total_text_bytes'],documents:['result_limit','chunk_bytes','text_limit','upload_limit']};
const storageLimitsBusy = new Set();
const storageLimitsSequence = {memory:0,documents:0};
function storageLimitsRender(kind,limits) {
  for (const key of storageLimitFields[kind]) document.getElementById(`${kind}_limit_${key}`).value = limits[key]/(key==='result_limit'?1:1048576);
}
async function loadStorageLimits(kind) {
  if (!storageLimitFields[kind] || storageLimitsBusy.has(kind)) return;
  const sequence = ++storageLimitsSequence[kind];
  try {
    const data = await api('/api/storage-limits/'+kind);
    if (sequence===storageLimitsSequence[kind]) {
      storageLimitsRender(kind,data.limits);
      document.getElementById(kind+'_limits_status').textContent='현재 저장된 보관 한도입니다.';
    }
  } catch(error) { if(sequence===storageLimitsSequence[kind]) document.getElementById(kind+'_limits_status').textContent=error.message||String(error); }
}
function showStorageLimitPassword(kind) {
  if (!storageLimitFields[kind] || storageLimitsBusy.has(kind)) return;
  ++storageLimitsSequence[kind];
  document.getElementById(kind+'_limits_password').value='';
  document.getElementById(kind+'_limits_confirm').hidden=false;
  document.getElementById(kind+'_limits_password').focus();
}
function cancelStorageLimitPassword(kind) {
  document.getElementById(kind+'_limits_password').value='';
  document.getElementById(kind+'_limits_confirm').hidden=true;
}
async function saveStorageLimits(kind) {
  if (!storageLimitFields[kind] || storageLimitsBusy.has(kind)) return;
  const input=document.getElementById(kind+'_limits_password'),password=input.value;
  input.value='';
  if(!password) { document.getElementById(kind+'_limits_status').textContent='접속 메인 암호를 입력하세요.'; return; }
  const payload={password};
  for(const key of storageLimitFields[kind]) payload[key]=Number(document.getElementById(`${kind}_limit_${key}`).value)*(key==='result_limit'?1:1048576);
  storageLimitsBusy.add(kind);
  ++storageLimitsSequence[kind];
  document.getElementById(kind+'_limits_apply').disabled=true;
  document.getElementById(kind+'_limits_save').disabled=true;
  try {
    const data=await api('/api/storage-limits/'+kind,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    storageLimitsRender(kind,data.limits);
    cancelStorageLimitPassword(kind);
    document.getElementById(kind+'_limits_status').textContent='보관 한도를 저장·적용했습니다.';
    if(kind==='documents' && typeof loadDocumentPage==='function') await loadDocumentPage(docPage);
  } catch(error) { document.getElementById(kind+'_limits_status').textContent=error.message||String(error); }
  finally {
    storageLimitsBusy.delete(kind);
    document.getElementById(kind+'_limits_apply').disabled=false;
    document.getElementById(kind+'_limits_save').disabled=false;
  }
}

let categoryLimits = null;
let categorySaving = false;
let categorySequence = 0;
function renderCategoryLimits() {
  if (!categoryLimits) return;
  const name = document.getElementById('category_path').value.trim();
  const entry = Object.hasOwn(categoryLimits, name) ? categoryLimits[name] : {};
  document.getElementById('category_count').value = entry.max_count || 0;
  document.getElementById('category_size').value = (entry.max_bytes || 0) / 1048576;
  document.getElementById('category_status').textContent = (name || '미분류') + ' · 현재 저장된 한도입니다.';
}
async function loadCategoryLimits() {
  if (categorySaving) return;
  const seq = ++categorySequence;
  try {
    const data = await api('/api/storage-limits/categories');
    if (seq !== categorySequence) return;
    categoryLimits = data.limits;
    renderCategoryLimits();
    document.getElementById('category_apply').disabled = false;
  } catch (e) {
    document.getElementById('category_status').textContent = e.message;
  }
}
async function saveCategoryLimits(form) {
  if (!categoryLimits || categorySaving) return;
  const name = document.getElementById('category_path').value.trim();
  const password = form.elements.password;
  const payload = {category_path:name ? name.split('/') : [], password:password.value,
    max_count:Number(document.getElementById('category_count').value),
    max_bytes:Math.round(Number(document.getElementById('category_size').value)*1048576)};
  password.value = '';
  categorySaving = true;
  ++categorySequence;
  document.getElementById('category_apply').disabled = true;
  try {
    const data = await api('/api/storage-limits/categories',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    categoryLimits = data.limits;
    renderCategoryLimits();
    document.getElementById('category_status').textContent = (name || '미분류') + ' 한도를 저장했습니다.';
    loadCategoryUsage();
  } catch (e) {
    document.getElementById('category_status').textContent = e.message;
  } finally {
    categorySaving = false;
    document.getElementById('category_apply').disabled = false;
  }
}

let usageSequence = 0;
function usageBytes(bytes) {
  const units = ['B','KiB','MiB','GiB','TiB'];
  const i = Math.min(units.length-1, Math.floor(Math.log2(Math.max(1, bytes))/10));
  return `<span title="${bytes.toLocaleString('ko-KR')} B">${(bytes/1024**i).toLocaleString('ko-KR',{maximumFractionDigits:2})} ${units[i]}</span>`;
}
function renderCategoryUsage(rows) {
  const limitCell = (n,max,format) => `<td class="${max && n>=max ? 'at-limit' : ''}">${format(n)} / ${max ? format(max) : '무제한'}</td>`;
  const fields = ['db_bytes','image_bytes','ocr_bytes','metadata_bytes','total_bytes'];
  const sizes = row => fields.map(key=>`<td>${usageBytes(row[key])}</td>`).join('');
  const count = n => n.toLocaleString('ko-KR')+'건';
  const sum = key => rows.reduce((total,row)=>total+row[key],0);
  const body = rows.map(row=>{
    const parts = row.db_files.filter(path=>path!==row.db_path);
    const extra = parts.length ? `<details><summary>분할 파일 ${parts.length}개</summary>${parts.map(path=>`<code>${esc(path)}</code>`).join('<br>')}</details>` : '';
    return `<tr><th scope="row">${esc(row.category || '미분류')}</th>
      <td><code>${esc(row.db_path)}</code>${row.db_files.length ? '' : ' (생성 전)'}${extra}</td>
      ${limitCell(row.count,row.max_count,count)}${sizes(row)}${limitCell(row.used_bytes,row.max_bytes,usageBytes)}</tr>`;
  }).join('');
  document.getElementById('category_usage_body').innerHTML = body +
    `<tr><th scope="row" colspan="2">전체 합계</th><td>${count(sum('count'))}</td>${sizes(Object.fromEntries(fields.map(key=>[key,sum(key)])))}<td>${usageBytes(sum('used_bytes'))}</td></tr>`;
}
async function loadCategoryUsage() {
  const seq = ++usageSequence;
  const status = document.getElementById('category_usage_status');
  status.textContent = '집계 중…';
  try {
    const data = await api('/api/storage-limits/category-usage');
    if (seq !== usageSequence) return;
    renderCategoryUsage(data.rows);
    status.textContent = '전체 기억 ID · '+new Date().toLocaleTimeString('ko-KR')+' 기준';
  } catch (e) {
    if (seq === usageSequence) status.textContent = '사용량 조회 실패 · '+e.message;
  }
}

let dbHistoryPage = 1;
let dbHistorySequence = 0;
function dbHistoryTime(value) {
  if (!value || !Number.isFinite(Date.parse(value))) return '확인 불가';
  const date = new Date(value).toLocaleString('sv-SE',{timeZone:'Asia/Seoul'});
  return `<time title="${esc(value)}">${esc(date)}</time>`;
}
function dbHistoryRow(row) {
  const event = {migration:'마이그레이션',create:'신규 생성',validated:'검증 완료',restore:'복원'}[row.event] || row.event;
  const hash = row.commit_hash;
  const commit = hash ? `<details><summary><code>${esc(hash.slice(0,12))}</code></summary><code>${esc(hash)}</code></details>` : '확인 불가';
  const changes = row.dirty === 1 ? '<small class="warning">미커밋 변경 있음</small>' :
    row.dirty === 0 ? '' : '<small>변경 여부 미확인</small>';
  const backup = row.backup_path ? `<code>${esc(row.backup_path)}</code>` +
    (row.backup_exists ? '<small>폴더 있음</small>' : '<small class="warning">폴더 없음</small>') : '—';
  return `<tr><td>${esc(event)}</td><td>${dbHistoryTime(row.recorded_at)}</td><td>v${esc(row.layout_version)}</td>
    <td>${commit}${changes}</td><td>${dbHistoryTime(row.committed_at)}</td>
    <td><code>${esc(row.git_url || '확인 불가')}</code></td><td>${backup}</td></tr>`;
}
async function loadDbHistory(page) {
  const seq = ++dbHistorySequence;
  const el = id => document.getElementById(id);
  const event = el('db_event').value;
  el('db_prev').disabled = el('db_next').disabled = true;
  el('db_history_status').textContent = '조회 중…';
  try {
    const data = await api('/api/storage-limits/db-history?page='+page+'&event='+encodeURIComponent(event));
    if (seq !== dbHistorySequence) return;
    dbHistoryPage = data.page;
    el('db_history_rows').innerHTML = data.rows.map(dbHistoryRow).join('') ||
      '<tr><td colspan="7">해당하는 DB 이력이 없습니다.</td></tr>';
    el('db_history_status').textContent = `${data.page} / ${data.pages} · 총 ${data.total}건`;
    el('db_prev').disabled = data.page <= 1;
    el('db_next').disabled = data.page >= data.pages;
  } catch (e) {
    if (seq !== dbHistorySequence) return;
    el('db_history_rows').innerHTML = '';
    el('db_history_status').textContent = '이력 조회 실패 · '+e.message;
  }
}

let memoryBackups = [];
let backupBusy = false;
let backupUploadPreview = null;
const backupField = key => document.getElementById('backup_'+key);
function showBackupPath() {
  const item = memoryBackups.find(row=>row.id===backupField('choice').value);
  backupField('path').textContent = item ? item.path : '';
  for (const key of ['restore','download','delete']) backupField(key).disabled = backupBusy || !item;
  backupField('upload_restore').disabled = backupBusy || !backupUploadPreview;
  backupField('upload_settings').disabled = backupBusy || !backupUploadPreview?.server_list_included;
  backupField('password').value = '';
}
function setBackupBusy(busy) {
  backupBusy = busy;
  for (const key of ['create','refresh','choice','password','upload_file','upload_password','upload_restore','upload_preview','upload_settings','restore_servers','restore_priorities']) backupField(key).disabled = busy;
  showBackupPath();
}
async function refreshBackupChoices(selected='') {
  const data = await api('/api/memory-backups');
  memoryBackups = data.items;
  const select = backupField('choice');
  select.replaceChildren(new Option(memoryBackups.length ? '백업을 선택하세요' : '저장된 백업이 없습니다',''));
  const labels = {manual:'수동',automatic:'복원 전 자동',migration:'구형 DB 이전'};
  for (const item of memoryBackups) {
    const date = new Date(item.created).toLocaleString('sv-SE',{timeZone:'Asia/Seoul'});
    const size = item.size == null ? '' : ' · '+(item.size/1048576).toFixed(2)+' MiB';
    const servers = item.server_list_included ? ` · 서버 ${item.server_count}개 포함` : ' · 서버 목록 없음';
    select.add(new Option(`${date} KST · ${labels[item.kind]}${size}${servers} · ${item.commit?.slice(0,12)||'버전 미확인'} · ${item.id.slice(-8)}`,item.id));
  }
  select.value = selected;
}
async function loadMemoryBackups() {
  if (backupBusy) return;
  setBackupBusy(true);
  try {
    await refreshBackupChoices();
    backupField('status').textContent = '백업 '+memoryBackups.length+'개';
  } catch (e) { backupField('status').textContent = e.message; }
  finally { setBackupBusy(false); }
}
function downloadMemoryBackup() {
  const id = backupField('choice').value;
  if (!backupBusy && id) window.location.assign('/api/memory-backups/download?id='+encodeURIComponent(id));
}
async function changeMemoryBackup(action) {
  const deleting = action === 'delete';
  const restore = action === true;
  if (backupBusy) return;
  const payload = {};
  if (restore || deleting) {
    const choice = backupField('choice');
    if (!choice.value || !backupField('password').value) { backupField('password').reportValidity(); return; }
    const password = backupField('password').value;
    backupField('password').value = '';
    const name = choice.selectedOptions[0].text;
    const question = deleting
      ? '이 백업을 영구 삭제할까요?\n'+name+'\n현재 기억은 유지되며 삭제한 백업은 되돌릴 수 없습니다.'
      : '모든 사용자의 기억을 다음 백업으로 복원할까요?\n'+name+'\n현재 상태는 교체 전에 자동 백업합니다.';
    if (!window.confirm(question)) return;
    Object.assign(payload,{id:choice.value,password,confirmed:true});
  }
  setBackupBusy(true);
  const status = backupField('status');
  status.textContent = deleting ? '백업 삭제 중…' : restore ? '백업 검증 및 복원 중…' : '전체 기억 백업 중…';
  try {
    const result = await api('/api/memory-backups'+(deleting?'/delete':restore?'/restore':''),{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    status.textContent = deleting ? '선택한 백업을 삭제했습니다.' : (restore ? '복원 완료 (현재 서버 설정 유지). 복원 전 자동 백업 경로 ' : 'DB 및 LLM 서버 목록 백업 완료. 저장 경로 ')+result.backup.path;
    if (restore) {
      loadDbHistory(1);
      loadStorageLimits('memory');
      loadCategoryLimits();
      loadPhotoLimits();
      browseMemories(true);
    }
    try { await refreshBackupChoices(restore || deleting ? '' : result.backup.id); }
    catch (e) { status.textContent += ' · 목록 갱신 실패 '+e.message; }
  } catch (e) { status.textContent = e.message; }
  finally { setBackupBusy(false); }
}

function clearBackupUploadPreview() {
  backupUploadPreview = null;
  backupField('upload_restore').disabled = true;
  backupField('upload_settings').disabled = true;
  backupField('restore_servers').checked = false;
  backupField('restore_priorities').checked = false;
  backupField('upload_info').textContent = '미리보기에서 생성 시각과 저장된 메모 수를 확인하세요.';
}
async function previewMemoryBackup() {
  if (backupBusy) return;
  clearBackupUploadPreview();
  const file = backupField('upload_file').files[0];
  const password = backupField('upload_password').value;
  backupField('upload_password').value = '';
  if (!file || !password) { backupField('status').textContent = '백업 ZIP과 접속 메인 암호를 입력하세요.'; return; }
  if (!file.name.toLowerCase().endsWith('.zip') || !file.size || file.size > 2 * 1024**3) {
    backupField('status').textContent = '2 GiB 이하의 백업 ZIP을 선택하세요.'; return;
  }
  setBackupBusy(true);
  backupField('status').textContent = 'ZIP 업로드·무결성 검증·메모 수 확인 중… 현재 DB는 변경하지 않습니다.';
  try {
    const result = await api('/api/memory-backups/upload-preview', {method:'POST',
      headers:{'Content-Type':'application/zip','X-Memory-Restore-Password':encodeURIComponent(password)}, body:file});
    backupUploadPreview = {file, ...result.preview};
    const created = result.preview.created ? new Date(result.preview.created).toLocaleString('sv-SE',{timeZone:'Asia/Seoul'})+' KST' : '생성 시각 정보 없음 (구형 백업)';
    backupField('upload_info').textContent = `백업 생성 시각: ${created}\n저장된 메모: ${result.preview.memory_count}건 (사진 OCR ${result.preview.photo_count}건 포함)\n기억 ID: ${result.preview.owner_count}개\nLLM 서버 목록: ${result.preview.server_list_included ? result.preview.server_count+'개 포함 (DB 복원 시 현재 서버 설정 유지)' : '포함되지 않음 (이전 백업)'}\n모델 우선순위: ${result.preview.priorities_included ? '포함' : '없음'}`;
    backupField('status').textContent = '미리보기 완료. 내용을 확인하고 메인 암호를 다시 입력한 후 복원하세요.';
  } catch(error) { backupField('status').textContent = '미리보기 실패 · '+error.message; }
  finally { setBackupBusy(false); }
}
async function uploadMemoryBackup(settingsOnly=false) {
  if (backupBusy) return;
  const file = backupField('upload_file').files[0];
  const password = backupField('upload_password').value;
  if (!file) { backupField('upload_file').reportValidity(); return; }
  if (!password) { backupField('upload_password').reportValidity(); return; }
  backupField('upload_password').value = '';
  const status = backupField('status');
  if (!backupUploadPreview || backupUploadPreview.file !== file) { status.textContent = '선택한 ZIP의 미리보기를 먼저 실행하세요.'; return; }
  const servers = settingsOnly && backupField('restore_servers').checked;
  const priorities = settingsOnly && backupField('restore_priorities').checked;
  if (settingsOnly && (!servers && !priorities)) { status.textContent = '복원할 LLM 설정을 선택하세요.'; return; }
  if (settingsOnly && (!backupUploadPreview.server_list_included || (priorities && !backupUploadPreview.priorities_included))) {
    status.textContent = '선택한 설정이 백업 ZIP에 없습니다.'; return;
  }
  if (!file.name.toLowerCase().endsWith('.zip') || !file.size || file.size > 2 * 1024**3) {
    status.textContent = '비어 있지 않은 2 GiB 이하의 백업 ZIP을 선택하세요.';
    return;
  }
  if (!window.confirm(settingsOnly ? `선택한 LLM 설정을 복원할까요?\n${servers ? '서버 목록 · ' : ''}${priorities ? '모델 우선순위' : ''}\n현재 설정과 DB는 먼저 자동 백업됩니다. 기억 DB는 유지됩니다.\n우선순위만 복원할 경우 현재 서버 ID와 일치해야 적용됩니다.` : `다운로드한 백업 ZIP으로 모든 사용자의 기억을 교체할까요?\n${file.name}\n저장된 메모 ${backupUploadPreview.memory_count}건 · 기억 ID ${backupUploadPreview.owner_count}개\n현재 DB는 검증 후 교체 직전에 자동 백업됩니다.`)) return;
  setBackupBusy(true);
  status.textContent = 'ZIP 업로드·검증·자동 백업·복원 중… 창을 닫지 마세요.';
  try {
    const result = await api('/api/memory-backups/'+(settingsOnly?'upload-settings':'upload-restore'), {
      method:'POST', headers:{'Content-Type':'application/zip',
        'X-Memory-Restore-Password':encodeURIComponent(password), 'X-Memory-Restore-Confirmed':'true',
        'X-Memory-Archive-Digest':backupUploadPreview.archive_digest,
        'X-Restore-Servers':servers?'true':'false','X-Restore-Priorities':priorities?'true':'false'},
      body:file});
    status.textContent = (settingsOnly?'선택한 LLM 설정 복원 완료.':'ZIP 복원 완료.')+' 복원 전 자동 백업 경로 '+result.backup.path;
    backupField('upload_file').value = '';
    clearBackupUploadPreview();
    loadDbHistory(1);
    loadStorageLimits('memory');
    loadCategoryLimits();
    loadPhotoLimits();
    browseMemories(true);
    try { await refreshBackupChoices(result.backup.id); }
    catch (error) { status.textContent += ' · 백업 목록 갱신 실패 '+error.message; }
  } catch (error) { status.textContent = 'ZIP 복원 실패 · '+error.message; }
  finally { setBackupBusy(false); }
}
