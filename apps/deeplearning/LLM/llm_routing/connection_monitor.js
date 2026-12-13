/* One independent adaptive schedule per selected tab/server/model. */
class AdaptiveConnectionMonitor {
  constructor({probe, render, now = Date.now, setTimer = (callback, delay) => setTimeout(callback, delay), clearTimer = timer => clearTimeout(timer)}) {
    Object.assign(this, {probe, render, now, setTimer, clearTimer});
    this.key = null;
    this.generation = 0;
    this.timer = null;
    this.controller = null;
  }
  configure(key, spec, force = false) {
    if (!force && key === this.key) return;
    this.stop();
    this.key = key;
    this.spec = spec;
    this.interval = 5000;
    this.streak = 0;
    this.render({state:'checking', interval:this.interval, streak:0});
    this.timer = this.setTimer(() => this.run(), 0);
  }
  refresh() { if (this.key !== null) this.configure(this.key, this.spec, true); }
  stop() {
    this.generation++;
    if (this.timer !== null) this.clearTimer(this.timer);
    this.timer = null;
    if (this.controller) this.controller.abort();
    this.controller = null;
  }
  async run() {
    const generation = this.generation;
    const started = this.now();
    const controller = new AbortController();
    this.controller = controller;
    const timeout = this.setTimer(() => controller.abort(), 5000);
    let data;
    try {
      data = await this.probe(this.spec, controller.signal);
    } catch (err) {
      data = {ok:false, model_ok:false, gpu_ok:null,
        message:controller.signal.aborted ? '연결 확인 시간 초과 (5초)' : String(err), gpu_message:'GPU 연결 미확인'};
    } finally {
      this.clearTimer(timeout);
    }
    if (generation !== this.generation) return; // stale server/model response
    this.controller = null;
    if (data.ok === true) {
      this.streak++;
      if (this.streak === 5) {
        this.interval = Math.min(this.interval * 2, 2147483647);
        this.streak = 0;
      }
    } else {
      this.interval = 5000;
      this.streak = 0;
    }
    const checkedAt = this.now();
    const nextAt = Math.max(checkedAt, started + this.interval);
    this.render({...data, state:data.ok ? 'green' : 'red', interval:this.interval, streak:this.streak,
      checked_at:checkedAt, next_at:nextAt});
    this.timer = this.setTimer(() => this.run(), Math.max(0, nextAt - this.now()));
  }
}
if (typeof module !== 'undefined') module.exports = {AdaptiveConnectionMonitor};
