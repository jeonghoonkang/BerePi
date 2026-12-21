(() => {
  const search = document.getElementById('managed-duplicates-search');
  const status = document.getElementById('managed-duplicates-status');
  const results = document.getElementById('managed-duplicates-results');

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
      results.inert = search.disabled = true;
      try {
        const entry = await api('/trash', {sha: group.sha, copies});
        await load(entry.moved + '개 사본을 휴지통으로 이동했습니다. ');
      } catch (err) {
        status.textContent = err.message;
      } finally {
        results.inert = search.disabled = false;
      }
    };
    box.append(remove);
    return box;
  }

  async function load(prefix = '') {
    search.disabled = true;
    results.replaceChildren();
    status.textContent = prefix + '관리 사본의 내용을 확인하고 있습니다…';
    try {
      const {groups} = await api();
      status.textContent = prefix + (groups.length ? '동일 사진 ' + groups.length + '개 그룹' :
        '관리 사본이 여러 경로에 있는 동일 사진이 없습니다. 소스 간 유사 사진 검색 결과가 있어야 합니다.');
      for (const group of groups) results.append(render(group));
    } catch (err) {
      status.textContent = prefix + err.message;
    } finally {
      search.disabled = false;
    }
  }
  search.onclick = () => load();
})();
