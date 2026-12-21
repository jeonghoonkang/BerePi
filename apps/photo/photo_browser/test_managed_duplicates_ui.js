/* Run with node test_managed_duplicates_ui.js. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function element(tag) {
  return {children: [], value: '', hidden: true,
    append(...children) {
      this.children.push(...children);
      if (tag === 'select') this.value = this.children[0]?.value || '';
    },
    replaceChildren(...children) { this.children = []; this.value = ''; this.append(...children); }};
}

async function main() {
  const nodes = {};
  const document = {createElement: element, getElementById(id) {
    return nodes[id] ||= element(id === 'managed-files-run' ? 'select' : 'div');
  }};
  const runs = [
    {job_id: 'new', started_at: '2026-12-22T09:00:00Z', status: 'completed', count: 2},
    {job_id: 'old', started_at: '2026-12-21T09:00:00Z', status: 'interrupted', count: 1}
  ];
  async function fetch(url) {
    const {pathname, searchParams} = new URL(url, 'http://localhost/');
    assert.equal(pathname, '/api/managed-duplicates/scan-files');
    if (!searchParams.has('job_id')) return {ok: true, json: () => ({runs})};
    const run = runs.find(item => item.job_id === searchParams.get('job_id'));
    const page = Number(searchParams.get('page'));
    const file = {path: '/사진/<test>.jpg', checked_at: run.started_at, expected_size: 8, ids: ['a'],
      outcome: run.job_id === 'old' ? 'failed' : 'matched', method: page === 1 ? 'hashed' : 'reused'};
    return {ok: true, json: () => ({page, count: run.count, page_size: 1, files: [file]})};
  }
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, 'static/managed_duplicates.js'), 'utf8'),
    {document, fetch, URLSearchParams, MutationObserver: class { observe() {} }});
  const section = nodes['managed-duplicates-files'];
  const choice = nodes['managed-files-run'];
  const list = nodes['managed-files-list'];
  const next = nodes['managed-files-next'];
  const prev = nodes['managed-files-prev'];
  const title = () => list.children[0].children[0].children[0].textContent;
  section.open = true;
  section.ontoggle();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(choice.value, 'new');
  assert.match(title(), /해시 계산.*<test>/);
  assert.equal(next.disabled, false);
  await next.onclick();
  assert.equal(list.start, 2);
  assert.match(title(), /해시 재사용/);
  assert.equal(next.disabled, true);
  assert.equal(prev.disabled, false);
  choice.value = 'old';
  await choice.onchange();
  assert.equal(list.start, 1);
  assert.match(title(), /검사 오류/);
  assert.equal(prev.disabled, true);
  assert.equal(next.disabled, true);
}

main().catch(error => { console.error(error); process.exitCode = 1; });
