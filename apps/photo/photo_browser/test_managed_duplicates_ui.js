/* Run with node test_managed_duplicates_ui.js. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function element(tag) {
  return {children: [], value: '', hidden: true,
    get textContent() { return this.children.map(node => typeof node === 'string' ? node : node.textContent).join(''); },
    removeAttribute(key) { delete this[key]; },
    set textContent(value) { this.children = [value]; },
    append(...children) {
      this.children.push(...children);
      if (tag === 'select') this.value = this.children[0]?.value || '';
    },
    replaceChildren(...children) { this.children = []; this.value = ''; this.append(...children); }};
}

async function main() {
  const nodes = {};
  const document = {createElement: element, getElementById(id) {
    return nodes[id] ||= element(['managed-files-run', 'managed-archive-choice'].includes(id) ? 'select' : 'div');
  }};
  const runs = [
    {job_id: 'active', started_at: '2026-12-22T10:00:00Z', status: 'running', count: 0},
    {job_id: 'new', started_at: '2026-12-22T09:00:00Z', status: 'completed', count: 2},
    {job_id: 'old', started_at: '2026-12-21T09:00:00Z', status: 'interrupted', count: 1}
  ];
  const name = '20261221-180000-old.txt';
  const scans = [];
  let scope;
  async function fetch(url, options) {
    const {pathname, searchParams} = new URL(url, 'http://localhost/');
    if (pathname === '/api/managed-duplicates/scan') {
      const data = JSON.parse(options.body);
      scope = data.scope;
      scans.push(data);
      return {ok: true, json: () => ({job_id: 'id'})};
    }
    if (pathname === '/api/jobs/id') return {ok: true, json: () => ({status: 'completed'})};
    if (pathname === '/api/managed-duplicates/scan-status') {
      const group = {size: 123, sha: 'a'.repeat(64), copies: [
        {path: '/managed/db.png', ids: ['db']}, {path: '/managed/legacy.png', ids: []}
      ]};
      const result = {scope, groups: scope === 'managed' ? [group] : [], folders: [], managed_root: '/managed'};
      return {ok: true, json: () => ({result})};
    }
    if (pathname === '/api/managed-duplicates/scan-archives') {
      if (options.method === 'POST') {
        assert.equal(JSON.parse(options.body).job_id, 'old');
        return {ok: true, json: () => ({name})};
      }
      return {ok: true, json: () => ({directory: '/db/managed-duplicate-history', names: ['new.txt', name]})};
    }
    assert.equal(pathname, '/api/managed-duplicates/scan-files');
    if (!searchParams.has('job_id')) return {ok: true, json: () => ({runs})};
    const run = runs.find(item => item.job_id === searchParams.get('job_id'));
    const page = Number(searchParams.get('page'));
    const file = {path: page === 1 ? '/사진/family/tinyos/<test>.jpg' : 'D:\\photo_box\\tinyos\\사진 1.jpg',
      checked_at: run.started_at, expected_size: 8, ids: ['a'],
      outcome: run.job_id === 'old' ? 'failed' : 'matched', method: page === 1 ? 'hashed' : 'reused'};
    return {ok: true, json: () => ({job_id: run.job_id, page, count: run.count, page_size: 1, files: run.count ? [file] : []})};
  }
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, 'static/managed_duplicates.js'), 'utf8'),
    {document, fetch, URLSearchParams, MutationObserver: class { observe() {} }});
  const section = nodes['managed-duplicates-files'];
  const choice = nodes['managed-files-run'];
  const list = nodes['managed-files-list'];
  const next = nodes['managed-files-next'];
  const prev = nodes['managed-files-prev'];
  const title = () => list.children[0].children[0].children[0].children[0];
  const pathColumns = () => title().children.slice(1).map(node => node.textContent);
  section.open = true;
  section.ontoggle();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(choice.value, 'new');
  assert.match(title().textContent, /해시 계산.*<test>/);
  assert.deepEqual(pathColumns(), ['/사진/family/tinyos/', '<test>.jpg']);
  assert.equal(next.disabled, false);
  await next.onclick();
  assert.equal(list.start, 2);
  assert.match(title().textContent, /해시 재사용/);
  assert.deepEqual(pathColumns(), ['D:\\photo_box\\tinyos\\', '사진 1.jpg']);
  assert.equal(next.disabled, true);
  assert.equal(prev.disabled, false);
  await nodes['managed-files-refresh'].onclick();
  assert.equal(choice.value, 'new');
  assert.equal(list.start, 2);
  choice.value = 'active';
  await choice.onchange();
  assert.equal(nodes['managed-files-save'].disabled, true);
  assert.match(nodes['managed-files-status'].textContent, /검사 중/);
  choice.value = 'old';
  await choice.onchange();
  assert.equal(list.start, 1);
  assert.match(title().textContent, /검사 오류/);
  assert.equal(prev.disabled, true);
  assert.equal(next.disabled, true);
  await nodes['managed-files-refresh'].onclick();
  assert.equal(choice.value, 'old');
  assert.equal(nodes['managed-files-save'].disabled, false);
  await nodes['managed-files-save'].onclick();
  assert.equal(nodes['managed-archives'].open, true);
  assert.equal(nodes['managed-archive-choice'].value, name);
  assert.equal(nodes['managed-archive-view'].href, 'api/managed-duplicates/scan-archives/' + name);
  assert.equal(nodes['managed-archive-download'].href, 'api/managed-duplicates/scan-archives/' + name + '?download=1');
  section.open = nodes['managed-archives'].open = false;
  nodes['managed-duplicates-force'].checked = true;
  await nodes['managed-duplicates-all'].onclick();
  assert.match(nodes['managed-duplicates-status'].textContent, /managed 전체.*1개 그룹/);
  const results = nodes['managed-duplicates-results'];
  assert.match(results.textContent, /legacy.png.*조회 전용/);
  assert.doesNotMatch(results.textContent, /선택한 사본 휴지통/);
  assert.equal(results.children[0].children[1].children[0].disabled, true);
  nodes['managed-duplicates-force'].checked = false;
  await nodes['managed-duplicates-search'].onclick();
  assert.deepEqual(scans, [{force: true, scope: 'managed'}, {force: false, scope: 'sources'}]);
  assert.equal(results.textContent, '');
  assert.equal(nodes['managed-duplicates-all'].disabled, false);
}

main().catch(error => { console.error(error); process.exitCode = 1; });
