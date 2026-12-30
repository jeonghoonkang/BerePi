(() => {
  const missing = document.getElementById('managed-missing-search');
  const search = document.getElementById('managed-duplicates-search');
  const allPhotos = document.getElementById('managed-duplicates-all');
  const scopeLabel = scope => scope === 'managed' ? 'managed 전체' : '소스 간 동일 사진';
  let resultScope = 'sources';
  const panel = document.getElementById('duplicates-panel');
  const force = document.getElementById('managed-duplicates-force');
  const history = document.getElementById('managed-duplicates-history');
  const files = document.getElementById('managed-duplicates-files');
  const runChoice = document.getElementById('managed-files-run');
  const fileList = document.getElementById('managed-files-list');
  const fileStatus = document.getElementById('managed-files-status');
  const saveFiles = document.getElementById('managed-files-save');
  const saveStatus = document.getElementById('managed-files-save-status');
  const archives = document.getElementById('managed-archives');
  const archiveChoice = document.getElementById('managed-archive-choice');
  const archiveStatus = document.getElementById('managed-archive-status');
  const viewArchive = document.getElementById('managed-archive-view');
  const downloadArchive = document.getElementById('managed-archive-download');
  let archiveRequest = 0;
  let savedRuns = [];
  const prev = document.getElementById('managed-files-prev');
  const next = document.getElementById('managed-files-next');
  const scanStates = {completed: '완료 100%', failed: '실패', stopped: '중지됨', interrupted: '중단됨', running: '검사 중'};
  let currentPage = 1;
  let fileRequest = 0;
  const progressBar = document.getElementById('managed-duplicates-progress');
  const status = document.getElementById('managed-duplicates-status');
  const results = document.getElementById('managed-duplicates-results');
  const folders = document.getElementById('managed-duplicates-folders');
  const folderChoice = document.getElementById('managed-duplicates-folder-choice');
  const folderPreview = document.getElementById('managed-duplicates-folder-preview');
  const folderPlan = document.getElementById('managed-duplicates-folder-plan');
  let folderOptions = [];

  async function api(suffix = '', data) {
    const response = await fetch('api/managed-duplicates' + suffix, {
      method: data ? 'POST' : 'GET', cache: 'no-store',
      headers: {'Content-Type': 'application/json', 'X-Photo-Browser': '1'},
      body: data ? JSON.stringify(data) : undefined
    });
    const result = await response.json();
    if (!response.ok) throw Error(result.error || '요청을 처리할 수 없습니다.');
    return result;
  }

  function busy(value) {
    folders.inert = results.inert = missing.disabled = search.disabled = allPhotos.disabled = force.disabled = value;
  }

  function element(tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  }

  function renderFolders(options, root = '') {
    folderOptions = options;
    folders.hidden = !options.length;
    const placeholder = element('option', '경로 조합 선택');
    placeholder.value = '';
    folderChoice.replaceChildren(placeholder);
    options.forEach((group, index) => {
      const relative = path => path.slice(root.length).replace(/^[\\/]+/, '');
      const option = element('option', '이동 ' + relative(group.remove_folder) + ' / 보관 ' + relative(group.keep_folder) +
        ' · ' + group.files.toLocaleString() + '개');
      option.value = String(index);
      folderChoice.append(option);
    });
    folderPreview.disabled = true;
    folderPlan.replaceChildren();
  }

  async function waitForJob(jobId, update) {
    for (;;) {
      const response = await fetch('api/jobs/' + encodeURIComponent(jobId), {cache: 'no-store'});
      const job = await response.json();
      if (!response.ok) throw Error(job.error || '작업 상태를 읽을 수 없습니다.');
      if (job.status === 'completed') return job.result;
      if (!['queued', 'running', 'stopping'].includes(job.status)) {
        throw Error(job.error || job.result?.error || '작업이 중단되었습니다.');
      }
      update(job.progress);
      await new Promise(resolve => setTimeout(resolve, 800));
    }
  }

  function inspectLine(scan) {
    const total = scan.total;
    const percent = total ? Math.min(99, Math.floor(scan.processed * 100 / total)) : 0;
    const change = {first: '첫 검사', unchanged: '이전 완료 검사 대비 대상 변화 없음', changed: '이전 완료 검사 대비 대상 변경'};
    const count = total == null ? '검사 대상 집계 중' :
      `확인 ${scan.processed.toLocaleString()}/${total.toLocaleString()}개` +
      (scan.status === 'completed' ? '' : ` (${percent}%)`);
    return [scopeLabel(scan.scope), scanStates[scan.status], count,
      scan.unique_size ? `크기 고유 ${scan.unique_size.toLocaleString()}개` : '', `해시 계산 ${scan.hashed.toLocaleString()}개`,
      `재사용 ${scan.reused.toLocaleString()}개`, scan.excluded ? `제외 ${scan.excluded.toLocaleString()}개` : '',
      scan.failed ? `오류 ${scan.failed.toLocaleString()}개` : '',
      change[scan.change], `${(scan.elapsed_ms / 1000).toLocaleString(undefined, {maximumFractionDigits: 2})}초`,
      scan.previous_archive && (scan.archive_upgraded ? '구형 TXT 변환 · 기준 ' : '기준 TXT ') + scan.previous_archive,
      scan.archive_change && ('이전 TXT 목록 대비 ' + (scan.archive_change === 'unchanged' ? '동일' : '변경')),
      scan.archive_warning,
      scan.archive_error && '자동 TXT 저장 실패 · ' + scan.archive_error + ' · 선택 검사 TXT 저장으로 다시 시도하세요.']
      .filter(Boolean).join(' · ');
  }

  function fileRow(file) {
    const outcome = {matched: 'DB 일치', hash_mismatch: 'DB 해시 불일치', size_mismatch: 'DB 크기 불일치',
      unique_size: '동일 크기 없음', unverified: 'DB 연결 미확인',
      unavailable: '제외 · 파일 없음 또는 부적합한 경로', failed: '검사 오류'};
    const method = {hashed: '해시 계산', reused: '해시 재사용'};
    const row = document.createElement('li');
    const detail = document.createElement('details');
    const summary = document.createElement('summary');
    const line = document.createElement('span');
    line.className = 'managed-file-line';
    // Anchor each path at its last separator so shared trailing folders line up too.
    const separator = file.path.includes('/') ? '/' : '\\';
    const parts = file.path.split(separator);
    const name = parts.pop();
    const folder = document.createElement('span');
    for (const part of parts) folder.append(part + separator, document.createElement('wbr'));
    line.append(element('span', [outcome[file.outcome], method[file.method]].filter(Boolean).join(' · ')),
      folder, element('span', name));
    summary.append(line);
    detail.append(summary,
      element('div', '검사 시각 ' + new Date(file.checked_at).toLocaleString() +
        (file.size == null ? '' : ' · 검사 크기 ' + file.size.toLocaleString() + '바이트') +
        (file.expected_size == null ? '' : ' · DB 크기 ' + file.expected_size.toLocaleString() + '바이트')),
      element('div', 'DB 항목 ID ' + (file.ids.join(', ') || '미확인')),
      element('div', 'DB SHA-256 ' + (file.expected_sha || '미확인')),
      element('div', '확인 SHA-256 ' + (file.sha || (file.outcome === 'unique_size' ? '계산 생략' : '확인 불가'))));
    if (file.error) detail.append(element('div', file.error));
    row.append(detail);
    return row;
  }

  function updateArchiveLinks() {
    viewArchive.hidden = downloadArchive.hidden = !archiveChoice.value;
    if (!archiveChoice.value) return;
    const url = 'api/managed-duplicates/scan-archives/' + encodeURIComponent(archiveChoice.value);
    viewArchive.href = url;
    downloadArchive.href = url + '?download=1';
  }

  async function loadArchives(selected = archiveChoice.value) {
    const token = ++archiveRequest;
    try {
      const {directory, names} = await api('/scan-archives');
      if (token !== archiveRequest) return;
      archiveChoice.replaceChildren();
      for (const name of names) {
        const option = element('option', name);
        option.value = name;
        archiveChoice.append(option);
      }
      if (names.includes(selected)) archiveChoice.value = selected;
      updateArchiveLinks();
      archiveStatus.textContent = `보관 파일 ${names.length.toLocaleString()}개 · 서버 경로 ${directory}`;
    } catch (err) {
      if (token === archiveRequest) archiveStatus.textContent = err.message;
    }
  }

  archives.ontoggle = () => { if (archives.open) loadArchives(); };
  archiveChoice.onchange = updateArchiveLinks;
  document.getElementById('managed-archive-refresh').onclick = () => loadArchives();
  saveFiles.onclick = async () => {
    const job_id = runChoice.value;
    saveFiles.disabled = true;
    saveStatus.textContent = '선택한 검사의 전체 파일 목록을 저장하고 있습니다…';
    try {
      const {name} = await api('/scan-archives', {job_id});
      saveStatus.textContent = 'TXT 보관 완료 · ' + name;
      await loadArchives(name);
      archives.open = true;
    } catch (err) {
      saveStatus.textContent = err.message;
    } finally {
      if (runChoice.value === job_id) saveFiles.disabled = false;
    }
  };

  async function loadFiles(page = 1, refresh = false) {
    const token = ++fileRequest;
    prev.disabled = next.disabled = saveFiles.disabled = true;
    saveStatus.textContent = '';
    fileList.replaceChildren();
    fileStatus.textContent = '처리 파일 목록을 불러오고 있습니다…';
    try {
      if (refresh) {
        const {runs} = await api('/scan-files');
        if (token !== fileRequest) return;
        savedRuns = runs;
        const previous = runs.find(run => run.job_id === runChoice.value);
        const selected = previous || runs.find(run => run.status === 'completed' && run.count) ||
          runs.find(run => run.count) || runs[0];
        if (previous) page = currentPage;
        runChoice.replaceChildren();
        for (const run of runs) {
          const option = element('option', new Date(run.started_at).toLocaleString() + ' · ' +
            scopeLabel(run.scope) + ' · ' + scanStates[run.status] + ' · ' + run.count.toLocaleString() + '개');
          option.value = run.job_id;
          runChoice.append(option);
        }
        if (selected) runChoice.value = selected.job_id;
      }
      if (!runChoice.value) {
        fileStatus.textContent = '저장된 파일 목록이 없습니다. 중복 사본 검색을 실행하면 기록됩니다.';
        return;
      }
      const query = new URLSearchParams({job_id: runChoice.value, page});
      const data = await api('/scan-files?' + query);
      if (token !== fileRequest) return;
      currentPage = data.page;
      const selected = savedRuns.find(run => run.job_id === data.job_id);
      const running = selected?.status === 'running';
      saveFiles.disabled = !selected || running;
      const start = (currentPage - 1) * data.page_size;
      const end = start + data.files.length;
      fileList.start = start + 1;
      fileList.replaceChildren(...data.files.map(fileRow));
      fileList.scrollTop = 0;
      fileStatus.textContent = data.count ?
        `전체 ${data.count.toLocaleString()}개 중 ${(start + 1).toLocaleString()}–${end.toLocaleString()}개 · 경로를 눌러 상세 확인` :
        running ? '검사 중입니다. 첫 처리 목록이 저장되면 목록 새로고침을 누르세요.' : '이 검사에 저장된 처리 파일이 없습니다.';
      if (savedRuns[0]?.job_id !== data.job_id) {
        fileStatus.textContent += ' · 이전 검사 표시 중입니다. 최신 검사는 검사 일시에서 선택하세요.';
      }
      prev.disabled = currentPage === 1;
      next.disabled = end >= data.count;
    } catch (err) {
      if (token === fileRequest) fileStatus.textContent = err.message;
    }
  }

  files.ontoggle = () => { if (files.open) loadFiles(1, true); };
  document.getElementById('managed-files-refresh').onclick = () => loadFiles(1, true);
  runChoice.onchange = () => loadFiles();
  prev.onclick = () => loadFiles(currentPage - 1);
  next.onclick = () => loadFiles(currentPage + 1);

  function showHistory({latest, last_complete}) {
    if (files.open) loadFiles(1, true);
    const record = latest || last_complete;
    if (archives.open) loadArchives(record?.archive_name || archiveChoice.value);
    history.textContent = record ? '지난 검사 ' + new Date(record.started_at).toLocaleString() + ' · ' + inspectLine(record) :
      '저장된 검사 기록이 없습니다.';
    if (last_complete && last_complete.job_id !== record?.job_id) {
      history.append(document.createElement('br'), '마지막 완료 ' +
        new Date(last_complete.started_at).toLocaleString() + ' · ' + inspectLine(last_complete));
    }
  }

  async function showScan(jobId, prefix = '') {
    progressBar.hidden = false;
    progressBar.removeAttribute('value');
    try {
      await waitForJob(jobId, scan => {
        status.textContent = prefix + (scan ? inspectLine(scan) : '검사 준비 중…');
        if (scan?.total) progressBar.value = Math.min(99, scan.processed * 100 / scan.total);
      });
      const record = await api('/scan-status?result=' + encodeURIComponent(jobId));
      const {groups, folders, managed_root} = record.result;
      resultScope = record.result.scope || 'sources';
      showHistory(record);
      renderFolders(folders, managed_root);
      results.replaceChildren();
      let offset = 0;
      const more = element('button', '다음 중복 그룹 보기');
      function nextGroups() {
        const batch = groups.slice(offset, offset + 100);
        offset += batch.length;
        for (const group of batch) results.append(render(group));
        if (offset < groups.length) results.append(more);
      }
      more.onclick = () => { more.remove(); nextGroups(); };
      nextGroups();
      status.textContent = prefix + scopeLabel(resultScope) + ' · ' + managed_root + ' · ' + (groups.length ? '동일 사진 ' + groups.length.toLocaleString() + '개 그룹' :
        '현재 검사 대상에서 관리 사본이 여러 경로에 있는 동일 사진을 찾지 못했습니다.');
    } finally {
      progressBar.hidden = true;
    }
  }

  function renderPlan(plan) {
    const paths = element('p', '휴지통으로 보낼 경로 ' + plan.remove_folder);
    const keep = element('p', '보관 경로 ' + plan.keep_folder);
    const summary = element('p', '이동 대상 ' + plan.files.toLocaleString() + '개 · 동일 사진 ' +
      plan.groups.toLocaleString() + '개 그룹 · DB 항목 ' + plan.db_items.toLocaleString() + '개 · ' +
      plan.bytes.toLocaleString() + ' 바이트');
    const details = document.createElement('details');
    details.append(element('summary', '이동·보관 파일 목록'));
    const list = document.createElement('ol');
    for (const {remove, keep} of plan.matches) {
      const row = document.createElement('li');
      row.append(element('div', '이동 ' + remove.path), element('div', '보관 ' + keep.path));
      list.append(row);
    }
    details.append(list);
    const apply = element('button', '미리보기의 사본을 일괄 휴지통으로 이동');
    apply.type = 'button';
    apply.onclick = async () => {
      if (!window.confirm(plan.remove_folder + '의 중복 사본 ' + plan.files.toLocaleString() +
          '개를 휴지통으로 이동할까요?\n보관 경로: ' + plan.keep_folder)) return;
      busy(true);
      try {
        const job = await api('/folder-trash', {
          scope: plan.scope, remove_folder: plan.remove_folder, keep_folder: plan.keep_folder, plan_id: plan.plan_id
        });
        const entry = await waitForJob(job.job_id, progress => {
          status.textContent = progress?.total ? `휴지통으로 이동 중 ${progress.processed}/${progress.total}` :
            '일괄 이동을 위해 파일과 보관 사본을 다시 확인하고 있습니다…';
        });
        await load(entry.moved.toLocaleString() + '개 사본을 휴지통으로 이동했습니다. ');
      } catch (err) {
        folderPlan.replaceChildren();
        status.textContent = err.message;
      } finally {
        busy(false);
      }
    };
    folderPlan.replaceChildren(paths, keep, summary, details, apply);
  }

  folderChoice.onchange = () => {
    folderPreview.disabled = folderChoice.value === '';
    folderPlan.replaceChildren();
  };
  folderPreview.onclick = async () => {
    if (folderChoice.value === '') return;
    const option = folderOptions[Number(folderChoice.value)];
    folderPlan.replaceChildren();
    busy(true);
    try {
      status.textContent = '선택한 경로의 중복 사본을 확인하고 있습니다…';
      renderPlan(await api('/folder-preview', {scope: resultScope, remove_folder: option.remove_folder, keep_folder: option.keep_folder}));
      status.textContent = '일괄 이동 미리보기를 확인하세요.';
    } catch (err) {
      status.textContent = err.message;
    } finally {
      busy(false);
    }
  };

  function render(group) {
    const box = document.createElement('fieldset');
    const legend = document.createElement('legend');
    legend.textContent = group.copies.length + '개 사본 · 각 ' + group.size.toLocaleString() + ' 바이트';
    box.append(legend);
    const remove = document.createElement('button');
    remove.textContent = '선택한 사본 휴지통으로 이동';
    remove.disabled = true;
    const chosen = new Set();
    const eligible = group.copies.filter(copy => copy.ids.length).length;
    for (const copy of group.copies) {
      if (!copy.ids.length) {
        box.append(element('p', copy.path + ' · DB 미등록 또는 일치 확인 불가 · 조회 전용'));
        continue;
      }
      const label = document.createElement('label');
      const check = document.createElement('input');
      check.type = 'checkbox';
      check.disabled = eligible < 2;
      check.onchange = () => {
        if (check.checked) chosen.add(copy);
        else chosen.delete(copy);
        remove.disabled = !chosen.size || chosen.size === eligible;
      };
      label.append(check, ' ' + copy.path + ' · DB 항목 ' + copy.ids.length + '개 ');
      const link = document.createElement('a');
      link.href = 'api/library/' + encodeURIComponent(copy.ids[0]) + '/file?managed_only=1';
      link.target = '_blank';
      link.rel = 'noopener';
      link.textContent = '사진 열기';
      label.append(link);
      box.append(label);
    }
    remove.onclick = async () => {
      const copies = [...chosen];
      if (!window.confirm(copies.map(copy => copy.path).join('\n') +
          '\n선택한 관리 사본과 연결된 DB 항목을 휴지통으로 이동할까요? 소스 원본은 유지됩니다.')) return;
      busy(true);
      try {
        const entry = await api('/trash', {scope: resultScope, sha: group.sha, copies});
        await load(entry.moved + '개 사본을 휴지통으로 이동했습니다. ');
      } catch (err) {
        status.textContent = err.message;
      } finally {
        busy(false);
      }
    };
    if (eligible > 1) box.append(remove);
    else box.append(element('p', '휴지통 이동에는 DB와 일치하는 사본이 두 장 이상 필요합니다.'));
    return box;
  }

  async function load(prefix = '', full = false, scope = resultScope) {
    busy(true);
    renderFolders([]);
    results.replaceChildren();
    status.textContent = prefix + scopeLabel(scope) + ' · 관리 사본의 내용을 확인하고 있습니다…';
    try {
      const job = await api('/scan', {force: full, scope});
      await showScan(job.job_id, prefix);
    } catch (err) {
      status.textContent = prefix + err.message;
      try { showHistory(await api('/scan-status')); } catch (_) { /* Keep the scan error visible. */ }
    } finally {
      busy(false);
    }
  }

  async function restoreHistory() {
    if (panel.hidden || search.disabled) return;
    try {
      const record = await api('/scan-status');
      if (search.disabled) return;
      showHistory(record);
      if (record.latest?.status !== 'running') return;
      busy(true);
      try {
        await showScan(record.latest.job_id);
      } catch (err) {
        status.textContent = err.message;
        showHistory(await api('/scan-status'));
      } finally {
        busy(false);
      }
    } catch (err) {
      status.textContent = err.message;
    }
  }
  missing.onclick = async () => {
    busy(true);
    renderFolders([]);
    results.replaceChildren();
    status.textContent = '소스 간 동일 사진과 등록된 관리 사본의 내용을 대조하고 있습니다…';
    try {
      const {compared, groups} = await api('/missing');
      const unchecked = groups.filter(group => group.unchecked.length).length;
      status.textContent = compared
        ? `소스 간 동일 사진 ${compared}개 그룹 대조 · managed 누락 ${groups.length - unchecked}개 · 확인 불가 ${unchecked}개`
        : '대조할 동일 사진이 없습니다. 먼저 유사 사진 찾기에서 두 개 이상의 소스를 선택해 검색하세요.';
      for (const group of groups) {
        const box = document.createElement('fieldset');
        const legend = document.createElement('legend');
        legend.textContent = group.reason + ' · ' + group.size.toLocaleString() + ' 바이트';
        box.append(legend);
        for (const source of group.sources) {
          const row = document.createElement('p');
          const link = document.createElement('a');
          link.href = 'api/similar/' + encodeURIComponent(source.id) + '/file';
          link.textContent = source.path;
          link.target = '_blank';
          link.rel = 'noopener';
          row.append(source.source + ' · ', link);
          box.append(row);
        }
        for (const path of group.unchecked) {
          const row = document.createElement('p');
          row.textContent = '확인 불가 · ' + path;
          box.append(row);
        }
        results.append(box);
      }
    } catch (err) {
      status.textContent = err.message;
    } finally {
      busy(false);
    }
  };
  search.onclick = () => load('', force.checked, 'sources');
  allPhotos.onclick = () => load('', force.checked, 'managed');
  new MutationObserver(restoreHistory).observe(panel, {attributes: true, attributeFilter: ['hidden']});
  restoreHistory();
})();
