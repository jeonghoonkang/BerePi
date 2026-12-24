/* Run with node test_merge_review_ui.js. */
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');

const nodes = {};
function make(tag, text = '') {
  return {tag, textContent:text, children:[], classList:{toggle() {}},
    append(...items) { this.children.push(...items); },
    replaceChildren(...items) { this.children = items; },
    setAttribute(key, value) { this[key] = value; },
    removeAttribute(key) { delete this[key]; },
    querySelector:tag => el(tag)};
}
const el = id => nodes[id] ||= make('div');
const window = {}, jobs = [];
let confirmed = false;
vm.runInNewContext(fs.readFileSync(__dirname + '/static/merge_review.js', 'utf8'),
  {window, confirm:() => confirmed});
const copies = ['a','b','c'].map(name => ({path:'/' + name + '.jpg', selectable:name !== 'c', ids:[]}));
const review = {stage:'awaiting_choice', review_id:'current', sources:['A'], group_count:1, copy_count:3};
let page = {review, total:1, rows:[{copies, sha:'abc', size:51}]};
const ui = window.createMergeReview({el, make, safe:f => f, api:async () => page,
  action:(name, onclick) => Object.assign(make('button', name), {onclick}), job:async (...args) => jobs.push(args)});
async function main() {
  await ui.load();
  const [a,b,c] = el('review-rows').children[0].children.slice(2).map(label => label.children[0]);
  assert.equal(c.tag, 'span');
  assert.equal(el('review-choice').hidden, false);
  assert.equal(el('review-trash').disabled, true);
  a.checked = true; a.onchange();
  b.checked = true; b.onchange();
  assert.equal(b.checked, false);
  assert.equal(el('review-keep').disabled, true);
  await el('review-trash').onclick();
  assert.equal(jobs.length, 0);
  confirmed = true;
  await el('review-trash').onclick();
  assert.equal(jobs[0][0], 'api/merge-review/current');
  assert.equal(jobs[0][1].paths.join(), '/a.jpg');
  assert.equal(jobs[0][1].confirm_trash, true);
  review.review_id = 'new';
  await ui.load();
  assert.equal(el('review-trash').disabled, true);
  await el('review-keep').onclick();
  assert.equal(jobs[1][1].action, 'exclude');
  ui.showProgress({phase:'review_library', processed:3, total:4});
  assert.equal(el('progress').value, 75);
  Object.assign(review, {stage:'completed', counts:{checked:3, alternate:1, verified:0, missing:1, error:1}});
  page.rows = [{status:'alternate', path:'/a.jpg', destination:'/b.jpg'}];
  await ui.load('alternate');
  assert.equal(el('review-choice').hidden, true);
  assert.match(el('review-status').textContent, /누락 1개 · 오류 1건/);
  assert.match(el('review-rows').children[0].children[2].textContent, /b.jpg/);
  console.log('Post-merge review UI passed.');
}
main().catch(error => {console.error(error); process.exitCode = 1;});
