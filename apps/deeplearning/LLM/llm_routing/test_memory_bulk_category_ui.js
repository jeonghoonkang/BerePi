const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, 'server_routing.py'), 'utf8');
const start = source.indexOf('function selectedTextMemoryRows()');
const end = source.indexOf('async function markMemorySelection()', start);
// These functions live in the Python HTML string; decode its doubled backslashes.
const slash = String.fromCharCode(92);
const script = source.slice(start, end).split(slash.repeat(2)).join(slash);

function setup(rows) {
  const elements = {};
  for (const id of ['memory_selection_status', 'memory_bulk_category', 'memory_bulk_new_category',
                    'memory_bulk_category_panel', 'memory_category']) {
    elements[id] = {value: '', textContent: '', hidden: true, options: [],
      replaceChildren(...children) { this.options = children; },
      append(child) { this.options.push(child); }};
  }
  elements.memory_category.options = [{value:''}, {value:'미분류'}, {value:'업무/출장'}];
  const sent = [];
  const state = {memoryBusy:false, memoryPage:1, document:{
    getElementById:id => elements[id], querySelectorAll:() => rows},
    Option:function(text, value) {this.text = text; this.value = value;},
    window:{confirm:() => true}, api:async (_url, request) => { sent.push(JSON.parse(request.body)); },
    setMemoryBusy:value => {state.memoryBusy = value;}, loadMemoryPage:async () => {}};
  vm.createContext(state);
  vm.runInContext(script, state);
  return {state, elements, sent};
}
const row = (id, kind='text') => ({dataset:{contentId:id, owner:'owner-'+id, kind, updatedAt:'123.5'},
  closest:() => ({querySelector:() => ({textContent:'원문 '+id})})});

(async () => {
  let test = setup([row('1'), row('2')]);
  test.state.openBulkMemoryCategory();
  assert.equal(test.elements.memory_bulk_category_panel.hidden, false);
  assert(test.elements.memory_bulk_category.options.some(item => item.value === '업무/출장'));
  test.elements.memory_bulk_category.value = '업무/출장';
  await test.state.applyBulkMemoryCategory();
  assert.equal(test.sent.length, 2);
  assert.equal(test.sent[1].content, '원문 2');
  assert.equal(test.sent[1].expected_content, '원문 2');
  assert.equal(test.sent[1].expected_updated_at, 123.5);
  assert.equal(test.sent[1].category, '업무/출장');
  assert.equal(test.sent[1].user_id, 'owner-2');

  test = setup([row('1')]);
  test.elements.memory_bulk_category.value = '__new__';
  test.elements.memory_bulk_new_category.value = '개인/건강';
  await test.state.applyBulkMemoryCategory();
  assert.equal(test.sent[0].category, '개인/건강');

  test = setup([row('1'), row('2')]);
  test.elements.memory_bulk_category.value = '__new__';
  test.elements.memory_bulk_new_category.value = '논문';
  await test.state.applyBulkMemoryCategory();
  assert.equal(test.sent.length, 2);
  assert.equal(test.sent[0].category, '논문');

  test = setup([row('1')]);
  await test.state.applyBulkMemoryCategory();
  assert.equal(test.sent[0].category, '');

  for (const rows of [[], [row('1'), row('2','photo')]]) {
    test = setup(rows);
    await test.state.applyBulkMemoryCategory();
    assert.equal(test.sent.length, 0);
  }
  for (const category of ['미분류','업무 출장/호텔','업무/','업무/출장/호텔','업무'+slash+'출장/호텔']) {
    test = setup([row('1')]);
    test.elements.memory_bulk_category.value = '__new__';
    test.elements.memory_bulk_new_category.value = category;
    await test.state.applyBulkMemoryCategory();
    assert.equal(test.sent.length, 0, category);
  }
  test = setup([row('1'),row('2'),row('3')]);
  test.state.api = async (_url, request) => {
    if (test.sent.length === 1) throw new Error('conflict');
    test.sent.push(JSON.parse(request.body));
  };
  await test.state.applyBulkMemoryCategory();
  assert.equal(test.sent.length, 1);
  assert.match(test.elements.memory_selection_status.textContent, /1건 변경 후 중단/);
  assert.equal(test.state.memoryBusy, false);
  console.log('Bulk category UI: existing/new/uncategorized, preserved text, validation and partial failure passed.');
})().catch(error => {console.error(error); process.exitCode=1;});
