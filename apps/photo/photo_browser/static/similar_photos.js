(() => {
  'use strict';
  const el = name => document.getElementById('similar-' + name);
  const number = value => value.toLocaleString('ko-KR');
  const make = (tag, text) => {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    return item;
  };
  const selected = () => Array.from(el('sources').querySelectorAll('input:checked'), input => input.value);
  let page, timer, jobId, pending, generation = 0;
  async function api(path, data) {
    const res = await fetch('api/' + path, {
      method: data ? 'POST' : 'GET', cache: 'no-store',
      headers: {'Content-Type': 'application/json', 'X-Photo-Browser': '1'},
      body: JSON.stringify(data)
    });
    const result = await res.json();
    if (!res.ok) throw new Error(result.error || '요청 실패 ' + res.status);
    return result;
  }
  const safe = fn => async () => {
    el('error').textContent = '';
    try { await fn(); } catch (error) { el('error').textContent = error.message; }
  };
  function busy(id) {
    jobId = id;
    el('sources').disabled = !!id;
    el('start').disabled = !!id || !selected().length;
    el('limit').disabled = !!id;
    el('auto').disabled = !!id;
    el('stop').hidden = !id;
    el('results').querySelectorAll('button').forEach(button => { button.disabled = !!id; });
  }
  function confirmRemoval(item, items) {
    pending = {id: item.id, confirm_path: item.path, source_ids: page.selection};
    el('victim').textContent = item.path;
    const keep = el('keep');
    keep.replaceChildren();
    for (const other of items.filter(o => !o.deleted && o.id !== item.id &&
      (page.selection.length === 1 || o.source !== item.source))) {
      const option = make('option', other.path);
      option.value = other.id;
      keep.append(option);
    }
    keep.onchange = () => { el('survivor').textContent = keep.selectedOptions[0].textContent; };
    keep.onchange();
    el('confirm').showModal();
  }
  function card(item, items) {
    const box = make('article');
    const link = make('a');
    link.href = 'api/similar/' + item.id + '/file';
    link.target = '_blank';
    link.rel = 'noopener';
    const img = make('img');
    img.loading = 'lazy';
    img.alt = item.path.split('/').pop();
    img.src = link.href + '?thumb=1';
    link.append(img);
    const details = make('details');
    if (item.copy) details.append(make('summary', '보관용 복사본 경로'), make('small', item.copy));
    else details.hidden = true;
    box.append(link, make('strong', item.source), make('p', item.path), details);
    if (item.deleted) {
      box.append(make('small', '원본 삭제 · ' + new Date(item.deleted).toLocaleString('ko-KR')));
    } else if (!el('history').checked) {
      const remove = make('button', '이 원본 삭제…');
      remove.disabled = !!jobId;
      remove.onclick = () => confirmRemoval(item, items);
      box.append(remove);
    }
    return box;
  }
  function render() {
    const {total, offset, groups, limit} = page;
    el('count').textContent = number(total) + '개 그룹' + (total ? ' · ' + number(offset + 1) + '–' + number(offset + groups.length) : '');
    el('prev').disabled = !offset;
    el('next').disabled = offset + limit >= total;
    const list = el('results');
    list.replaceChildren();
    if (!total) list.append(make('p', '선택한 소스 조합에 저장된 결과가 없습니다.'));
    groups.forEach(({items, size, exact}, index) => {
      const row = make('div');
      row.className = 'similar-grid';
      const title = (exact ? '내용 동일' : '화면 유사 후보') + ' · 원본 ' +
        number(items.filter(item => !item.deleted).length) + '장 · 각 ' + number(size) + ' 바이트';
      list.append(make('h4', '#' + (offset + index + 1) + '  ' + title), row);
      let shown = 0;
      const more = make('button');
      function appendItems() {
        for (const item of items.slice(shown, shown + 24)) {
          row.append(card(item, items));
          shown++;
        }
        more.textContent = '경로 더 보기 · 남은 ' + number(items.length - shown) + '장';
        more.hidden = shown === items.length;
      }
      more.onclick = appendItems;
      if (items.length > 24) list.append(more);
      appendItems();
    });
  }
  async function load(offset = 0, initial = false) {
    const token = ++generation;
    const query = new URLSearchParams({offset, history: el('history').checked ? '1' : '0'});
    if (!initial) {
      selected().forEach(id => query.append('source', id));
      if (!selected().length) {
        page = {total: 0, offset: 0, groups: [], limit: 10};
        render();
        return;
      }
    }
    const result = await api('similar?' + query);
    if (token !== generation) return;
    page = result;
    if (!jobId) showRemaining(page.remaining);
    el('baseline').textContent = page.managed_root;
    el('root').textContent = page.root;
    el('copies').textContent = page.copies;
    el('database').textContent = page.database;
    if (initial) {
      const choices = el('sources').querySelector('div');
      choices.replaceChildren();
      if (!page.sources.length) choices.textContent = '소스·스캔·병합 탭에서 로컬 소스를 먼저 등록하세요.';
      for (const source of page.sources) {
        const label = make('label');
        const input = make('input');
        input.type = 'checkbox';
        input.value = source.source_id;
        input.checked = page.selection.includes(input.value);
        label.append(input, make('strong', input.value), make('span', source.root));
        choices.append(label);
      }
      busy(jobId);
    }
    if (!page.groups.length && offset) return load(Math.max(0, Math.floor((page.total - 1) / page.limit) * page.limit));
    render();
  }
  function showRemaining(remaining) {
    const more = remaining > 0;
    el('remaining').hidden = !more;
    el('remaining').textContent = more
      ? '아직 검사할 사진이 ' + number(remaining) + '장 남았습니다. 마지막 저장 기준이며 다시 시작할 때 파일 목록을 확인합니다.'
      : '';
    el('start').textContent = more ? '이어서 검사 · ' + number(remaining) + '장 남음' : '검색 시작 · 이어서 검사';
  }
  function progressText(title, done, total) {
    const percent = done === total ? 100 : Math.floor(done * 1000 / total) / 10;
    return title + ' ' + number(done) + ' / ' + number(total) + '장 (' + percent + '%)';
  }
  function showProgress(p, active) {
    const comparing = p.phase === 'compare';
    const overall = comparing && p.found > 0;
    el('overall').hidden = !overall;
    if (overall) {
      const done = p.unchanged + p.processed;
      el('overall-label').textContent = progressText('전체 소스 처리 완료', done, p.found);
      el('overall-bar').max = p.found;
      el('overall-bar').value = done;
    }
    const batch = comparing && p.total > 0;
    el('batch-label').hidden = !batch;
    el('progress').hidden = !batch && !(active && !comparing);
    if (batch) {
      const limit = p.batch_limit || p.total;
      const index = Math.floor(Math.min(p.processed, p.total - 1) / limit);
      const done = p.processed - index * limit;
      const total = Math.min(limit, p.total - index * limit);
      const title = p.auto_continue ? '자동 검사 ' + (index + 1) + '/' + Math.ceil(p.total / limit) + '회차' : '이번 검사';
      el('batch-label').textContent = progressText(title, done, total);
      el('progress').max = total;
      el('progress').value = done;
    } else {
      el('progress').removeAttribute('value');
    }
    const prefix = comparing ? '비교 중 · 이번 검사 ' + number(p.processed + 1) + '번째 파일 · ' : '';
    el('current').textContent = active && p.current ? prefix + p.current : '';
  }
  function display(job) {
    const p = job.result || job.progress || {};
    const active = ['queued', 'running', 'stopping'].includes(job.status);
    busy(active ? job.job_id : null);
    const labels = {queued: '대기 중', running: '검사 중', stopping: '중지 요청 중', stopped: '중지됨',
      completed: '완료', failed: '실패', interrupted: '서버 재시작으로 중단됨'};
    if (job.status === 'completed' && p.phase === 'compare') {
      labels.completed = p.remaining > 0 ? '이번 회차 완료' : '전체 검사 완료';
    }
    showRemaining(active ? null : (job.result?.remaining ?? page?.remaining ?? p.remaining));
    const summary = [labels[job.status] || job.status];
    if (p.source_ids) summary.push(p.source_ids.join(', '));
    if (p.phase === 'inventory') summary.push('파일 목록 확인 중 ' + number(p.found) + '장');
    if (p.phase === 'compare') {
      summary.push('전체 ' + number(p.found) + '장', '기존 ' + number(p.unchanged) + '장',
        ...(p.total ? [] : ['이번 검사 대상 없음']),
        '일치 추가 ' + number(p.matched) + '장', '남은 사진 ' + number(p.remaining) + '장');
    }
    if (p.invalid) summary.push('이미지 읽기 실패 ' + number(p.invalid) + '장');
    el('state').textContent = summary.join(' · ');
    showProgress(p, active);
    if (job.error) el('error').textContent = job.error;
    clearTimeout(timer);
    if (active && !el('panel').hidden) timer = setTimeout(poll, 1500);
  }
  const poll = safe(async () => {
    const job = await api('jobs/' + jobId);
    if (job.job_id !== jobId) return;
    display(job);
    if (!jobId) await load();
  });
  const open = safe(async () => {
    clearTimeout(timer);
    await load(0, true);
    const job = (await api('jobs?limit=100')).items.find(item => item.kind === 'similar_scan' &&
      (['queued', 'running', 'stopping'].includes(item.status) ||
        (page.scope && (item.result || item.progress)?.scope === page.scope)));
    if (job) display(job);
    else {
      busy(null);
      el('state').textContent = '';
      showProgress({}, false);
    }
  });
  new MutationObserver(() => {
    if (el('panel').hidden) clearTimeout(timer);
    else open();
  }).observe(el('panel'), {attributes: true, attributeFilter: ['hidden']});
  el('sources').onchange = safe(async () => {
    busy(jobId);
    el('state').textContent = '';
    showRemaining(null);
    showProgress({}, false);
    el('results').replaceChildren();
    await load();
  });
  el('start').onclick = safe(async () => {
    if (!el('limit').reportValidity()) return;
    el('start').disabled = true;
    try {
      const source_ids = selected();
      const job = await api('similar/scan', {
        source_ids, limit: Number(el('limit').value), auto_continue: el('auto').checked
      });
      page.remaining = null;
      el('history').checked = false;
      display({...job, status: 'queued', progress: {source_ids}});
    } finally { busy(jobId); }
  });
  el('stop').onclick = safe(async () => display(await api('jobs/' + jobId + '/stop', {})));
  el('reload').onclick = open;
  el('history').onchange = safe(() => load());
  el('prev').onclick = safe(() => load(Math.max(0, page.offset - page.limit)));
  el('next').onclick = safe(() => load(page.offset + page.limit));
  el('cancel').onclick = () => el('confirm').close();
  el('delete').onclick = safe(async () => {
    el('confirm').close();
    const result = await api('similar/remove', {...pending, keep: el('keep').value});
    el('state').textContent = '원본 삭제 완료 · 보관용 복사본 ' + result.copy;
    await load(page.offset);
  });
})();
