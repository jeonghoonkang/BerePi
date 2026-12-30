/* Library UI. All untrusted names and metadata are rendered as text. */
(() => {
  const el = id => document.getElementById(id);
  let config, page = [], offset = 0, total = 0, chosen = new Set(), undoId;
  const watchers = new Map(), jobCards = new Map();
  const jobsPage = document.body.classList.contains('jobs-page');
  const sourcesOnly = new URLSearchParams(window.location.search).get('panel') === 'sources';
  const managedPage = new URLSearchParams(window.location.search).get('panel') === 'managed';
  let managedOnly = false, loadVersion = 0;
  let detailState = null, detailVersion = 0, pageOffset = 0;
  let jobsOffset = 0, visibleJobs = new Set();
  const activeStates = ['queued', 'running', 'stopping'];
  let mergeScopeInitialized = false;
  function mergeScopeData() {
    const sourceId = el('merge-source').value;
    return sourceId ? {source_id: sourceId} : {};
  }
  function selectMergeSource(sourceId) {
    el('merge-source').value = sourceId;
    el('merge-scope-info').textContent = sourceId
      ? `병합 대상: ${sourceId} 소스의 스캔된 활성 미디어만 · 스캔 / JSON 생성을 먼저 완료하세요.`
      : '병합 대상: 전체 소스의 활성 미디어 · 기존 소스도 확인 대상에 포함됩니다.';
    el('merge-settings').textContent = '';
    el('job-result').textContent = '';
  }
  el('merge-source').onchange = () => selectMergeSource(el('merge-source').value);
  function jobLabel(status) {
    if (status.kind === 'merge_review') return '병합 후 중복 처리·원본 대조';
    if (status.kind === 'source_folder_sync') return '하위 폴더 새 파일 스캔·병합';
    if (status.kind?.startsWith('duplicate_db_')) return '중복 DB 항목 정리';
    if (status.kind === 'similar_remove') return '유사 사진 원본 삭제';
    if (status.kind === 'similar_cleanup') return '기존 복사본 정리';
    if (status.kind === 'similar_restore') return '유사 사진 원본 복원';
    if (status.kind === 'duplicate_trash') return '중복 파일 삭제';
    if (status.kind === 'duplicate_restore') return '중복 파일 복원';
    if (status.kind === 'similar_scan') return '유사 사진 찾기';
    if (status.kind === 'source_compare') return '소스 사진 비교';
    if (['merge', 'merge_preview'].includes(status.kind)) {
      const source = status.source_id || status.result?.scope_source_id || status.progress?.scope_source_id;
      return `${source ? '소스 병합 · ' + source : '전체 소스 병합'}${status.kind === 'merge_preview' ? ' 미리보기' : ''}`;
    }
    return status.source_id || (status.kind === 'download' ? '선택 파일 ZIP 다운로드' : '파일 작업');
  }
  const stateNames = {queued:'대기', running:'실행 중', stopping:'중지 요청 · 저장 대기', stopped:'중지됨', blocked_low_space:'공간 부족 · 실행 안 함', paused_low_space:'공간 부족 · 일시 정지', completed:'완료', failed:'오류 · 중단', interrupted:'서버 재시작 · 중단'};
  const notify = message => { el('notice').textContent = message; };
  async function api(path, method = 'GET', data, background = false) {
    const response = await fetch(path, {method, cache: 'no-store', headers: {'Content-Type': 'application/json', 'X-Photo-Browser': '1', 'X-Photo-Tab': background ? 'background' : managedOnly ? 'managed' : 'library'}, body: data === undefined ? undefined : JSON.stringify(data)});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `HTTP ${response.status}`);
    return result;
  }
  const safe = fn => async (...args) => { try { await fn(...args); } catch (error) { notify(error.message); } };
  function make(tag, text, className) { const node = document.createElement(tag); if (text) node.textContent = text; if (className) node.className = className; return node; }
  function action(text, fn) { const node = make('button', text); node.type = 'button'; node.onclick = safe(fn); return node; }
  const review = window.createMergeReview({api, job, el, make, action, safe});
  window.photoBrowserMergeReview = review;
  function fileURL(mediaId, download = false, managed = managedOnly) {
    const params = new URLSearchParams();
    if (download) params.set('download', '1');
    if (managed) params.set('managed_only', '1');
    return `api/library/${encodeURIComponent(mediaId)}/file${params.size ? '?' + params : ''}`;
  }
  function tab(id) {
    if (id === 'readme-panel') {
      const frame = el('readme-document');
      frame.src = frame.dataset.url;
    }
    const previousMode = managedOnly;
    managedOnly = id === 'managed-panel';
    if (['library-panel', 'managed-panel'].includes(id)) el(id).append(el('library-content'));
    if (previousMode !== managedOnly) {
      loadVersion++; chosen.clear(); selection(); page = []; offset = null;
      el('library-gallery').replaceChildren(); el('select-page').checked = false;
      el('library-count').textContent = '목록 불러오는 중…';
    }
    document.querySelectorAll('.panel').forEach(panel => { panel.hidden = panel.id !== id; });
    document.querySelectorAll('[data-tab]').forEach(button => { button.setAttribute('aria-pressed', button.dataset.tab === id); });
  }
  document.querySelectorAll('[data-tab]').forEach(button => { button.onclick = safe(async () => { tab(button.dataset.tab); if (['library-panel', 'managed-panel'].includes(button.dataset.tab)) { await facets(); offset = null; await load(); } if (button.dataset.tab === 'sources-panel') { await loadMergeReports(); await review.load(); } if (button.dataset.tab === 'trash-panel') await loadTrash(); if (button.dataset.tab === 'duplicates-panel') await loadDuplicates(); }); });
  function selection() { el('selection-count').textContent = `${chosen.size}개 선택`; }
  async function facets() {
    const values = await api('api/facets');
    for (const [id, key] of Object.entries({'filter-event':'events', 'filter-tag':'tags', 'filter-location':'location_tags', 'filter-person':'person_ids', 'filter-category':'category_id', 'filter-owner':'owner_id'})) {
      const select = el(id), current = select.value;
      select.replaceChildren(new Option('전체', ''));
      // Keep GPS in the DB/details, but offer place names in the location menu.
      const options = (values[key] || []).filter(value => key !== 'location_tags' || !/^[+-]?\d+(?:\.\d+)?\s*,\s*[+-]?\d+(?:\.\d+)?$/.test(value.trim()));
      options.forEach(value => select.add(new Option(value, value)));
      select.value = options.includes(current) ? current : '';
    }
  }
  function showDetailInfo(visible) {
    el('detail-metadata').hidden = !visible;
    el('detail-metadata-toggle').setAttribute('aria-expanded', String(visible));
  }
  function detail(item, showInfo = false) {
    detailVersion++;
    const index = page.findIndex(value => value.media_id === item.media_id);
    const inLibrary = !el('library-panel').hidden || !el('managed-panel').hidden;
    detailState = {items: index >= 0 && inLibrary ? page.slice() : [item], index: index >= 0 && inLibrary ? index : 0,
      base: index >= 0 && inLibrary ? pageOffset : 0, total: index >= 0 && inLibrary ? total : 1,
      params: new URLSearchParams(new FormData(el('library-filters'))), managed: managedOnly, busy: false};
    if (managedOnly) detailState.params.set('managed_only', '1');
    renderDetail(item, showInfo);
    if (showInfo) el('detail-metadata-toggle').focus();
  }
  function detailButtons() {
    const state = detailState;
    el('detail-previous').disabled = !state || state.busy || state.base + state.index <= 0;
    el('detail-next').disabled = !state || state.busy || state.base + state.index >= state.total - 1;
    const focused = document.activeElement;
    if (el('library-detail').open && [el('detail-previous'), el('detail-next')].includes(focused) && focused.disabled) el('library-detail').focus();
  }
  function renderDetail(item, showInfo = false) {
    el('library-detail').dataset.mediaId = item.media_id;
    el('detail-original-locations').replaceChildren();
    const state = detailState;
    el('detail-download').href = fileURL(item.media_id, true, state.managed);
    el('detail-title').textContent = `${item.name} · ${state.base + state.index + 1} / ${state.total.toLocaleString()}개`;
    el('detail-navigation-status').textContent = '';
    detailButtons();
    const container = el('detail-preview'); container.replaceChildren();
    const media = make(item.media_type === 'video' ? 'video' : 'img');
    media.src = fileURL(item.media_id, false, state.managed);
    if (item.media_type === 'video') media.controls = true; else media.alt = item.name;
    container.append(media);
    const classification = item.classification;
    const gps = item.capture.location;
    const fields = [
      ['파일명', item.name], ['미디어 ID', item.media_id], ['촬영일', item.capture.date_key],
      ['태그', classification.tags.join(', ')], ['위치 태그', (classification.location_tags || []).join(' / ')],
      ['원본 GPS', gps ? `${gps.latitude}, ${gps.longitude}` : ''],
      ['국가 코드', item.capture.place?.country_code], ['조회 언어', item.capture.place?.language],
      ['이벤트', classification.events.join(', ')], ['사람', classification.person_ids.join(', ')],
      ['카테고리', classification.category_id], ['소유자', classification.owner_id],
    ];
    el('detail-tag-summary').replaceChildren(...fields.flatMap(([label, value]) => [make('dt', label), make('dd', value || '없음')]));
    el('detail-info').textContent = JSON.stringify(item, null, 2);
    el('detail-raw-record').open = false;
    showDetailInfo(showInfo);
    if (!el('library-detail').open) el('library-detail').showModal();
  }
  async function moveDetail(direction) {
    const state = detailState;
    if (!state || state.busy) return;
    const position = state.base + state.index + direction;
    if (position < 0 || position >= state.total) return;
    const showInfo = !el('detail-metadata').hidden;
    const next = state.index + direction;
    if (next >= 0 && next < state.items.length) {
      state.index = next; renderDetail(state.items[next], showInfo); return;
    }
    const version = detailVersion;
    state.busy = true; detailButtons();
    el('detail-navigation-status').textContent = '사진 목록을 불러오는 중…';
    try {
      const params = new URLSearchParams(state.params);
      params.set('offset', Math.max(0, direction > 0 ? state.base + state.items.length : state.base - 100));
      params.set('limit', '100');
      const result = await api('api/library?' + params);
      if (version !== detailVersion || state !== detailState || !el('library-detail').open) return;
      if (!result.items.length) throw new Error('목록이 변경되었습니다. 팝업을 닫고 목록을 새로고침해 주세요.');
      state.items = result.items; state.base = result.offset; state.total = result.total;
      state.index = direction > 0 ? 0 : result.items.length - 1;
      renderDetail(state.items[state.index], showInfo);
    } catch (error) {
      if (version === detailVersion && state === detailState) el('detail-navigation-status').textContent = error.message;
    } finally { if (state === detailState) { state.busy = false; detailButtons(); } }
  }
  el('detail-metadata-toggle').onclick = () => showDetailInfo(el('detail-metadata').hidden);
  el('detail-close').onclick = () => el('library-detail').close();
  el('library-detail').onclose = () => { detailVersion++; detailState = null; el('detail-preview').replaceChildren(); };
  el('detail-previous').onclick = () => moveDetail(-1);
  el('detail-next').onclick = () => moveDetail(1);
  el('library-detail').addEventListener('cancel', event => { event.preventDefault(); el('library-detail').close(); });
  el('library-detail').addEventListener('keydown', event => {
    if (event.key === 'Escape') { event.preventDefault(); el('library-detail').close(); return; }
    if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey
        || event.target.closest('input, textarea, select, [contenteditable="true"], video, audio')) return;
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      event.preventDefault(); moveDetail(event.key === 'ArrowLeft' ? -1 : 1);
    }
  });
  async function load() {
    const version = ++loadVersion, mode = managedOnly;
    const params = new URLSearchParams(new FormData(el('library-filters')));
    if (mode) params.set('managed_only', '1');
    if (offset !== null) params.set('offset', offset);
    const result = await api('api/library?' + params);
    if (version !== loadVersion || mode !== managedOnly) return;
    page = result.items; total = result.total; offset = result.offset; pageOffset = result.offset; chosen.clear(); selection(); el('select-page').checked = false;
    el('library-count').textContent = `${total.toLocaleString()}개 · ${offset + (page.length ? 1 : 0)}–${offset + page.length}` + (result.window ? ` · 기준 ${result.window.date}: 당일 ${result.window.on_date.toLocaleString()}개 · 이전 ${result.window.before.toLocaleString()}/${result.window.before_total.toLocaleString()}개 · 이후 ${result.window.after.toLocaleString()}/${result.window.after_total.toLocaleString()}개 · 전후 각각 최대 ${result.window.per_side.toLocaleString()}개 (다른 검색 조건 적용)` : '');
    el('library-prev').disabled = offset === 0; el('library-next').disabled = offset + page.length >= total;
    el('library-gallery').replaceChildren();
    for (const item of page) {
      const card = make('article', '', 'library-card'), check = make('input'); check.type = 'checkbox'; check.dataset.id = item.media_id; check.setAttribute('aria-label', item.name + ' 선택');
      check.onchange = () => { if (check.checked) chosen.add(item.media_id); else chosen.delete(item.media_id); selection(); };
      const button = action('', () => detail(item)); button.className = 'card';
      if (item.media_type === 'video') button.append(make('div', '▶ 동영상', 'video-placeholder'));
      else { const image = make('img'); image.src = fileURL(item.media_id); image.loading = 'lazy'; image.alt = item.name; button.append(image); }
      button.append(make('span', item.name), make('span', item.capture.date_key + ' · ' + item.classification.events.join(', ')));
      const info = action('태그·DB 정보', () => detail(item, true));
      info.className = 'library-info-button';
      info.setAttribute('aria-label', item.name + ' 태그·DB 정보');
      card.append(check, button, info); el('library-gallery').append(card);
    }
  }
  el('library-filters').onsubmit = safe(async event => { event.preventDefault(); offset = null; await load(); });
  el('library-date').onchange = safe(async () => { offset = null; await load(); });
  el('filter-location').onchange = safe(async () => { offset = null; await load(); });
  el('library-filters').onreset = () => setTimeout(safe(async () => { offset = 0; await load(); }), 0);
  el('library-prev').onclick = safe(async () => { offset = Math.max(0, offset - 100); await load(); });
  el('library-next').onclick = safe(async () => { offset += 100; await load(); });
  el('select-page').onchange = event => { el('library-gallery').querySelectorAll('input[type=checkbox]').forEach(check => { check.checked = event.target.checked; if (check.checked) chosen.add(check.dataset.id); else chosen.delete(check.dataset.id); }); selection(); };
  function selected() { if (!chosen.size) throw new Error('파일을 선택하세요.'); return [...chosen]; }
  function saveDownload(url) {
    const link = make('a'); link.href = url; link.download = ''; link.target = '_blank'; link.rel = 'noopener';
    document.body.append(link); link.click(); link.remove();
  }
  el('download-selected').onclick = safe(async () => {
    const values = selected();
    if (values.length === 1) {
      saveDownload(fileURL(values[0], true));
      notify('선택한 파일의 다운로드를 요청했습니다. 브라우저 다운로드 목록을 확인하세요.');
      return;
    }
    const button = el('download-selected'); button.disabled = true;
    try {
      notify(`${values.length}개 파일을 ZIP으로 준비합니다…`);
      const started = await api('api/downloads', 'POST', {ids: values, managed_only: managedOnly});
      let status;
      do {
        status = await api('api/jobs/' + started.job_id);
        if (status.status === 'failed') throw new Error(status.error || 'ZIP 준비에 실패했습니다.');
        if (activeStates.includes(status.status)) {
          notify(status.status === 'queued' ? 'ZIP 준비 대기 중입니다. 실행 중인 작업이 끝나면 시작합니다.' : `ZIP 준비 중 · ${status.progress?.processed ?? 0}/${values.length}개`);
          await new Promise(resolve => setTimeout(resolve, 1000));
        }
      } while (activeStates.includes(status.status));
      if (!status.result?.download_id) throw new Error('다운로드 결과가 없습니다. 작업 내역을 확인하세요.');
      saveDownload(`api/downloads/${encodeURIComponent(status.result.download_id)}`);
      notify(`${status.result.file_count}개 파일의 ZIP 다운로드를 요청했습니다. 링크는 1시간 동안 작업 내역에서 다시 사용할 수 있습니다.`);
    } finally { button.disabled = false; }
  });
  let analysisMediaId, analysisRequestId, analysisProfiles = [], analysisBusy = false;
  el('edit-selected').after(action('분석 Skill · 사진/명함/견적서', async () => {
    if (analysisBusy) throw new Error('현재 분석 요청 처리가 끝난 후 다시 여세요.');
    const values = selected();
    if (values.length !== 1) throw new Error('분석할 사진 또는 문서 이미지 한 개를 선택하세요.');
    analysisMediaId = values[0]; analysisRequestId = null;
    el('analysis-form').reset(); el('analysis-response').value = ''; el('analysis-request').textContent = '';
    el('analysis-save').disabled = true; el('analysis-status').textContent = '';
    const data = await api('api/analysis/skills'); analysisProfiles = data.items;
    el('analysis-skill').replaceChildren(...analysisProfiles.map(p => new Option(`${p.label} (v${p.version})`, p.skill_id)));
    showAnalysisPersona(); await loadAnalysisHistory(); el('analysis-dialog').showModal();
  }));
  function showAnalysisPersona() {
    const profile = analysisProfiles.find(p => p.skill_id === el('analysis-skill').value);
    el('analysis-persona').textContent = profile ? `${profile.persona}\n${profile.objectives.join('\n')}` : '';
  }
  async function loadAnalysisHistory() {
    const data = await api(`api/analysis/${encodeURIComponent(analysisMediaId)}/results`);
    el('analysis-history').textContent = data.items.length ? JSON.stringify(data.items.map(v => ({
      skill: v.snapshot.skill.label, created_at: v.created_at, stale: v.stale, status: v.status, result: v.result,
    })), null, 2) : '저장된 분석 결과가 없습니다.';
  }
  el('analysis-form').oninput = () => {
    analysisRequestId = null; el('analysis-save').disabled = true;
    el('analysis-request').textContent = ''; showAnalysisPersona();
  };
  el('analysis-close').onclick = () => el('analysis-dialog').close();
  el('analysis-form').onsubmit = async event => {
    analysisBusy = true;
    event.preventDefault(); el('analysis-prepare').disabled = true; el('analysis-save').disabled = true;
    analysisRequestId = null; el('analysis-status').textContent = '이미지 무결성 확인 및 프롬프트 준비 중…';
    const input = {media_id: analysisMediaId, skill_id: el('analysis-skill').value,
      model: el('analysis-model').value, instruction: el('analysis-instruction').value};
    const controls = [...el('analysis-form').querySelectorAll('input, select, textarea')];
    controls.forEach(control => { control.disabled = true; });
    try {
      const result = await api('api/analysis/prepare', 'POST', input);
      analysisRequestId = result.request_id; el('analysis-save').disabled = false;
      el('analysis-request').textContent = JSON.stringify(result, null, 2);
      el('analysis-status').textContent = result.notice;
    } catch (error) { el('analysis-status').textContent = error.message; }
    finally { analysisBusy = false; el('analysis-prepare').disabled = false; controls.forEach(control => { control.disabled = false; }); }
  };
  el('analysis-save').onclick = async () => {
    if (!analysisRequestId) return;
    analysisBusy = true;
    el('analysis-save').disabled = true;
    try {
      const result = JSON.parse(el('analysis-response').value);
      await api('api/analysis/results', 'POST', {request_id: analysisRequestId, result});
      el('analysis-status').textContent = '규격을 검증하고 검토 전 분석 결과로 저장했습니다.';
      await loadAnalysisHistory();
    } catch (error) { el('analysis-status').textContent = error.message; }
    finally { analysisBusy = false; el('analysis-save').disabled = !analysisRequestId; }
  };
  const fields = {events: '이벤트 이름', tags: '태그', person_ids: '사람 ID', category_id: '카테고리', owner_id: '소유자 ID'};
  for (const [key, label] of Object.entries(fields)) {
    const row = make('label', '', 'edit-row'), check = make('input'), input = make('input'); check.type = 'checkbox'; check.id = 'apply-' + key; input.id = 'edit-' + key;
    row.append(check, document.createTextNode(label + ' '), input); el('edit-fields').append(row);
  }
  el('edit-selected').onclick = safe(() => {
    selected(); el('edit-form').reset();
    if (chosen.size === 1) { const item = page.find(i => chosen.has(i.media_id)); for (const key of Object.keys(fields)) el('edit-' + key).value = Array.isArray(item.classification[key]) ? item.classification[key].join(', ') : item.classification[key]; }
    el('edit-dialog').showModal();
  });
  el('edit-close').onclick = () => el('edit-dialog').close();
  el('edit-form').onsubmit = safe(async event => {
    event.preventDefault(); const changes = {};
    for (const key of Object.keys(fields)) if (el('apply-' + key).checked) { const value = el('edit-' + key).value.trim(); changes[key] = ['category_id', 'owner_id'].includes(key) ? value : value.split(',').map(v => v.trim()).filter(Boolean); }
    await api('api/library', 'PATCH', {ids: selected(), changes}); el('edit-dialog').close(); await facets(); await load(); notify('분류를 저장했습니다.');
  });
  function progressText(progress) {
    if (!progress) return '시작 대기 중';
    if (!progress.inventory_complete) return `전체 파일 목록 집계 중 · 현재 ${progress.total.toLocaleString()}개 발견 · 전체 개수 확인 중`;
    if (progress.phase === 'comparing_sources') return '1차 확인: 디렉토리 구조·파일 수·전체 용량을 기존 소스 DB와 비교 중';
    return `전체 ${progress.total.toLocaleString()}개 · 처리 ${progress.processed.toLocaleString()}개 (${progress.percent ?? 0}%) · 신규 ${progress.added} · 갱신 ${progress.updated} · 변경 없음 ${progress.unchanged} · 제외 ${progress.ignored} · 오류 ${progress.error_count ?? progress.errors?.length ?? 0} · 다른 분류·ID의 동일 파일 ${progress.cross_group_duplicate_count ?? 0}개`;
  }
  function jobSummary(status) {
    const result = status.result;
    if (!result) return [];
    const count = value => Number(value || 0).toLocaleString();
    if (status.kind === 'source_folder_sync') {
      return [`기준 경로: ${result.root}`, `소스 ${count(result.items?.length)}개 처리 · 오류 ${count(result.error_count)}건`,
        ...(result.items || []).map(item => `${item.source_id}: 스캔 ${item.scan?.status || '미완료'} · 병합 ${item.merge?.status || '미실행'}${item.error ? ' · ' + item.error : ''}`)];
    }
    if (status.status === 'blocked_low_space') return [result.warning, '새 사진 복사와 병합 DB 반영을 시작하지 않았습니다. 공간 확보 후 전체 병합 실행을 다시 누르세요.'];
    if (status.kind === 'scan') {
      const lines = [
        `스캔 분석: 신규 ${count(result.added)}개 · 갱신 ${count(result.updated)}개 · 변경 없음 ${count(result.unchanged)}개`,
        `다른 소스·카테고리·소유자 ID의 동일 파일: ${count(result.cross_group_duplicate_count)}개 · 아래 상세보기에서 기존 등록·저장 위치 확인`,
        `월별 JSON: ${result.published ? '반영 완료' : '반영 완료되지 않음 · 작업 상태와 경고를 확인하세요.'}`,
        '원본 사진·동영상은 변경하지 않았습니다. 사진 복사본 생성은 별도의 병합 실행이 필요합니다.',
      ];
      if (result.source_inventory) {
        const inventory = result.source_inventory;
        lines.push(`1차 구성 비교: 유사 소스 후보 ${count(inventory.same_layout_count)}개 · 별도 소스 추정 ${count(inventory.different_source_count)}개 · 정보 부족 ${count(inventory.unknown_count)}개`);
      }
      if (result.updated) lines.push('갱신은 스캔 분석 결과를 다시 반영한 개수이며, 사진 내용이나 태그가 변경된 개수는 아닙니다.');
      lines.push(`제외 ${count(result.ignored)}개 · 처리 오류 ${count(result.errors?.length ?? result.error_count)}개`);
      return lines;
    }
    if (['merge', 'merge_preview'].includes(status.kind)) {
      const operations = result.operations || [];
      const summary = result.history_report?.summary;
      const counts = result.unchanged_merge && !operations.length ? {reused: result.fast_skipped_count} : {};
      operations.forEach(operation => { counts[operation.status] = (counts[operation.status] || 0) + 1; });
      return [
        result.preview ? `미리보기: 병합 대상 ${count(counts.planned)}개 · 관리 경로 ${count(result.destination_count ?? new Set(operations.map(op => op.destination)).size)}개 · 실제 복사하지 않음` : `병합 결과: 새 복사 ${count(counts.copied)}개 · 기존 파일 재사용 ${count(counts.reused)}개 (빠른 건너뛰기 ${count(result.fast_skipped_count)}개) · 건너뜀 ${count(counts.skipped)}개 · 오류 ${count(counts.error)}개`,
        ...(result.similar_db?.message ? [result.similar_db.message] : []),
        ...(summary ? [`이번에 복사한 파일 용량 ${count(summary.copied_bytes)} 바이트 · 기존 관리 파일 재사용 ${count(summary.reused_count)}개`] : []),
        `파일명 충돌로 이름을 구분한 항목: ${count(result.renamed_count)}개 (_중복, _중복_2 등)`,
        result.preview ? '병합 실행 시 동일한 관리 파일은 재사용하고 없는 내용만 복사합니다.' : '성공한 복사본의 위치를 사진 JSON에 반영했습니다. 원본 파일은 유지합니다.',
      ];
    }
    if (status.kind?.startsWith('duplicate_db_')) {
      const names = {preview: '미리보기 완료 · 아직 DB에 반영하지 않음', completed: '중복 DB 항목 비활성 보관 완료', undone: 'DB 항목 복원 완료'};
      return [`정리 ${result.remove?.source_id} / ${result.remove?.category} → 유지 ${result.keep?.source_id} / ${result.keep?.category}`,
        `${names[result.status] || result.status} · ${count(result.archive_count)}개`, result.basis];
    }
    if (status.kind === 'source_compare') {
      return [`A: ${result.left?.source_id} / ${result.left?.category || '전체 카테고리'} · ${count(result.left_items)}개`,
        `B: ${result.right?.source_id} / ${result.right?.category || '전체 카테고리'} · ${count(result.right_items)}개`,
        `동일 내용 ${count(result.counts?.same)}개 그룹 · 공통 원본 경로 ${count(result.shared_source_paths)}개 · 공통 관리 경로 ${count(result.shared_managed_paths)}개`,
        result.basis];
    }
    if (status.kind === 'source_cleanup') {
      return [`관리 복사본 삭제 ${count(result.deleted_managed_files)}개 · 공유 복사본 보존 ${count(result.retained_shared_files)}개`, result.warning];
    }
    if (status.kind === 'download') return [`ZIP 준비 완료: ${count(result.file_count)}개 파일`, '다운로드 링크는 준비 완료 후 1시간 동안 사용할 수 있습니다.'];
    if (status.kind === 'source_update') {
      return [`소스 ${result.source_id}: 대상 ${count(result.matched)}개 · 분류 변경 ${count(result.updated)}개 · 변경 없음 ${count(result.unchanged)}개`,
        `적용 카테고리: ${result.category_id} · 소유자: ${result.owner_id}`, result.warning];
    }
    if (status.kind === 'source_rename') {
      return ['소스 ID 변경 작업을 완료했습니다. 현재 ID는 소스 목록에서 확인하세요.',
        '사진 JSON과 스캔 기록의 소스 연결을 변경했습니다. 사진 파일의 위치와 태그는 유지합니다.'];
    }
    return [];
  }
  function mergeProgress(progress) {
    if (progress?.phase === 'similar_lookup') return `유사 사진 검색 DB와 원본 대조 중 · ${(progress.examined ?? 0).toLocaleString()}건 확인`;
    if (progress?.phase === 'source_comparing') return `DB 비교: ${(progress.processed ?? 0).toLocaleString()}/${(progress.total ?? 0).toLocaleString()}개 확인`;
    const timing = window.photoBrowserJobRecords?.mergeEstimateText(progress);
    const withTiming = text => timing ? `${text}\n${timing}` : text;
    if (progress?.phase === 'report_inventory') return withTiming(`보고서용 관리 디렉토리 집계 중 · ${(progress.report_files ?? 0).toLocaleString()}개 확인`);
    if (progress?.phase === 'checking_space') return withTiming(`복사 용량·여유 공간 계산 중 · ${(progress.checked ?? 0).toLocaleString()}/${(progress.check_total ?? 0).toLocaleString()}개 확인`);
    if (!progress?.inventory_complete && progress?.total === undefined) return 'DB와 현재 설정을 읽고 있습니다…';
    return withTiming(`전체 ${(progress?.total ?? 0).toLocaleString()}개 · 처리 ${(progress?.processed ?? 0).toLocaleString()}개 (${progress?.percent ?? 0}%) · 빠른 건너뛰기 ${(progress?.fast_skipped_count ?? 0).toLocaleString()}개`);
  }
  function jobFileText(status, progress) {
    if (!progress?.current_file) return '';
    const roles = {source: '원본 소스 파일', comparison_target: '내용 비교 대상 · 기존 관리 파일',
      merge_destination: '복사 대상 · 관리 저장 경로', temporary_copy: '복사 검증 대상 · 임시 파일',
      managed_directory: '보고서 집계 대상 · 관리 디렉토리', archive_entry: 'ZIP에 담는 미디어 이름'};
    const actions = {comparing_existing: '기존 파일의 SHA-256과 스캔 정보를 비교합니다. 캐시된 해시를 사용할 수 있습니다.',
      checking_space: '복사 예정 경로의 신규 용량을 계산합니다. 아직 복사 중인 파일이라는 뜻은 아닙니다.',
      verifying_source: '기존 관리 파일에 연결하기 전에 원본의 크기와 SHA-256을 검증합니다.',
      reading_source: '복사할 원본을 읽거나 원격 원본을 임시 수신합니다.',
      copying: '원본을 임시 파일로 복사 중입니다. 표시한 관리 경로는 최종 저장 위치입니다.',
      looking_up_place: '저장된 GPS 좌표로 행정구역 이름을 조회합니다.',
      verifying_copy: '임시 복사본의 SHA-256을 확인합니다. 검증 후 관리 경로에 저장합니다.',
      publishing_copy: '검증된 복사본을 최종 관리 경로에 저장합니다.',
      copied: '이 파일의 복사를 완료했습니다. 현재 복사 중이라는 뜻은 아닙니다.',
      reused: '동일한 내용의 기존 관리 파일을 재사용했습니다. 새로 복사하지 않았습니다.',
      fast_skipped: '이전 검증 기록과 파일 크기·수정 시각이 같아 해시 검사와 복사를 건너뛰었습니다.',
      error: '이 복사 대상의 처리에 오류가 발생했습니다.',
      preview_target: '병합 미리보기의 저장 예정 경로입니다. 실제 복사는 하지 않습니다.',
      report_inventory: '보고서 작성을 위해 디렉토리의 파일 수와 용량을 집계합니다.',
      analyzing_source: '원본의 메타데이터·해시 또는 변경 여부를 분석합니다. 병합 복사는 하지 않습니다.',
      archiving: '선택한 미디어를 다운로드 ZIP에 넣고 있습니다.'};
    let role = roles[progress.current_file_role], explanation = actions[progress.current_action];
    if (!role) {
      if (progress.phase === 'report_inventory') role = roles.managed_directory;
      else if (['merge', 'merge_preview'].includes(status.kind)) {
        role = '최근 보고된 관리 대상 경로';
        explanation = '이전 버전 작업 기록입니다. 원본 경로가 아니며 비교·복사·완료 중 어느 단계였는지는 기록되어 있지 않습니다.';
      } else if (status.kind === 'scan') role = roles.source;
      else if (status.kind === 'download') role = roles.archive_entry;
      else role = '처리 대상 경로';
    }
    const prefix = activeStates.includes(status.status) ? '현재/최근 처리 정보' : '마지막 처리 정보';
    const lines = [`${prefix} · ${role}: ${progress.current_file}`];
    if (explanation) lines.push(explanation);
    if (progress.source_file && progress.source_file !== progress.current_file) lines.push(`원본 소스: ${progress.source_file}`);
    if (progress.target_file && progress.target_file !== progress.current_file) lines.push(`최종 관리 경로: ${progress.target_file}`);
    return lines.join('\n');
  }
  function updateJobClock(card) {
    const status = card.clockStatus;
    if (!status) return;
    card.timing.textContent = window.photoBrowserJobRecords.timingText(status, card.serverClock + performance.now() - card.observedAt);
    card.timing.title = status.kind === 'merge' ? '이번 실행의 시작·종료 시각입니다. 경과 시간은 최초 병합 시작부터 계산하며 이어하기의 중지·대기 시간도 포함합니다.' : '작업의 시작·종료 시각과 경과 시간입니다.';
  }
  setInterval(() => { for (const card of jobCards.values()) updateJobClock(card); }, 1000);
  function drawJob(status) {
    if (jobsPage && !visibleJobs.has(status.job_id)) return;
    let card = jobCards.get(status.job_id);
    if (!card) {
      const row = make('details', '', 'source-row job-card'), title = make('summary'), text = make('p'), bar = make('progress'), file = make('p'), warning = make('p', '', 'scan-warning');
      const changes = make('section'), changesTitle = make('h4', '주요 처리 결과 · 반영 사항'), changesList = make('ul');
      changes.append(changesTitle, changesList);
      row.open = activeStates.includes(status.status);
      bar.max = 100; bar.setAttribute('aria-label', '작업 처리 진행률');
      const stop = action('중지하고 저장', async () => {
        if (!confirm(`${jobLabel(status)} 작업을 중지하시겠습니까?\n다른 접속자에게도 적용됩니다. 진행 상황을 저장한 뒤 중지합니다.`)) return;
        const result = await api(`api/jobs/${status.job_id}/stop`, 'POST', {});
        drawJob(result); notify('중지를 요청했습니다. 현재 작업을 정리하고 저장하는 동안 기다려 주세요.');
      });
      const resume = action('병합 이어하기', () => job('api/merge', {preview: false, resume: card.mergeId}));
      const reports = make('p');
      const timing = make('p', '', 'job-timing');
      const archive = window.photoBrowserJobRecords.createArchiveControls(api);
      const scanDuplicates = window.photoBrowserScanDuplicates.createControls(api);
      row.append(title, timing, text, bar, file, warning, changes, scanDuplicates.root, reports, stop, resume, archive.root); el('scan-jobs').prepend(row);
      card = {row, title, timing, text, bar, file, warning, changes, changesList, reports, stop, resume, archive, scanDuplicates}; jobCards.set(status.job_id, card);
    }
    card.createdAt = status.created_at;
    if (!jobsPage) {
      const ordered = [...jobCards.entries()].sort((a, b) => b[1].createdAt.localeCompare(a[1].createdAt));
      for (const [id, old] of ordered.slice(3)) { old.row.remove(); jobCards.delete(id); }
      for (const [, entry] of ordered.slice(0, 3)) el('scan-jobs').append(entry.row);
    }
    const p = status.result || status.progress;
    card.clockStatus = status; card.observedAt = performance.now(); card.serverClock = Date.parse(status.server_time) || Date.now();
    updateJobClock(card);
    card.archive.update(status);
    card.scanDuplicates.update(status);
    card.reports.replaceChildren();
    if (status.result?.history_report) reportLinks(card.reports, status.result.history_report);
    if (status.kind === 'download' && status.result?.download_id) {
      if (status.result.expires_at <= Date.now() / 1000) card.reports.textContent = '다운로드 링크가 만료되었습니다. 파일을 다시 선택하세요.';
      else { const link = make('a', '선택 파일 ZIP 다운로드'); link.href = `api/downloads/${encodeURIComponent(status.result.download_id)}`; link.download = ''; link.target = '_blank'; link.rel = 'noopener'; card.reports.append(link); }
    }
    const summary = jobSummary(status);
    if (status.previous_archive) summary.push('이전 작업 기준 TXT · ' + status.previous_archive);
    if (status.archive_warning) summary.push(status.archive_warning);
    const history = status.result?.history_report;
    if (history?.previous_archive) summary.push('병합 기준 TXT · ' + history.previous_archive);
    if (history?.archive_warning) summary.push(history.archive_warning);
    const post = status.result?.post_merge;
    if (post) {
      if (post.stage === 'awaiting_choice') summary.push('병합 직후 중복 ' + post.group_count + '그룹 발견 · 병합 후 검사에서 처리 방법 선택');
      else if (post.counts) summary.push('원본 대조 ' + post.counts.checked + '개 · 다른 경로 보존 ' + post.counts.alternate +
        '개 · 누락 ' + post.counts.missing + '개 · 오류 ' + post.counts.error + '건 · 삭제 제외 ' + (post.excluded_copies || 0) + '개');
      else summary.push(post.error || '원본 대조 미완료');
    }
    card.changes.hidden = !summary.length;
    card.changesList.replaceChildren(...summary.map(line => make('li', line)));
    card.title.textContent = `${status.kind === 'source_rename' ? '소스 ID 변경 · ' + status.source_id : jobLabel(status)} · ${stateNames[status.status] || status.status}`;
    if (!activeStates.includes(status.status)) {
      card.title.textContent += ` · ${status.status === 'completed' ? '완료' : '종료'}: ${window.photoBrowserJobRecords.formatTime(status.finished_at)}`;
    }
    card.text.textContent = status.kind === 'source_folder_sync' ? `하위 소스 ${p?.folder_source_id || ''} · ${p?.folder_processed ?? p?.items?.length ?? 0}/${p?.folder_total ?? p?.registration?.items?.length ?? 0}개 · ${p?.phase || ''} · ${p?.processed || 0}/${p?.total || 0}개 파일` : ['merge', 'merge_preview'].includes(status.kind) ? mergeProgress(p) : status.kind === 'download' ? `ZIP 준비: ${p?.processed ?? p?.file_count ?? 0}/${p?.total ?? p?.file_count ?? 0}개` : status.kind === 'scan' ? progressText(p) : '결과는 아래 작업 결과에 표시합니다.';
    if (review.phases[p?.phase]) {
      card.text.textContent = review.phases[p.phase] + ' · ' + (p.processed || 0) + (p.total ? ' / ' + p.total : '') + '개';
      if (activeStates.includes(status.status)) review.showProgress(p);
    }
    card.bar.hidden = !['merge_review', 'scan', 'merge', 'merge_preview', 'download'].includes(status.kind);
    if (review.phases[p?.phase] && p.total) card.bar.value = p.processed * 100 / p.total;
    else if (status.kind === 'download' && status.result?.download_id) card.bar.value = 100;
    else if (p?.inventory_complete || (['merge', 'merge_preview', 'download'].includes(status.kind) && p?.total !== undefined)) card.bar.value = p?.percent ?? 0; else card.bar.removeAttribute('value');
    card.file.textContent = jobFileText(status, p);
    card.file.style.whiteSpace = 'pre-wrap';
    const disk = p?.disk;
    const spaceText = p?.disk_space ? `신규 복사 ${(p.disk_space.copy_bytes / 1073741824).toFixed(2)} GiB · DB 예상 증가 ${(p.disk_space.db_estimated_bytes / 1073741824).toFixed(2)} GiB\n` + p.disk_space.volumes.map(v => `${v.path}: 여유 ${(v.free_bytes / 1073741824).toFixed(2)} GiB / 필요 ${(v.required_bytes / 1073741824).toFixed(2)} GiB (여유 기준 포함)`).join('\n') : '';
    card.warning.textContent = [spaceText, p?.warning || status.result?.warning || status.warning || status.error, disk ? `DB 여유 ${(disk.free_bytes / 1048576).toFixed(0)} MiB / 예상 필요 ${(disk.required_bytes / 1048576).toFixed(0)} MiB` : ''].filter(Boolean).join('\n');
    card.stop.hidden = !['merge_review', 'source_folder_sync', 'scan', 'merge'].includes(status.kind) || !activeStates.includes(status.status);
    card.stop.disabled = status.status === 'stopping';
    card.mergeId = p?.merge_id;
    card.resume.hidden = status.kind !== 'merge' || !card.mergeId || !['stopped', 'interrupted', 'failed'].includes(status.status);
  }
  function watchJob(id) {
    if (watchers.has(id)) return watchers.get(id);
    const watching = (async () => {
      let status;
      do {
        status = await api('api/jobs/' + id); drawJob(status);
        el('job-status').textContent = `${stateNames[status.status] || status.status} · ${jobLabel(status)}`;
        if (status.kind === 'merge_preview') {
          const progress = status.result || status.progress;
          el('job-status').textContent += ' · ' + mergeProgress(progress);
          if (activeStates.includes(status.status)) el('merge-settings').textContent = [mergeProgress(progress), jobFileText(status, progress)].filter(Boolean).join('\n');
        }
        if (activeStates.includes(status.status)) await new Promise(resolve => setTimeout(resolve, 1000));
      } while (activeStates.includes(status.status));
      if (status.result?.post_merge || status.kind === 'merge_review') {
        await review.load();
        const problem = status.error || status.result?.post_merge?.error;
        if (problem) el('review-warning').textContent = problem;
      }
      el('job-result').textContent = JSON.stringify(status.result || status.error || status.warning, null, 2);
      if (status.result?.settings) {
        el('merge-settings').textContent = '병합에 적용된 설정 · 경로 확인\n' + JSON.stringify({
          created_at: status.result.created_at, total: status.result.total,
          settings: status.result.settings, similar_db: status.result.similar_db,
          destination_conflicts: status.result.destination_conflicts,
          warning: status.result.warning,
        }, null, 2);
      }
      const warning = status.result?.warning || status.error || status.warning;
      if (status.status === 'blocked_low_space') {
        notify(warning); alert(warning); return;
      }
      await loadConfig();
      if (status.result?.history_scope) await loadJobs();
      if (status.kind === 'merge') await loadMergeReports();
      if (!el('library-panel').hidden || !el('managed-panel').hidden) { await facets(); await load(); }
      const post = status.result?.post_merge;
      notify(post ? (post.stage === 'awaiting_choice' ? '관리 폴더 안에 중복이 있습니다. 병합 후 검사에서 처리 방법을 선택하세요.' :
        post.ok ? '병합 후 원본 대조를 마쳤습니다.' : '병합 후 검사에서 누락·오류 또는 중단 내용을 확인하세요.') : warning || (status.status === 'stopped' ? '작업을 중지하고 저장했습니다. 이어하기로 재개할 수 있습니다.' : '작업이 완료되었습니다. 결과의 오류 항목도 확인하세요.'));
    })();
    watchers.set(id, watching);
    watching.finally(() => watchers.delete(id)).catch(() => {});
    return watching;
  }
  let reportOffset = 0;
  function reportLinks(container, report) {
    const id = report.report_id;
    const formats = [['html', 'HTML 보고서 보기'], ['json', 'JSON 다운로드']];
    if (report.files?.txt) formats.unshift(['txt', '재사용 기록 TXT']);
    for (const [format, label] of formats) {
      const link = make('a', label);
      link.href = `api/merge-reports/${encodeURIComponent(id)}/${format}${format === 'json' ? '?download=1' : ''}`;
      link.target = '_blank'; link.rel = 'noopener'; link.style.marginRight = '16px'; container.append(link);
    }
  }
  async function loadMergeReports(more = false) {
    if (!more) { reportOffset = 0; el('merge-report-list').replaceChildren(); }
    const result = await api(`api/merge-reports?offset=${reportOffset}&limit=20`);
    for (const report of result.items) {
      const row = make('article', '', 'source-row'), counts = report.summary;
      row.append(make('p', `${new Date(report.started_at).toLocaleString('ko-KR')} · ${stateNames[report.status] || report.status} · ${report.duration_seconds ?? '진행 중'}초`));
      row.append(make('p', `병합 ID: ${report.merge_id}${report.resumed ? ' · 이어하기' : ''}`));
      row.append(make('p', `대상 ${counts.target_count} · 새 복사 ${counts.copied_count} · 동일 내용 재사용 ${counts.reused_count} · 이름 변경 복사 ${counts.renamed_copied_count} · 오류 ${counts.error_count}`));
      if (report.after) row.append(make('p', `관리 파일 ${report.before.file_count} → ${report.after.file_count}개 · ${(report.before.total_bytes / 1048576).toFixed(2)} → ${(report.after.total_bytes / 1048576).toFixed(2)} MiB`));
      reportLinks(row, report); el('merge-report-list').append(row);
    }
    reportOffset += result.items.length;
    el('more-merge-reports').hidden = reportOffset >= result.total;
    if (!result.total) el('merge-report-list').append(make('p', '아직 저장된 병합 실행 보고서가 없습니다.'));
  }
  el('refresh-merge-reports').onclick = safe(() => loadMergeReports());
  el('more-merge-reports').onclick = safe(() => loadMergeReports(true));
  async function job(path, data) {
    const result = await api(path, 'POST', data);
    notify('작업을 시작했습니다. 소스·스캔 화면에서 진행률과 중지 버튼을 확인할 수 있습니다.');
    await watchJob(result.job_id);
  }
  async function loadJobs() {
    const result = await api(`api/jobs?limit=${jobsPage ? 20 : 3}&offset=${jobsOffset}`);
    visibleJobs = new Set(result.items.map(item => item.job_id));
    for (const [id, card] of jobCards) if (!visibleJobs.has(id)) { card.row.remove(); jobCards.delete(id); }
    if (jobsPage) {
      el('jobs-pagination').hidden = false;
      el('jobs-prev').disabled = jobsOffset === 0;
      el('jobs-next').disabled = jobsOffset + 20 >= result.total;
      el('jobs-page-info').textContent = `${Math.floor(jobsOffset / 20) + 1} / ${Math.max(1, Math.ceil(result.total / 20))}페이지 · 전체 ${result.total}개`;
    }
    for (const status of result.items.slice().reverse()) {
      drawJob(status);
      if (activeStates.includes(status.status)) safe(() => watchJob(status.job_id))();
    }
  }
  function managedSourcePath(source) {
    const separator = config.managed_root.includes('\\') ? '\\' : '/';
    return [config.managed_root.replace(/[\\/]+$/, ''), source.category || 'family', source.owner_id || 'default'].join(separator);
  }
  async function loadConfig() {
    config = await api('api/config'); el('managed-root').value = config.managed_root; el('managed-library-root').textContent = `관리 디렉토리: ${config.managed_root}`; el('scan-min-free').value = config.scan_min_free_mb ?? 512; el('source-list').replaceChildren();
    const previousScope = el('merge-source').value;
    el('merge-source').replaceChildren(new Option('전체 소스 (기존 소스 포함)', ''));
    for (const source of config.sources) el('merge-source').add(new Option(`${source.source_id} · ${source.root}`, source.source_id));
    const chosenScope = mergeScopeInitialized && (previousScope === '' || config.sources.some(s => s.source_id === previousScope))
      ? previousScope : (config.sources.at(-1)?.source_id || '');
    mergeScopeInitialized = true;
    el('merge-source').value = chosenScope;
    el('merge-scope-info').textContent = chosenScope ? `병합 대상: ${chosenScope} 소스만 · 스캔 / JSON 생성 후 병합하세요.` : '병합 대상: 전체 소스의 활성 미디어 (기존 소스 포함)';
    el('current-managed-path').replaceChildren(make('div', `관리 루트: ${config.managed_root}`));
    for (const source of config.sources) {
      el('current-managed-path').append(make('div', `${source.source_id}: ${managedSourcePath(source)}`));
    }
    if (!config.sources.length) el('current-managed-path').append(make('div', '등록된 소스 없음'));
    el('current-source-paths').textContent = config.sources.length
      ? config.sources.map(source => `${source.source_id}: ${source.root}`).join('\n')
      : '등록된 소스 없음';
    const sessions = (await api('api/scans')).items;
    config.sources.forEach(source => {
      const row = make('div', '', 'source-row'); row.append(make('p', `${source.source_id} · ${source.protocol} · ${source.root}`));
      const session = sessions.find(s => s.source_id === source.source_id);
      if (session) row.append(make('p', `${stateNames[session.status] || session.status} · ${progressText(session)}`));
      const resume = action('중단 지점부터 이어하기', () => job('api/scan', {source_id: source.source_id, mode: 'resume'}));
      resume.disabled = !session || session.status === 'completed' || session.status === 'running';
      row.append(action('소스 ID 변경', () => {
        el('rename-source-old').textContent = source.source_id;
        el('rename-source-new').value = source.source_id;
        el('rename-source-status').textContent = '';
        el('rename-source-dialog').showModal();
        el('rename-source-new').focus();
        el('rename-source-new').select();
      }));
      row.append(make('p', `신규 사진 기본값: 카테고리 ${source.category || 'family'} · 소유자 ${source.owner_id || 'default'}`));
      row.append(make('p', `관리 출력 경로: ${managedSourcePath(source)}`));
      row.append(action('기존 사진에 카테고리·소유자 적용', async () => {
        if (!confirm(`소스 ${source.source_id}의 기존 활성 사진을 카테고리 ${source.category || 'family'}, 소유자 ${source.owner_id || 'default'}로 변경합니까?\n개별 지정한 카테고리·소유자도 교체합니다. 태그·이벤트·사람과 파일 위치는 유지합니다.\n등록 폼의 변경 사항은 먼저 저장하세요.`)) return;
        await job('api/sources/apply-classification', {source_id: source.source_id});
      }));
      row.append(resume, action('처음부터 전체 재스캔', async () => { if (confirm('중단 지점 대신 처음부터 파일 목록과 메타데이터를 다시 검사합니까? 이벤트·태그와 원본은 유지됩니다.')) await job('api/scan', {source_id: source.source_id, mode: 'restart'}); }));
      row.append(action('스캔 / JSON 생성', () => { selectMergeSource(source.source_id); return job('api/scan', {source_id: source.source_id}); }), action('설정 불러오기', () => fillSourceForm(source)), action('등록 해제', async () => { if (!confirm('스캔 소스 등록을 해제합니까? 기존 JSON과 원본 파일은 유지됩니다.')) return; await api('api/config', 'PUT', {...config, sources: config.sources.filter(s => s.source_id !== source.source_id)}); await loadConfig(); }));
      row.append(action('이 소스 병합 미리보기', async () => { selectMergeSource(source.source_id); await el('merge-preview').onclick(); }),
        action('이 소스 병합 실행', async () => { selectMergeSource(source.source_id); await el('merge-run').onclick(); }));
      el('source-list').append(row);
    });
  }
  function fillSourceForm(source) {
    selectMergeSource(source.source_id);
    for (const [key, value] of Object.entries(source)) {
      const input = el('source-form').elements.namedItem(key);
      if (input) { if (input.type === 'checkbox') input.checked = value; else input.value = value; }
    }
  }
  window.photoBrowserSourceUpdated = async source => {
    await loadConfig();
    el('source-form').reset();
    fillSourceForm(source);
    tab('sources-panel');
    notify(`현재 소스: ${source.source_id} · ${source.root}. 스캔 / JSON 생성 후 병합하면 기존 관리 폴더에 누적됩니다.`);
  };
  let renaming = false;
  el('rename-source-cancel').onclick = () => el('rename-source-dialog').close();
  el('rename-source-dialog').addEventListener('cancel', event => { if (renaming) event.preventDefault(); });
  el('rename-source-form').onsubmit = async event => {
    event.preventDefault();
    if (renaming) return;
    const oldId = el('rename-source-old').textContent;
    const newId = el('rename-source-new').value.trim();
    if (!newId || newId === oldId) {
      el('rename-source-status').textContent = '현재 ID와 다른 새 ID를 입력하세요.';
      return;
    }
    renaming = true;
    el('rename-source-submit').disabled = el('rename-source-cancel').disabled = el('rename-source-new').disabled = true;
    el('rename-source-status').textContent = '사진 JSON과 스캔 기록을 변경하고 있습니다. 완료될 때까지 기다려 주세요…';
    let saved = false;
    try {
      const started = await api('api/sources/rename', 'POST', {old_id: oldId, new_id: newId, background: true});
      let status;
      do {
        await new Promise(resolve => setTimeout(resolve, 1000));
        status = await api(`api/jobs/${encodeURIComponent(started.job_id)}`);
        el('rename-source-status').textContent = '서버에서 사진 JSON과 스캔 기록을 변경 중입니다. 완료 여부를 확인하고 있습니다…';
      } while (['queued', 'running', 'stopping'].includes(status.status));
      if (status.status !== 'completed') throw new Error(status.error || status.warning || `작업 상태: ${status.status}`);
      config = status.result;
      saved = true;
      el('rename-source-old').textContent = newId;
      const sourceId = el('source-form').elements.namedItem('source_id');
      if (sourceId.value === oldId) sourceId.value = newId;
      await loadConfig();
      el('rename-source-dialog').close();
      notify(`소스 ID를 ${oldId} → ${newId}(으)로 저장했습니다. 사진·태그·스캔 기록의 연결을 유지했습니다.`);
    } catch (error) {
      el('rename-source-status').textContent = saved
        ? `ID는 ${newId}(으)로 저장됐지만 화면 갱신에 실패했습니다. 페이지를 새로고침하세요. ${error.message}`
        : `완료를 확인하지 못했습니다. ${error.message} · 연결이 끊겨도 서버 작업은 계속될 수 있습니다. 페이지를 새로고침해 현재 소스 ID와 작업 상태를 확인하세요.`;
    } finally {
      renaming = false;
      el('rename-source-submit').disabled = el('rename-source-cancel').disabled = el('rename-source-new').disabled = false;
    }
  };
  el('managed-form').onsubmit = safe(async event => { event.preventDefault(); await api('api/config', 'PUT', {...config, managed_root: el('managed-root').value, scan_min_free_mb: Number(el('scan-min-free').value)}); await loadConfig(); notify('관리 경로와 스캔 여유 공간 기준을 저장했습니다.'); });
  el('source-form').addEventListener('invalid', event => {
    el('source-save-status').textContent = `필수 입력 또는 형식을 확인하세요: ${event.target.name}`;
  }, true);
  el('source-form').onsubmit = async event => {
    event.preventDefault();
    const form = el('source-form'), source = Object.fromEntries(new FormData(form));
    source.recursive = form.elements.namedItem('recursive').checked;
    const status = el('source-save-status'), button = el('source-save');
    if (button.disabled) return;
    button.disabled = true;
    status.textContent = '소스 설정을 저장하고 있습니다…';
    let saved = false;
    try {
      const {existing} = await api('api/sources/check', 'POST', source);
      if (existing && existing.source_id !== source.source_id) {
        if (!confirm(`같은 경로의 기존 소스 ID는 ${existing.source_id}입니다.\n${source.source_id}(으)로 변경하시겠습니까?`)) {
          status.textContent = '소스 ID 변경을 취소했습니다. 설정은 저장하지 않았습니다.';
          return;
        }
        await api('api/sources/rename', 'POST', {old_id: existing.source_id, new_id: source.source_id});
      }
      // Read current settings to avoid overwriting other sources with a stale UI copy.
      const latest = await api('api/config');
      await api('api/config', 'PUT', {...latest, sources: [...latest.sources.filter(s => s.source_id !== source.source_id), source]});
      const verified = await api('api/config');
      const stored = verified.sources.find(s => s.source_id === source.source_id);
      if (!stored || stored.category !== source.category || stored.owner_id !== source.owner_id) {
        throw new Error('저장 후 카테고리·소유자가 입력값과 다릅니다. 다른 창에서 설정을 변경 중인지 확인하세요.');
      }
      saved = true;
      await loadConfig();
      status.textContent = `저장 확인 완료: ${stored.source_id} · 카테고리 ${stored.category} · 소유자 ${stored.owner_id}. 기존 사진에도 반영하려면 위의 ‘기존 사진에 카테고리·소유자 적용’을 누르세요.`;
      notify(`소스 설정을 저장했습니다: ${stored.category} / ${stored.owner_id}`);
    } catch (error) {
      status.textContent = (saved ? '설정은 저장됐지만 화면 갱신에 실패했습니다. ' : '저장 완료를 확인하지 못했습니다. ') + error.message;
      notify(status.textContent);
    } finally {
      button.disabled = false;
    }
  };
  el('merge-preview').onclick = safe(async () => {
    if (el('managed-root').value !== config.managed_root || Number(el('scan-min-free').value) !== (config.scan_min_free_mb ?? 512)) {
      throw new Error('관리 경로·여유 공간 기준을 먼저 저장한 뒤 갱신하세요.');
    }
    el('job-result').textContent = '';
    el('merge-settings').textContent = '현재 저장된 설정과 사진 분류로 병합 경로를 다시 계산하고 있습니다…';
    await job('api/merge', {preview: true, ...mergeScopeData()});
  });
  el('merge-run').onclick = safe(async () => {
    const scope = mergeScopeData();
    if (confirm(`${scope.source_id ? '소스 ' + scope.source_id + '의 스캔된 활성 파일만' : '전체 소스의 활성 파일 (기존 소스 포함)을'} 월별 관리 디렉토리에 병합 복사합니까?\n이후 관리 폴더 전체의 중복과 원본을 대조합니다. 새 검사로 이전 검사 목록을 교체합니다. 중복 삭제는 별도 확인을 받습니다.`))
      await job('api/merge', {preview: false, ...scope});
  });
  el('verify-selected').onclick = safe(() => job('api/verify', {ids: selected(), full: true}));
  el('trash-selected').onclick = safe(async () => {
    const ids = selected(); if (!confirm(`${ids.length}개 항목을 휴지통으로 이동합니까? 소스 원본은 유지됩니다.`)) return;
    const result = await api('api/trash', 'POST', {ids}); undoId = result.trash_id; el('undo-trash').hidden = false; await load(); await loadTrash(); notify('휴지통으로 이동했습니다. 실행 취소 또는 휴지통에서 복원할 수 있습니다.');
  });
  el('undo-trash').onclick = safe(async () => { await api(`api/trash/${undoId}/restore`, 'POST', {}); el('undo-trash').hidden = true; await load(); await loadTrash(); notify('복원했습니다.'); });
  async function loadTrash() {
    const result = await api('api/trash'); el('trash-list').replaceChildren();
    for (const entry of result.items.reverse()) {
      const row = make('article', '', 'source-row'); row.append(make('p', `${entry.created_at} · ${entry.media_ids.length}개 · ${entry.status}`), make('pre', entry.moves.map(m => m.original).join('\n') || '관리 복사본 없음 / 공유 파일 유지'));
      if (['trashed', 'moving', 'recovery_required', 'restoring'].includes(entry.status)) row.append(action('복원', async () => { await api(`api/trash/${entry.trash_id}/restore`, 'POST', {}); await loadTrash(); await load(); notify('복원했습니다.'); }));
      if (['trashed', 'purge_failed'].includes(entry.status)) row.append(action('영구 삭제…', async () => {
        if (!confirm(`${entry.media_ids.length}개 항목의 휴지통 파일을 영구 삭제합니다. 목록을 확인했습니까?`)) return;
        const prepared = await api(`api/trash/${entry.trash_id}/prepare`, 'POST', {});
        const phrase = prompt(`복구할 수 없습니다. 다음 문구를 입력하세요:\n${prepared.phrase}`);
        if (phrase !== prepared.phrase) { notify('확인 문구가 달라 취소했습니다.'); return; }
        if (!confirm('최종 확인: 휴지통 파일을 영구 삭제합니까?')) return;
        const deleted = await api(`api/trash/${entry.trash_id}/purge`, 'POST', {token: prepared.token, phrase}); await loadTrash(); notify(deleted.status === 'purged' ? '영구 삭제했습니다.' : '일부 파일 삭제에 실패했습니다. 기록을 확인하세요.');
      }));
      el('trash-list').append(row);
    }
  }
  let duplicateRows = [], duplicatePaths = {}, duplicateSelection = new Set(), duplicateJob, duplicateUndo;
  function duplicateButtons() {
    const n = duplicateSelection.size;
    el('duplicate-remove').textContent = '선택 삭제 · ' + n.toLocaleString() + '개';
    el('duplicate-remove').disabled = !!duplicateJob || !n;
    el('duplicate-reset').disabled = !!duplicateJob || !n;
    el('duplicate-auto').disabled = !!duplicateJob || !duplicateRows.length;
    el('duplicate-restore').hidden = !duplicateUndo;
    el('duplicate-restore').disabled = !!duplicateJob;
    el('duplicates-list').querySelectorAll('input').forEach(input => {
      input.disabled = !!duplicateJob;
      input.checked = duplicateSelection.has(input.value);
    });
  }
  async function loadDuplicates(background = false) {
    const result = await api('api/duplicates?paths=1', 'GET', undefined, background === true);
    duplicateRows = result.exact;
    duplicatePaths = result.paths;
    duplicateSelection.clear();
    const list = el('duplicates-list');
    list.replaceChildren();
    for (const key of ['exact', 'candidates']) {
      list.append(make('h3', key === 'exact' ? '동일 파일' : '촬영 시각·위치 후보'));
      let shown = 0;
      const more = make('button', '다음 50개 그룹');
      const append = () => {
        for (const group of result[key].slice(shown, shown + 50)) {
          const row = make('div', '', 'source-row');
          row.append(make('p', group.sha256 || group.reason));
          for (const id of group.members) {
            const info = action(id, async () => detail(await api('api/library/' + encodeURIComponent(id))));
            if (key === 'exact') {
              const label = make('label'), check = make('input');
              check.type = 'checkbox'; check.value = id;
              check.onchange = () => {
                if (!check.checked) duplicateSelection.delete(id);
                else if (duplicateSelection.size >= 3000) el('duplicate-status').textContent = '최대 3,000개까지 선택할 수 있습니다.';
                else if (group.members.every(other => other === id || duplicateSelection.has(other))) {
                  el('duplicate-status').textContent = '각 그룹에서 한 항목은 남겨야 합니다.';
                } else duplicateSelection.add(id);
                duplicateButtons();
              };
              label.append(check, make('span', duplicatePaths[id] || id));
              row.append(label);
            }
            row.append(info);
          }
          list.insertBefore(row, more);
          shown++;
        }
        more.hidden = shown >= result[key].length;
        duplicateButtons();
      };
      list.append(more);
      more.onclick = append;
      append();
      if (!result[key].length) list.append(make('p', '해당 항목이 없습니다.'));
    }
  }
  el('duplicate-auto').onclick = () => {
    duplicateSelection.clear();
    for (const group of duplicateRows) {
      for (const id of group.members.slice(1)) {
        if (duplicateSelection.size >= 3000) break;
        duplicateSelection.add(id);
      }
      if (duplicateSelection.size >= 3000) break;
    }
    el('duplicate-status').textContent = '전체 그룹에서 첫 항목을 남기고 최대 3,000개를 선택했습니다.';
    duplicateButtons();
  };
  el('duplicate-reset').onclick = () => { duplicateSelection.clear(); duplicateButtons(); };
  async function duplicateAction(restore) {
    const ids = Array.from(duplicateSelection);
    const message = restore ? '방금 삭제한 중복 항목을 모두 복원할까요?' :
      ids.length.toLocaleString() + '개를 휴지통으로 옮길까요? 소스 원본과 공유 관리 파일은 유지됩니다.\n' +
      ids.slice(0, 8).map(id => duplicatePaths[id] || id).join('\n') + (ids.length > 8 ? '\n외 ' + (ids.length - 8) + '개' : '');
    if (!confirm(message)) return;
    const status = el('duplicate-status');
    duplicateJob = true;
    duplicateButtons();
    try {
      const started = await api(restore ? 'api/duplicates/trash/' + duplicateUndo + '/restore' :
        'api/duplicates/trash', 'POST', restore ? {} : {ids});
      let current;
      do {
        current = await api('api/jobs/' + started.job_id);
        const p = current.progress;
        status.textContent = (restore ? '복원 중' : '휴지통 이동 중') + (p ? ' · ' + p.processed + '/' + p.total : '…');
        if (activeStates.includes(current.status)) await new Promise(resolve => setTimeout(resolve, 1000));
      } while (activeStates.includes(current.status));
      if (current.status !== 'completed') throw Error(current.error || '작업이 중단되었습니다. 휴지통을 확인하세요.');
      duplicateUndo = restore ? null : current.result.trash_id;
      status.textContent = current.result.count + (restore ? '개 복원 완료' : '개 삭제 완료 · 휴지통에서 복원 가능');
      await loadDuplicates(true);
    } catch (error) { status.textContent = error.message; }
    finally { duplicateJob = false; duplicateButtons(); }
  }
  el('duplicate-remove').onclick = () => duplicateAction(false);
  el('duplicate-restore').onclick = () => duplicateAction(true);
  async function loadDuplicateSources() {
    const status = el('duplicate-sources-status'), list = el('duplicate-sources-list');
    const button = el('find-duplicate-sources');
    button.disabled = true; list.replaceChildren(); status.textContent = '스캔 DB의 소스별 파일 목록을 비교하고 있습니다…';
    try {
      const result = await api('api/duplicate-sources');
      status.textContent = `중복 후보 ${result.groups.length}개 그룹 · ${result.basis}`;
      for (const group of result.groups) {
        const row = make('section', '', 'source-row');
        row.append(make('h3', `${group.sources.length}개 소스 · ${group.file_count.toLocaleString()}개 파일 · ${group.total_bytes.toLocaleString()}바이트`));
        row.append(make('p', group.same_content ? '스캔 당시 SHA-256도 모두 같습니다.' : '주의: 파일 목록과 크기는 같지만 SHA-256이 다른 파일이 있습니다. 내용이 동일한 소스로 판단하지 마세요.'));
        for (const source of group.sources) {
          const line = make('p', `${source.source_id} · ${source.root} `);
          const keep = make('select'); keep.setAttribute('aria-label', `${source.source_id} 대신 유지할 소스`);
          group.sources.filter(other => other.source_id !== source.source_id).forEach(other => keep.add(new Option(`유지: ${other.source_id}`, other.source_id)));
          line.append(keep, action('소스 해제·관리 복사본 삭제', async () => {
            if (!confirm(`${source.source_id} 등록을 해제하고 ${keep.value}를 유지합니까?\n원본 파일은 유지합니다. 이 소스 전용 관리 복사본은 영구 삭제합니다. 다른 소스가 참조하는 공유 복사본은 유지합니다.`)) return;
            await job('api/duplicate-sources/unregister', {source_id: source.source_id, keep_id: keep.value, fingerprint: group.fingerprint, background: true});
            await loadConfig(); await loadDuplicateSources();
          }));
          row.append(line);
        }
        const details = make('details'), title = make('summary', '비교한 파일 목록');
        const listing = make('pre'); let shown = 0;
        const more = action('파일 목록 100개 더 보기', () => {
          const batch = group.files.slice(shown, shown + 100);
          listing.append(document.createTextNode(batch.map(file => `${file.relative_path} · ${file.size_bytes.toLocaleString()}바이트`).join('\n') + '\n'));
          shown += batch.length; more.hidden = shown >= group.files.length;
        });
        details.append(title, listing, more); row.append(details); list.append(row);
        more.click();
      }
    } catch (error) { status.textContent = error.message; throw error; }
    finally { button.disabled = false; }
  }
  el('find-duplicate-sources').onclick = safe(loadDuplicateSources);
  el('refresh-trash').onclick = safe(loadTrash); el('refresh-duplicates').onclick = safe(loadDuplicates);
  el('refresh-jobs').onclick = safe(async () => { await loadConfig(); await loadJobs(); });
  el('jobs-prev').onclick = safe(async () => { jobsOffset = Math.max(0, jobsOffset - 20); await loadJobs(); });
  el('jobs-next').onclick = safe(async () => { jobsOffset += 20; await loadJobs(); });
  tab(jobsPage || sourcesOnly ? 'sources-panel' : managedPage ? 'managed-panel' : 'library-panel');
  safe(async () => {
    await loadConfig();
    if (!jobsPage && !sourcesOnly) { await facets(); await load(); }
    await loadJobs();
    if (!jobsPage) { await loadMergeReports(); await review.load(); }
  })();
})();
