(() => {
  'use strict';
  const box = document.getElementById('tab-runs');
  const latest = box.querySelector('strong'), list = box.querySelector('ol');
  const meter = document.getElementById('tab-progress');
  const bar = meter.querySelector('progress'), count = meter.querySelector('span');
  const {timingText, serverClock} = window.photoBrowserJobRecords;
  const states = {queued:'대기', running:'실행 중', stopping:'중지 요청', completed:'완료',
    failed:'실패', stopped:'중지됨', interrupted:'중단', paused_low_space:'공간 부족', blocked_low_space:'공간 부족'};
  const active = row => ['running','queued','stopping'].includes(row.status);
  const number = n => n.toLocaleString('ko-KR');
  const summary = document.getElementById('library-summary');
  let history = {}, last, revision = 0, clock = Date.now;
  function line(row) {
    const partial = row.status === 'completed' && row.progress?.label === '전체 소스' &&
      row.progress.processed < row.progress.total;
    const status = partial ? '이번 회차 완료' : states[row.status] || row.status;
    return row.label + ' · ' + status + ' · ' + timingText(row, clock());
  }
  function showProgress(row) {
    const p = row?.progress;
    meter.hidden = !row || (!active(row) && !p);
    if (meter.hidden) return;
    if (p?.total > 0) {
      const percent = Math.floor(p.processed * 1000 / p.total) / 10;
      count.textContent = p.label + ' ' + number(p.processed) + ' / ' + number(p.total) + ' (' + percent + '%)';
      bar.hidden = false;
      bar.max = p.total;
      bar.value = p.processed;
    } else {
      bar.hidden = !active(row);
      bar.removeAttribute('value');
      if (p?.found != null) count.textContent = '파일 목록 확인 · ' + number(p.found) + '개 발견';
      else count.textContent = p?.total === 0 ? '처리 대상 없음' : '진행 중 · 전체 건수 미확정';
    }
  }
  function render() {
    const tab = document.querySelector('.tabs [aria-pressed="true"]');
    const panel = summary.open ? 'library-summary' : tab?.dataset.tab?.replace(/-panel$/, '');
    const rows = history[panel] || [];
    const current = rows.find(active) || rows[0];
    const key = panel + JSON.stringify(rows);
    if (key === last && !rows.some(active)) return;
    last = key;
    latest.textContent = (summary.open ? '소스·분류·사용자 현황' : tab?.textContent || '') + ' · ' +
      (current ? line(current) : '실행 기록 없음');
    showProgress(current);
    list.replaceChildren(...rows.map(row => {
      const li = document.createElement('li');
      li.textContent = line(row);
      return li;
    }));
    box.querySelector('details').hidden = rows.length === 0;
  }
  async function update() {
    if (document.hidden) return;
    const version = ++revision;
    try {
      const response = await fetch('api/tab-runs', {cache:'no-store'});
      if (!response.ok) throw Error();
      const data = await response.json();
      if (version !== revision) return;
      const sampled = response.headers.get('X-Photo-Server-Time');
      clock = serverClock(sampled);
      for (const row of data.similar || []) {
        if (active(row) && Number.isFinite(row.elapsed_ms)) row.server_time = sampled;
      }
      history = data;
      render();
    } catch {
      if (version !== revision) return;
      last = null;
      latest.textContent = '탭 실행 기록을 불러오지 못했습니다.';
      meter.hidden = true;
    }
  }
  new MutationObserver(() => {
    if (summary.open) summary.open = false;
    render();
  }).observe(document.querySelector('.tabs'), {
    attributes:true, subtree:true, attributeFilter:['aria-pressed']
  });
  summary.addEventListener('toggle', render);
  document.addEventListener('visibilitychange', update);
  update();
  setInterval(update, 3000);
  setInterval(() => { if (!document.hidden && last !== null) render(); }, 1000);
})();
