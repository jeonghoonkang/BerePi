let photoLimitsBusy = false;
let photoLimitsSequence = 0;
function renderPhotoLimits(limits) {
  document.getElementById('photo_limit_count').value = limits.result_limit;
  for (const [id,key] of [['chunk','chunk_bytes'],['text','text_limit'],['upload','upload_limit']]) {
    document.getElementById('photo_limit_'+id).value = limits[key]/1048576;
  }
}
async function loadPhotoLimits() {
  if (photoLimitsBusy) return;
  const sequence = ++photoLimitsSequence;
  try {
    const data = await api('/api/telegram/photo-limits');
    if (sequence === photoLimitsSequence) {
      renderPhotoLimits(data.limits);
      document.getElementById('photo_limits_status').textContent = '현재 저장된 사진 보관 한도입니다.';
    }
  } catch (error) {
    if (sequence === photoLimitsSequence) document.getElementById('photo_limits_status').textContent = error.message || String(error);
  }
}
function showPhotoLimitPassword() {
  if (photoLimitsBusy) return;
  ++photoLimitsSequence;
  document.getElementById('photo_limits_password').value = '';
  document.getElementById('photo_limits_confirm').hidden = false;
  document.getElementById('photo_limits_password').focus();
}
function cancelPhotoLimitPassword() {
  document.getElementById('photo_limits_password').value = '';
  document.getElementById('photo_limits_confirm').hidden = true;
}
async function savePhotoLimits() {
  if (photoLimitsBusy) return;
  const passwordInput = document.getElementById('photo_limits_password');
  const password = passwordInput.value;
  passwordInput.value = '';
  if (!password) {
    document.getElementById('photo_limits_status').textContent = '접속 메인 암호를 입력하세요.';
    return;
  }
  const payload = {password,result_limit:Number(document.getElementById('photo_limit_count').value)};
  for (const [id,key] of [['chunk','chunk_bytes'],['text','text_limit'],['upload','upload_limit']]) {
    payload[key] = Number(document.getElementById('photo_limit_'+id).value)*1048576;
  }
  photoLimitsBusy = true;
  ++photoLimitsSequence;
  document.getElementById('photo_limits_apply').disabled = true;
  document.getElementById('photo_limits_save').disabled = true;
  try {
    const data = await api('/api/telegram/photo-limits',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    renderPhotoLimits(data.limits);
    cancelPhotoLimitPassword();
    document.getElementById('photo_limits_status').textContent = '사진 보관 한도를 저장·적용했습니다.';
  } catch (error) {
    document.getElementById('photo_limits_status').textContent = error.message || String(error);
  } finally {
    photoLimitsBusy = false;
    document.getElementById('photo_limits_apply').disabled = false;
    document.getElementById('photo_limits_save').disabled = false;
  }
}
