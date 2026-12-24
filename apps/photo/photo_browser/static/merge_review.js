/* Review state survives a reload on the server. Deletion selections never do. */
window.createMergeReview = ({api, job, el, make, action, safe}) => {
  const selected = new Set();
  const names = {groups:'중복 사본', missing:'누락', error:'오류', excluded:'병합 제외·비활성 원본', ignored:'검사 대상 외 파일', unscanned:'미스캔 원본',
    alternate:'다른 경로에 보존', verified:'예정 경로에 보존'};
  const phases = {review_inventory:'관리 폴더 목록 확인', review_duplicates:'관리 파일 중복 검사',
    review_recheck:'선택 사본과 보존 사본 재검증', review_trash:'휴지통 이동',
    review_library:'관리 파일 SHA-256 대조', review_sources:'소스 원본 SHA-256 대조'};
  let token, version = 0, busy = false;
  const number = n => (n || 0).toLocaleString();
  const status = el('review-status'), warning = el('review-warning'), rows = el('review-rows');
  const keep = el('review-keep'), trash = el('review-trash'), choice = el('review-choice');
  const progress = el('review-progress');
  function updateSelection() {
    el('review-selection').textContent = '전체 페이지에서 ' + number(selected.size) + '개 선택';
    trash.disabled = busy || !selected.size;
    keep.disabled = busy || !!selected.size;
  }
  function renderGroup(group, waiting) {
    const row = make('article', '', 'review-row');
    row.append(make('strong', group.copies.length + '개 동일 · 각 ' + number(group.size) + ' 바이트'),
      make('small', 'SHA-256  ' + group.sha));
    for (const copy of group.copies) {
      const label = make('label'), box = make('input');
      if (waiting && copy.selectable) {
        box.type = 'checkbox';
        box.checked = selected.has(copy.path);
        box.onchange = () => {
          warning.textContent = '';
          if (box.checked && !group.copies.some(c => c.selectable && c.path !== copy.path && !selected.has(c.path))) {
            box.checked = false;
            warning.textContent = '그룹마다 검증된 사본을 하나 이상 남겨주세요.';
          }
          if (box.checked) selected.add(copy.path); else selected.delete(copy.path);
          updateSelection();
        };
        label.append(box);
      }
      const state = waiting ? (copy.selectable ? '삭제 선택' : '조회 전용') : (copy.removed ? '휴지통 이동' : '삭제 제외');
      const path = make('span', state + ' · ' + copy.path.split(/[\\/]/).pop() + ' · 연결 ' + copy.ids.length + '건');
      path.append(make('small', copy.path));
      label.append(path);
      row.append(label);
    }
    rows.append(row);
  }
  function renderResult(item) {
    const row = make('article', '', 'review-row');
    row.append(make('strong', [item.source_id, names[item.status], item.excluded && ('병합 제외 · ' + item.lifecycle), item.unscanned && '미스캔'].filter(Boolean).join(' · ')),
      make('small', '검사 경로  ' + item.path));
    if (item.destination) row.append(make('small', '보관 경로  ' + item.destination));
    if (item.reason) row.append(make('span', item.reason, 'scan-warning'));
    if (item.sha) row.append(make('small', 'SHA-256  ' + item.sha));
    rows.append(row);
  }
  function showProgress(p) {
    if (!phases[p?.phase]) return;
    version++;
    progress.hidden = false;
    choice.hidden = true;
    status.textContent = phases[p.phase];
    status.classList.toggle('review-problem', false);
    rows.replaceChildren();
    el('review-views').replaceChildren();
    el('review-pages').hidden = true;
    el('review-scope').textContent = '';
    progress.querySelector('p').textContent = phases[p.phase] + ' · ' + number(p.processed) +
      (p.total ? ' / ' + number(p.total) : '') + '개 ' + (p.current_file || '');
    const bar = progress.querySelector('progress');
    if (p.total) bar.value = p.processed * 100 / p.total; else bar.removeAttribute('value');
  }
  async function load(view = 'groups', offset = 0) {
    const request = ++version;
    const data = await api('api/merge-review?view=' + view + '&offset=' + offset, 'GET', undefined, true);
    if (request !== version || !data.review) return;
    const r = data.review, c = r.counts, waiting = r.stage === 'awaiting_choice';
    if (r.review_id !== token || !waiting) selected.clear();
    token = r.review_id;
    progress.hidden = true;
    choice.hidden = !waiting;
    updateSelection();
    warning.textContent = r.error || (waiting && (r.scan_errors || r.merge_errors) ? '병합 또는 검사 오류가 있습니다. 오류 목록을 확인하세요.' : '');
    status.classList.toggle('review-problem', Boolean(r.error || (c && !r.ok)));
    el('review-scope').textContent = '검사 시작 ' + new Date(r.started_at).toLocaleString('ko-KR') +
      ' · 대조 소스 ' + r.sources.join(', ') + ' · 관리 폴더 ' + r.root +
      ' · 중복 ' + number(r.group_count) + '그룹 / ' + number(r.copy_count) + '개';
    status.textContent = waiting ? '중복 처리 선택 대기 · 선택을 마치면 소스와 최종 대조합니다.' :
      c ? (r.ok ? '대조한 사진·동영상의 내용 보존 확인' : '대조 완료 · 누락 또는 오류 확인 필요') +
        ' · 원본 ' + number(c.checked) + '개 중 보존 ' + number(c.verified + c.alternate) +
        '개 · 누락 ' + number(c.missing) + '개 · 오류 ' + number(c.error) + '건' :
        ({scanning:'중복 검사 중', verifying:'최종 대조 중'}[r.stage] || '검사 미완료 · 다시 병합해 검사하세요.');
    if (r.excluded_copies !== undefined) el('review-scope').append(make('small',
      '휴지통 이동 ' + number(r.moved) + '개 · 삭제 제외 ' + number(r.excluded_copies) + '개' +
      (r.trash_id ? ' · 복원용 휴지통 ID ' + r.trash_id : '')));
    if (c) el('review-scope').append(make('small', '비활성·미스캔 원본도 보존·누락·오류에 포함됩니다. 검사 대상 외 파일은 대조하지 않습니다.'));
    const views = el('review-views');
    views.replaceChildren();
    for (const [key, label] of Object.entries(names)) {
      const count = key === 'groups' ? r.group_count : c?.[key] ?? (key === 'error' ? r.scan_errors + r.merge_errors : 0);
      if (!c && !count) continue;
      const button = action(label + ' ' + number(count), () => load(key));
      button.setAttribute('aria-pressed', String(key === view));
      views.append(button);
    }
    rows.replaceChildren();
    rows.scrollTop = 0;
    for (const row of data.rows) {
      if (view === 'groups') renderGroup(row, waiting); else renderResult(row);
    }
    el('review-pages').hidden = data.total <= 25;
    el('review-page').textContent = (offset + 1) + '–' + (offset + data.rows.length) + ' / ' + number(data.total);
    el('review-prev').disabled = offset === 0;
    el('review-next').disabled = offset + data.rows.length >= data.total;
    el('review-prev').onclick = safe(() => load(view, offset - 25));
    el('review-next').onclick = safe(() => load(view, offset + 25));
  }
  async function decide(remove) {
    if (busy || !token || remove !== Boolean(selected.size)) return;
    if (remove && !confirm('선택한 관리 사본 ' + selected.size + '개와 연결된 DB 항목을 휴지통으로 옮길까요? 소스 원본은 유지됩니다.')) return;
    busy = true;
    updateSelection();
    warning.textContent = '';
    try {
      await job('api/merge-review/' + token, remove ? {action:'trash', paths:[...selected], confirm_trash:true} : {action:'exclude'});
    } catch (error) { warning.textContent = error.message; }
    finally { busy = false; updateSelection(); }
  }
  keep.onclick = () => decide(false);
  trash.onclick = () => decide(true);
  el('review-refresh').onclick = safe(() => load());
  return {load, showProgress, phases};
};
