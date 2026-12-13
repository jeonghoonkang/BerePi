const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const {AdaptiveConnectionMonitor} = require('./connection_monitor.js');

function setup(probe = async () => ({ok:true,model_ok:true,gpu_ok:true})) {
  let time=0, sequence=0;
  const timers=new Map(), snapshots=[];
  const monitor=new AdaptiveConnectionMonitor({probe,render:value => snapshots.push(value),now:() => time,
    setTimer:(fn,delay) => {timers.set(++sequence,{fn,at:time+delay}); return sequence;},
    clearTimer:id => timers.delete(id)});
  async function next() {
    const [id,timer]=[...timers].sort((a,b) => a[1].at-b[1].at)[0];
    timers.delete(id); time=timer.at; timer.fn();
    for(let i=0;i<15;i++) await Promise.resolve();
    return snapshots.at(-1);
  }
  return {monitor,timers,snapshots,next};
}

test('five consecutive successes double each interval: 5, 10, 20, 40 seconds', async () => {
  const h=setup(); h.monitor.configure('qwen',{kind:'prompt'});
  for(let check=1;check<=15;check++) {
    const status=await h.next();
    assert.equal(status.state,'green');
    assert.equal(status.interval,5000 * 2 ** Math.floor(check/5));
    assert.equal(status.streak,check%5);
  }
});
test('a failure immediately returns to 5 seconds and restarts the success streak', async () => {
  let healthy=true;
  const h=setup(async () => ({ok:healthy,model_ok:healthy,gpu_ok:healthy}));
  h.monitor.configure('qwen',{});
  for(let i=0;i<10;i++) await h.next();
  assert.equal(h.snapshots.at(-1).interval,20000);
  healthy=false;
  const red=await h.next();
  assert.equal(red.interval,5000); assert.equal(red.streak,0); assert.equal(red.state,'red');
  healthy=true;
  for(let i=0;i<4;i++) assert.equal((await h.next()).interval,5000);
  assert.equal((await h.next()).interval,10000);
});
test('timeouts mark red without overlapping an unfinished check', async () => {
  let calls=0;
  const h=setup((_spec,signal) => {calls++; return new Promise((_resolve,reject) => signal.addEventListener('abort',() => reject(new Error('aborted'))));});
  h.monitor.configure('slow',{});
  await h.next(); assert.equal(calls,1);
  const red=await h.next();
  assert.equal(calls,1); assert.equal(red.state,'red');
  assert.match(red.message,/시간 초과/); assert.equal(red.interval,5000);
});
test('server/model changes abort old requests and ignore late old responses', async () => {
  let resolveOld;
  const h=setup(spec => spec.model==='old' ? new Promise(resolve => {resolveOld=resolve;}) : Promise.resolve({ok:true,model_ok:true,gpu_ok:true,model:'new'}));
  h.monitor.configure('old',{model:'old'}); await h.next();
  h.monitor.configure('new',{model:'new'}); await h.next();
  resolveOld({ok:false,model_ok:false});
  for(let i=0;i<15;i++) await Promise.resolve();
  assert.equal(h.snapshots.at(-1).model,'new');
  assert.equal(h.monitor.interval,5000);
});
test('unchanged UI refreshes do not reset the schedule; manual checks do', async () => {
  const h=setup(); h.monitor.configure('qwen',{});
  for(let i=0;i<5;i++) await h.next();
  h.monitor.configure('qwen',{});
  assert.equal(h.monitor.interval,10000);
  h.monitor.refresh();
  assert.equal(h.monitor.interval,5000); assert.equal(h.monitor.streak,0);
  h.monitor.stop(); assert.equal(h.timers.size,0);
});
test('GPU unknown is not a green success and separate monitors keep separate streaks', async () => {
  const unknown=setup(async () => ({ok:false,model_ok:true,gpu_ok:null}));
  const good=setup();
  unknown.monitor.configure('ocr',{}); good.monitor.configure('flux',{});
  for(let i=0;i<10;i++) {await unknown.next(); await good.next();}
  assert.equal(unknown.monitor.interval,5000); assert.equal(good.monitor.interval,20000);
});

test('browser timers are called without binding the monitor as their receiver', () => {
  let scheduled=0, cleared=0;
  const context=vm.createContext({module:{exports:{}}, AbortController,
    setTimeout:function() {assert.equal(this?.key,undefined); scheduled++; return 1;},
    clearTimeout:function() {assert.equal(this?.key,undefined); cleared++;}
  });
  vm.runInContext(fs.readFileSync(require.resolve('./connection_monitor.js'),'utf8'),context);
  const BrowserMonitor=context.module.exports.AdaptiveConnectionMonitor;
  const monitor=new BrowserMonitor({probe:async () => ({ok:true}),render:() => {}});
  monitor.configure('browser',{});
  monitor.stop();
  assert.equal(scheduled,1); assert.equal(cleared,1);
});
