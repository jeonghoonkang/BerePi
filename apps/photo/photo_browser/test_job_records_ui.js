const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

async function main() {
  let monotonic = 200;
  const scope = {window: {}, performance: {now: () => monotonic}, document: {createElement(tag) {
    return {tag, children: [], style: {}, textContent: '', append(...nodes) { this.children.push(...nodes); }, setAttribute() {}};
  }}};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, 'static/job_records.js'), 'utf8'), scope);
  const {formatTime, timingText, createArchiveControls, mergeEstimateText} = scope.window.photoBrowserJobRecords;
  assert.match(mergeEstimateText({merge_elapsed_seconds: 123, eta_ready: false, eta_sample_files: 50,
    eta_sample_target: 100}), /50\/100개 측정/);
  const estimated = mergeEstimateText({merge_elapsed_seconds: 123, eta_ready: true, eta_sample_files: 100,
    eta_sample_target: 100, eta_sample_seconds: 120, estimated_remaining_seconds: 600,
    estimated_total_seconds: 723, estimated_finish_at: '2026-11-10T00:10:00Z'});
  assert.match(estimated, /2분 3초 \(2.05분\)/);
  assert.match(estimated, /예상 남은 시간: 10분 0초/);
  assert.match(estimated, /최근 100개 복사·검증/);
  assert.match(estimated, /KST/);
  const job = {job_id: 'scanjob', kind: 'scan', status: 'completed',
    started_at: '2026-11-02T00:00:00Z', finished_at: '2026-11-02T01:02:03Z'};
  const text = timingText(job, Date.now());
  assert.ok(text.includes(`시작 시각: ${formatTime(job.started_at)}`));
  assert.ok(text.includes(`완료 시각: ${formatTime(job.finished_at)}`));
  assert.match(text, /소요 시간: 01시간 02분 03초/);
  const clock = scope.window.photoBrowserJobRecords.serverClock('2026-11-02T00:01:00Z');
  const running = {...job, status:'running', finished_at:undefined};
  assert.match(timingText(running, clock()), /경과 시간: 00시간 01분 00초/);
  monotonic += 2000;
  assert.match(timingText(running, clock()), /경과 시간: 00시간 01분 02초/);
  assert.equal(timingText(job, clock()), text);
  assert.match(timingText({...job, status:'stopped'}, clock()), /소요 시간: 01시간 02분 03초/);
  assert.match(formatTime(job.finished_at), /KST/);
  assert.equal(formatTime(undefined), '기록 없음');
  assert.match(timingText({...job, status: 'running'}, Date.parse('2026-11-02T00:10:00Z')), /00시간 10분 00초/);
  assert.match(timingText({...job, status: 'queued', started_at: undefined}, Date.now()), /시작 시각: 대기 중/);
  assert.doesNotMatch(timingText({...job, kind: 'merge', status: 'queued', merge_started_at: job.started_at}, Date.now()), /경과 시간/);
  assert.match(timingText({status: 'failed'}, Date.now()), /종료 시각: 기록 없음/);
  const skew = {...running, started_at:'2030-01-01T00:00:00Z', server_time:'2026-01-01T00:00:00Z',
    run_id:10, elapsed_ms:4000};
  assert.match(timingText(skew, Date.parse(skew.server_time)+2000), /검색 #10.*경과 시간: 00시간 00분 06초/);
  assert.match(timingText({...skew, status:'completed', result_version:3, clock_warning:'시각 확인',
    finished_at:skew.server_time}, 0), /결과 v3.*소요 시간: 00시간 00분 04초.*시각 확인/);
  const resumed = timingText({...job, kind: 'merge', merge_started_at: '2026-11-01T00:00:00Z'}, Date.now());
  assert.match(resumed, /최초 병합 시작/);
  assert.match(resumed, /1일 01시간 02분 03초/);

  let calls = 0, resolveSave;
  const archive = createArchiveControls(async (url, method) => {
    calls++;
    assert.equal(url, 'api/jobs/scanjob/archive');
    assert.equal(method, 'POST');
    return new Promise(resolve => { resolveSave = resolve; });
  });
  archive.update(job);
  const [button, message] = archive.root.children;
  const saving = button.onclick();
  assert.equal(button.disabled, true);
  await button.onclick();
  assert.equal(calls, 1);
  resolveSave({path: '/data/db/job-archives/scanjob.txt'});
  await saving;
  assert.equal(button.disabled, false);
  assert.match(message.textContent, /TXT 보관 경로 \(서버\):/);
  assert.ok(message.textContent.includes('/data/db/job-archives/scanjob.txt'));
  archive.update({...job, status: 'running'});
  assert.equal(button.disabled, true);
  await button.onclick();
  assert.equal(calls, 1);

  const restored = createArchiveControls(async () => { throw new Error('disk full'); });
  restored.update({...job, archive: {path: '/data/db/job-archives/scanjob.txt'}});
  const [retry, saved] = restored.root.children;
  assert.ok(saved.textContent.includes('/data/db/job-archives/scanjob.txt'));
  await retry.onclick();
  assert.match(saved.textContent, /보관 실패: disk full/);
  assert.ok(saved.textContent.includes('/data/db/job-archives/scanjob.txt'));
  assert.equal(retry.disabled, false);
  console.log('Job records UI: KST timestamps, durations, TXT paths, retries and active-job protection passed.');
}
main().catch(error => { console.error(error); process.exitCode = 1; });
