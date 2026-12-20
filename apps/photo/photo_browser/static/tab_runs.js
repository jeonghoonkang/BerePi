(() => {
  'use strict';
  const box = document.getElementById('tab-runs');
  const latest = box.querySelector('strong'), list = box.querySelector('ol');
  const states = {queued:'대기', running:'실행 중', stopping:'중지 요청', completed:'완료',
    failed:'실패', stopped:'중지', interrupted:'중단', paused_low_space:'공간 부족', blocked_low_space:'공간 부족'};
  const clock = new Intl.DateTimeFormat('ko-KR', {
    timeZone:'Asia/Seoul', dateStyle:'medium', timeStyle:'medium'
  });
  const stamp = value => value ? clock.format(new Date(value)) : '기록 없음';
  const line = row => {
    const active = ['running','queued','stopping'].includes(row.status);
    return row.label + ' · ' + (states[row.status] || row.status) + ' · 시작 ' + stamp(row.started_at)
      + ' · 종료 ' + (active ? '진행 중' : stamp(row.finished_at));
  };
  const summary = document.getElementById('library-summary');
  let history = {}, last, revision = 0;
  function render() {
    const tab = document.querySelector('.tabs [aria-pressed="true"]');
    const panel = summary.open ? 'library-summary' : tab?.dataset.tab?.replace(/-panel$/, '');
    const rows = history[panel] || [];
    const key = panel + JSON.stringify(rows);
    if (key === last) return;
    last = key;
    latest.textContent = (summary.open ? '소스·분류·사용자 현황' : tab?.textContent || '') + ' · ' +
      (rows.length ? line(rows[0]) : '실행 기록 없음');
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
      history = data;
      render();
    } catch {
      if (version !== revision) return;
      last = null;
      latest.textContent = '탭 실행 기록을 불러오지 못했습니다.';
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
})();
