(() => {
  const form = document.getElementById('retention-form');
  if (!form) return;
  const fields = document.getElementById('retention-fields');
  const status = document.getElementById('retention-status');
  const result = document.getElementById('retention-result');
  const states = {preview: '검사 완료', completed: '정리 완료', failed: '실패', partial_apply: '일부 정리'};
  const size = bytes => (bytes / 1048576).toLocaleString('ko-KR', {maximumFractionDigits: 2}) + ' MiB';

  async function load(policy) {
    fields.disabled = true;
    try {
      const response = await fetch('api/db-retention', policy ? {
        method: 'PUT', headers: {'Content-Type': 'application/json', 'X-Photo-Browser': '1'},
        body: JSON.stringify(policy)
      } : {cache: 'no-store'});
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '정책 조회 실패');
      for (const [key, value] of Object.entries(data.policy)) form.elements.namedItem(key).value = value;
      status.dataset.warning = String(data.warning);
      status.textContent = (policy ? '저장 완료 · ' : '') + (data.warning ? '용량 경고 · ' : '') +
        'DB 디스크 사용률 ' + (data.disk_percent == null ? '확인 불가' : data.disk_percent + '%');
      const last = data.last;
      result.textContent = last ? '최근 실행 ' + new Date(last.finished_at).toLocaleString('ko-KR') +
        ' · ' + (states[last.status] || last.status) + ' · ' + (last.error ||
        `후보 ${last.candidates}개 (${size(last.candidate_bytes)}) · 삭제 ${last.deleted}개 (${size(last.deleted_bytes)})`)
        : '최근 실행 기록 없음';
      fields.disabled = false;
    } catch (error) {
      status.textContent = error.message;
      fields.disabled = !policy;
    }
  }

  form.onsubmit = event => {
    event.preventDefault();
    const policy = Object.fromEntries(new FormData(form));
    if (policy.mode === 'auto' && !confirm('정책에 따라 검증된 과거 JSON을 영구 삭제하도록 설정할까요?')) return;
    for (const key of Object.keys(policy)) if (key !== 'mode') policy[key] = Number(policy[key]);
    load(policy);
  };
  load();
})();
