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
  } catch (e) {
    document.getElementById('category_status').textContent = e.message;
  } finally {
    categorySaving = false;
    document.getElementById('category_apply').disabled = false;
  }
}
