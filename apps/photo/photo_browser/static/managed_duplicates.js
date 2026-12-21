(() => {
  const search = document.getElementById('managed-duplicates-search');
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
    folders.inert = results.inert = search.disabled = value;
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

  async function waitForMove(jobId) {
    for (;;) {
      const response = await fetch('api/jobs/' + encodeURIComponent(jobId), {cache: 'no-store'});
      const job = await response.json();
      if (!response.ok) throw Error(job.error || '작업 상태를 읽을 수 없습니다.');
      if (job.status === 'completed') return job.result;
      if (!['queued', 'running', 'stopping'].includes(job.status)) {
        throw Error(job.error || '일괄 이동이 중단되었습니다.');
      }
      const progress = job.progress;
      status.textContent = progress?.total ? `휴지통으로 이동 중 ${progress.processed}/${progress.total}` :
        '일괄 이동을 위해 파일과 보관 사본을 다시 확인하고 있습니다…';
      await new Promise(resolve => setTimeout(resolve, 800));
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
          remove_folder: plan.remove_folder, keep_folder: plan.keep_folder, plan_id: plan.plan_id
        });
        const entry = await waitForMove(job.job_id);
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
      renderPlan(await api('/folder-preview', {remove_folder: option.remove_folder, keep_folder: option.keep_folder}));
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
    for (const copy of group.copies) {
      const label = document.createElement('label');
      const check = document.createElement('input');
      check.type = 'checkbox';
      check.onchange = () => {
        if (check.checked) chosen.add(copy);
        else chosen.delete(copy);
        remove.disabled = !chosen.size || chosen.size === group.copies.length;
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
        const entry = await api('/trash', {sha: group.sha, copies});
        await load(entry.moved + '개 사본을 휴지통으로 이동했습니다. ');
      } catch (err) {
        status.textContent = err.message;
      } finally {
        busy(false);
      }
    };
    box.append(remove);
    return box;
  }

  async function load(prefix = '') {
    busy(true);
    renderFolders([]);
    results.replaceChildren();
    status.textContent = prefix + '관리 사본의 내용을 확인하고 있습니다…';
    try {
      const {groups, folders, managed_root} = await api();
      renderFolders(folders, managed_root);
      status.textContent = prefix + (groups.length ? '동일 사진 ' + groups.length + '개 그룹' :
        '관리 사본이 여러 경로에 있는 동일 사진이 없습니다. 소스 간 유사 사진 검색 결과가 있어야 합니다.');
      for (const group of groups) results.append(render(group));
    } catch (err) {
      status.textContent = prefix + err.message;
    } finally {
      busy(false);
    }
  }
  search.onclick = () => load();
})();
