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
  const viewButtons = el('views').querySelectorAll('button[data-kind]');
  const viewLabels = {exact:'내용 동일', near:'화면 유사 후보', history:'원본 삭제 이력'};
  let view = 'exact';
  let page, timer, jobId, pending, cleanupPlan, generation = 0;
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
    el('inspect').disabled = !!id;
    el('clean').disabled = !!id || !cleanupPlan;
    selectionTools();
    el('results').querySelectorAll('button').forEach(button => { button.disabled = !!id; });
  }
  const marked = new Map();
  let batch, exporting = false;
  function selectionTools() {
    const restore = view === 'history';
    el('selected').textContent = number(marked.size) + '장 선택 · 최대 3,000장';
    el('select-all').textContent = restore ? '삭제 원본 일괄 선택' : '동일 원본 일괄 선택';
    el('apply').textContent = restore ? '선택 복원…' : '선택 삭제…';
    el('bulk').hidden = view === 'near';
    el('export').hidden = view !== 'exact';
    el('rule').textContent = view === 'near' ?
      '사진을 눌러 원본을 비교하고, 남길 사진을 지정한 뒤 한 장씩 삭제할 수 있습니다. 삭제한 사진은 원본 삭제 이력에서 복원할 수 있습니다.' : restore ?
      '원래 경로로 복원합니다. 이미 파일이 있으면 건너뜁니다. 일괄 선택은 최근 삭제한 원본부터 적용합니다.' :
      '전체 결과에서 내용이 동일한 그룹만 일괄 선택합니다. 소스 ID와 경로 순으로 첫 원본을 남기고, 여러 소스에서는 그 소스 전체를 남깁니다. 삭제 후 원본 삭제 이력에서 복원할 수 있습니다.';
    el('apply').disabled = el('clear').disabled = !!jobId || !marked.size;
    el('select-all').disabled = !!jobId || !selected().length;
    el('export').disabled = !!jobId || restore || exporting || !selected().length;
    viewButtons.forEach(button => {
      button.disabled = !!jobId;
      button.setAttribute('aria-pressed', String(button.dataset.kind === view));
    });
    el('results').querySelectorAll('input[type=checkbox]').forEach(box => {
      box.checked = marked.has(box.value);
      box.disabled = !!jobId;
    });
  }
  function markControl(item, items) {
    const label = make('label'), input = make('input');
    input.type = 'checkbox';
    input.value = item.id;
    input.checked = marked.has(item.id);
    input.disabled = !!jobId;
    input.onchange = () => {
      el('error').textContent = '';
      if (!input.checked) marked.delete(item.id);
      else if (marked.size >= 3000) el('error').textContent = '한 번에 최대 3,000장을 선택하세요.';
      else {
        marked.set(item.id, {id:item.id, confirm_path:item.path, group:items, source:item.source});
        if (!item.deleted && !items.some(o => !marked.has(o.id))) {
          marked.delete(item.id);
          el('error').textContent = '그룹마다 원본 한 장 이상을 남겨야 합니다.';
        }
      }
      selectionTools();
    };
    label.append(input, item.deleted ? ' 복원 선택' : ' 삭제 선택');
    return label;
  }
  el('clear').onclick = () => { marked.clear(); selectionTools(); };
  el('export').onclick = safe(async () => {
    const query = new URLSearchParams();
    selected().forEach(id => query.append('source', id));
    exporting = true;
    selectionTools();
    try {
      const res = await fetch('api/similar/duplicate-paths.txt?' + query, {
        cache: 'no-store', headers: {'X-Photo-Browser': '1'}
      });
      if (!res.ok) {
        const result = await res.json().catch(() => ({}));
        throw new Error(result.error || '다운로드 실패 ' + res.status);
      }
      const url = URL.createObjectURL(await res.blob());
      const link = make('a');
      link.href = url;
      link.download = 'duplicate-paths.txt';
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } finally {
      exporting = false;
      selectionTools();
    }
  });
  el('select-all').onclick = safe(async () => {
    const token = generation, query = new URLSearchParams({history:(view === 'history') ? '1' : '0'});
    selected().forEach(id => query.append('source', id));
    const result = await api('similar/selection?' + query);
    if (token !== generation || jobId) return;
    marked.clear();
    result.items.forEach(item => marked.set(item.id, item));
    if (!marked.size) el('error').textContent = '일괄 선택할 원본이 없습니다.';
    selectionTools();
  });
  el('apply').onclick = safe(async () => {
    const restore = view === 'history';
    const review = el('review');
    review.replaceChildren();
    const items = [];
    for (const row of marked.values()) {
      const {id, confirm_path} = row;
      let {keep, keep_path} = row;
      if (!restore && row.group) {
        const survivor = row.group.find(o => !marked.has(o.id) &&
          (page.selection.length === 1 || o.source !== row.source));
        keep = survivor?.id; keep_path = survivor?.path;
      }
      if (!restore && (!keep || marked.has(keep))) {
        throw Error('보존할 원본을 선택에서 빼세요. 여러 소스를 비교하면 다른 소스의 원본이 필요합니다. ' + confirm_path);
      }
      items.push({id, confirm_path, keep});
      review.append(make('li', restore ? confirm_path : '삭제 · ' + confirm_path + '\n보존 · ' + keep_path));
    }
    batch = {action:restore ? 'restore' : 'remove', source_ids:selected(), items};
    el('question').textContent = '선택한 원본 ' + number(items.length) + '장을 ' + (restore ? '복원할까요?' : '삭제할까요?');
    el('warning').textContent = restore ? '기존 파일은 덮어쓰지 않습니다. 복원할 공간과 원본 폴더 연결을 확인하세요.' :
      '아래 소스 원본을 휴지통으로 옮깁니다. 관리 파일은 유지합니다.';
    el('proceed').textContent = number(items.length) + (restore ? '장 복원' : '장 삭제');
    el('batch').showModal();
  });
  el('back').onclick = () => el('batch').close();
  el('proceed').onclick = safe(async () => {
    el('batch').close();
    const job = await api('similar/batch', batch);
    marked.clear();
    display({...job, status:'queued', progress:{phase:batch.action, total:batch.items.length, processed:0}});
  });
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
  function card(item, items, exact) {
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
    if (item.copy) details.append(make('summary', '복원용 파일 경로'), make('small', item.copy));
    else details.hidden = true;
    box.append(link, make('strong', item.source), make('p', item.path), details);
    if ((item.deleted && item.copy) || (exact && view !== 'history')) box.append(markControl(item, items));
    if (item.deleted) {
      box.append(make('small', '원본 삭제 · ' + new Date(item.deleted).toLocaleString('ko-KR')));
    } else if (view !== 'history') {
      const remove = make('button', '이 원본 삭제…');
      remove.disabled = !!jobId;
      remove.onclick = () => confirmRemoval(item, items);
      box.append(remove);
    }
    return box;
  }
  function render() {
    const {total, offset, groups, limit} = page;
    el('count').textContent = viewLabels[view] + ' · ' + number(total) + '개 그룹' + (total ? ' · ' + number(offset + 1) + '–' + number(offset + groups.length) : '');
    el('prev').disabled = !offset;
    el('next').disabled = offset + limit >= total;
    const list = el('results');
    list.replaceChildren();
    if (!total) list.append(make('p', '선택한 소스 조합에 저장된 결과가 없습니다.'));
    groups.forEach(({items, size, exact}, index) => {
      const row = make('div');
      row.className = 'similar-grid';
      const title = viewLabels[view] + ' · 원본 ' +
        number(items.filter(item => !item.deleted).length) + '장 · 각 ' + number(size) + ' 바이트';
      list.append(make('h4', '#' + (offset + index + 1) + '  ' + title), row);
      let shown = 0;
      const more = make('button');
      function appendItems() {
        for (const item of items.slice(shown, shown + 24)) {
          row.append(card(item, items, exact));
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
    const query = new URLSearchParams({offset});
    if (view === 'history') query.set('history', '1');
    else query.set('kind', view);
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
    el('trash').textContent = page.trash;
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
  let runsRequest = 0, runsPage, runningScan;
  function runRow(run) {
    const {formatTime} = window.photoBrowserJobRecords;
    const box = make('details');
    const status = {running:'진행 중', stopped:'중지', failed:'실패', interrupted:'중단',
      completed:run.remaining ? '회차 완료' : '완료'}[run.status] || run.status;
    const names = run.sources.map(s => s.source_id).join(', ');
    const summary = ['#' + run.run_id, names + ' ' + number(run.scope_run) + '회차',
      run.result_version ? '결과 v' + run.result_version : '결과 미확정', status, formatTime(run.started_at)];
    if (run.clock_warning) summary.push('서버 시각 확인 필요');
    box.append(make('summary', summary.join(' · ')));
    const finished = run.finished_at ? '종료 ' + formatTime(run.finished_at) : '마지막 저장 ' + formatTime(run.updated_at);
    box.append(make('p', '시작 ' + formatTime(run.started_at) + ' · ' + finished +
      ' · ' + (run.finished_at ? '소요 ' : '저장 시점까지 ') + (run.elapsed_ms / 1000).toFixed(3) + '초'));
    const counters = {found:'발견', unchanged:'기존', processed:'이번 처리', matched:'일치 추가',
      remaining:'남은 사진', invalid:'읽기 실패', groups:'결과 그룹'};
    box.append(make('p', Object.entries(counters).filter(([key]) => run[key] != null)
      .map(([key, label]) => label + ' ' + number(run[key])).join(' · ')));
    for (const source of run.sources) box.append(make('p', source.source_id + ' · ' + source.root +
      (source.recursive ? ' · 하위 폴더 포함' : '')));
    if (run.managed_root) box.append(make('p', '관리 폴더 (비교 제외) · ' + run.managed_root));
    if (run.previous_run_id) box.append(make('p', '같은 조합의 직전 검색 #' + run.previous_run_id));
    const software = run.software;
    box.append(make('p', '검사 단위 ' + number(run.limit) + '장 · ' + (run.auto_continue ? '자동 이어서 검사' : '수동') +
      ' · Photo Browser ' + software.version + (software.revision ? ' · ' + software.revision : '') +
      (software.modified ? ' · 미커밋 변경 포함' : '')));
    if (run.content_version) box.append(make('p', '결과 식별값 ' + run.content_version));
    if (run.job_id) box.append(make('p', '작업 ID ' + run.job_id));
    for (const warning of [run.clock_warning, run.error].filter(Boolean)) {
      const node = make('p', warning);
      node.className = 'run-warning';
      box.append(node);
    }
    return box;
  }
  async function loadRuns(cursor = {}) {
    const token = ++runsRequest;
    const query = new URLSearchParams(cursor);
    const ids = selected();
    el('runs-all').disabled = !ids.length;
    const all = el('runs-all').checked || !ids.length;
    if (!all) ids.forEach(id => query.append('source', id));
    el('runs-error').textContent = '';
    el('runs-newer').disabled = el('runs-older').disabled = true;
    try {
      const data = await api('similar/runs?' + query);
      if (token !== runsRequest) return;
      runsPage = data;
      const latest = !data.newer && data.items[0];
      el('run-count').textContent = (all ? '전체 ' : '선택 조합 ') + number(data.total) + '회' +
        (latest ? ' · 최근 #' + latest.run_id + (latest.result_version ? ' · 결과 v' + latest.result_version : '') : '');
      el('run-list').replaceChildren(...data.items.map(runRow));
      if (!data.total) el('run-list').append(make('p', '아직 저장된 검색 기록이 없습니다.'));
      el('runs-newer').disabled = !data.newer;
      el('runs-older').disabled = !data.older;
    } catch (error) {
      if (token !== runsRequest) return;
      el('run-count').textContent = '조회 실패';
      el('run-list').replaceChildren();
      el('runs-error').textContent = error.message;
    }
  }
  el('runs-older').onclick = () => loadRuns({before:runsPage.older});
  el('runs-newer').onclick = () => loadRuns({after:runsPage.newer});
  el('runs-latest').onclick = el('runs-all').onchange = () => loadRuns();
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
    if (['remove', 'restore', 'cleanup'].includes(p.phase) && p.total) {
      el('overall').hidden = true;
      el('batch-label').hidden = el('progress').hidden = false;
      const title = {remove:'휴지통 이동', restore:'원본 복원', cleanup:p.preview ? '미리보기' : '복사본 정리'};
      el('batch-label').textContent = progressText(title[p.phase], p.processed, p.total);
      el('progress').max = p.total;
      el('progress').value = p.processed;
      el('current').textContent = active ? p.current || '' : '';
      return;
    }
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
  let tickTiming;
  function showTiming(job, active = false) {
    tickTiming = null;
    const node = el('timing');
    node.hidden = !job;
    if (!job) return;
    const {timingText, serverClock} = window.photoBrowserJobRecords;
    const clock = serverClock(job.server_time);
    const draw = () => { node.textContent = timingText(job, clock()); };
    draw();
    if (active) tickTiming = draw;
  }
  setInterval(() => {
    if (tickTiming && !document.hidden && !el('panel').hidden) tickTiming();
  }, 1000);
  function display(job) {
    const p = job.result || job.progress || {};
    const active = ['queued', 'running', 'stopping'].includes(job.status);
    busy(active ? job.job_id : null);
    if (active && job.kind === 'similar_scan' && p.run_id && runningScan !== p.run_id) {
      runningScan = p.run_id;
      loadRuns();
    }
    showTiming(job, active);
    const labels = {queued: '대기 중', running: '검사 중', stopping: '중지 요청 중', stopped: '중지됨',
      completed: '완료', failed: '실패', interrupted: '서버 재시작으로 중단됨'};
    if (job.status === 'completed' && p.phase === 'compare') {
      labels.completed = p.remaining > 0 ? '이번 회차 완료' : '전체 검사 완료';
    }
    showRemaining(active ? null : (job.result?.remaining ?? page?.remaining ?? p.remaining));
    const summary = [labels[job.status] || job.status];
    if (p.run_id && !job.run_id) summary.push('검색 #' + p.run_id);
    if (p.source_ids) summary.push(p.source_ids.join(', '));
    if (p.phase === 'inventory') summary.push('파일 목록 확인 중 ' + number(p.found) + '장');
    if (p.phase === 'compare') {
      summary.push('전체 ' + number(p.found) + '장', '기존 ' + number(p.unchanged) + '장',
        ...(p.total ? [] : ['이번 검사 대상 없음']),
        '일치 추가 ' + number(p.matched) + '장', '남은 사진 ' + number(p.remaining) + '장');
    }
    if (['remove','restore'].includes(p.phase)) {
      summary.push('성공 ' + number(p.succeeded || 0) + '장', '실패 ' + number(p.failed || 0) + '장');
      if (p.errors?.length) el('error').textContent = p.errors.join('\n');
    }
    if (p.phase === 'cleanup') {
      cleanupPlan = job.status === 'completed' && p.preview && p.plan_id ? p : null;
      el('clean').disabled = !cleanupPlan;
      const info = (p.preview ? '정리 가능 ' : '정리 완료 ') + number(p.verified || 0) + '장 · ' +
        number(p.bytes || 0) + ' 바이트 · 제외 ' + number(p.skipped || 0) + '개';
      summary.push(p.preview ? '기존 복사본 미리보기' : '기존 복사본 정리', info);
      el('clean-summary').textContent = info;
      el('skipped').replaceChildren(...(p.examples || []).map(text => make('li', text)));
    }
    if (p.invalid) summary.push('이미지 읽기 실패 ' + number(p.invalid) + '장');
    el('state').textContent = summary.join(' · ');
    showProgress(p, active);
    if (job.error) el('error').textContent = job.error;
    clearTimeout(timer);
    if (active && !el('panel').hidden) timer = setTimeout(poll, job.status === 'queued' ? 300 : 1500);
  }
  const poll = safe(async () => {
    const job = await api('jobs/' + jobId);
    if (job.job_id !== jobId) return;
    display(job);
    if (!jobId) {
      await load();
      if (job.kind === 'similar_scan') loadRuns();
      if (job.result?.errors?.length) el('error').textContent = job.result.errors.join('\n');
    }
  });
  const open = safe(async () => {
    clearTimeout(timer);
    marked.clear();
    await load(0, true);
    loadRuns();
    const job = (await api('jobs?limit=100')).items.find(item => ['similar_scan','similar_remove','similar_restore','similar_cleanup'].includes(item.kind) &&
      (['queued', 'running', 'stopping'].includes(item.status) ||
        item.kind === 'similar_cleanup' || (page.scope && (item.result || item.progress)?.scope === page.scope)));
    if (job) display(job);
    else {
      busy(null);
      el('state').textContent = '';
      showTiming(null);
      showProgress({}, false);
    }
  });
  new MutationObserver(() => {
    if (el('panel').hidden) clearTimeout(timer);
    else open();
  }).observe(el('panel'), {attributes: true, attributeFilter: ['hidden']});
  el('sources').onchange = safe(async () => {
    marked.clear();
    busy(jobId);
    el('state').textContent = '';
    showTiming(null);
    showRemaining(null);
    showProgress({}, false);
    el('results').replaceChildren();
    loadRuns();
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
      marked.clear();
      if (view === 'history') view = 'exact';
      display({...job, status: 'queued', progress: {source_ids}});
    } finally { busy(jobId); }
  });
  async function cleanup(data) {
    el('inspect').disabled = el('clean').disabled = true;
    try {
      const job = await api('similar/cleanup', data);
      display({...job, status:'queued', progress:{phase:'cleanup', preview:data.action === 'preview'}});
    } finally { busy(jobId); }
  }
  el('inspect').onclick = safe(() => cleanup({action:'preview'}));
  el('clean').onclick = safe(async () => {
    if (!cleanupPlan || !window.confirm(el('copies').textContent + '\n' +
      number(cleanupPlan.verified) + '장 (' + number(cleanupPlan.bytes) + ' 바이트)을 다시 검증한 뒤 ' +
      '기존 복사본만 영구 삭제할까요? 원본과 휴지통은 유지합니다.')) return;
    await cleanup({action:'apply', plan_id:cleanupPlan.plan_id});
  });
  el('stop').onclick = safe(async () => display(await api('jobs/' + jobId + '/stop', {})));
  el('reload').onclick = open;
  viewButtons.forEach(button => {
    button.onclick = safe(async () => {
      if (view === button.dataset.kind) return;
      view = button.dataset.kind;
      marked.clear();
      el('results').replaceChildren();
      el('count').textContent = viewLabels[view];
      el('prev').disabled = el('next').disabled = true;
      selectionTools();
      await load();
    });
  });
  el('prev').onclick = safe(() => load(Math.max(0, page.offset - page.limit)));
  el('next').onclick = safe(() => load(page.offset + page.limit));
  el('cancel').onclick = () => el('confirm').close();
  el('delete').onclick = safe(async () => {
    el('confirm').close();
    const result = await api('similar/remove', {...pending, keep: el('keep').value});
    marked.clear();
    selectionTools();
    showTiming(null);
    showProgress({}, false);
    el('state').textContent = '휴지통으로 이동 완료 · ' + result.copy;
    await load(page.offset);
  });
})();
