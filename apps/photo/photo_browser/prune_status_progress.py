"""Read-only status display: an independent heartbeat, without progress files."""
from datetime import datetime, timedelta
from pathlib import Path
import sys
import threading
import time

from prune_memory import memory_line, system_memory
from prune_progress import KST


class PruneStatusProgress:
    def __init__(self, plan, terminal, interval=5):
        self.plan, self.terminal, self.interval = str(Path(plan).expanduser().absolute()), terminal, interval
        if interval <= 0: raise ValueError('진행 표시 간격은 양수여야 합니다.')
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.started = time.monotonic()
        self.count_started = None
        self.memory_time = float('-inf')
        self.memory = {}
        self.failure = None
        self.state = dict(operation='db-prune-status', status='running', phase='계획 열기',
                          path=self.plan, log_file=self.plan, path_label='계획 파일',
                          cache_line='집계: SQLite 읽기 전용 · 배치 1,000개',
                          started_at=datetime.now(KST).isoformat(), processed=0, total=None)

    def __enter__(self):
        self.write()
        self.thread = threading.Thread(target=self._heartbeat, name='db-prune-status-progress', daemon=True)
        self.thread.start()
        return self

    def __call__(self, phase, count, path):
        with self.lock:
            if self.failure: raise OSError('상태 조회 진행 화면 출력 실패: ' + self.failure)
            if phase == 'status-plan-id':
                self.state['plan_id'] = path
            elif phase == 'status-total':
                self.state.update(total=count, processed=0, phase='결과 집계')
                self.count_started = time.monotonic()
            elif phase == 'status-records':
                self.state.update(processed=count, phase='결과 집계')
            else:
                self.state['phase'] = {'status-counting': '대상 수 집계 · 전체 수 확인 중',
                                       'status-metadata': '계획 정보 읽기',
                                       'status-complete': '조회 완료'}.get(phase, phase)

    def snapshot(self):
        with self.lock:
            now = time.monotonic()
            if now - self.memory_time >= 2:
                self.memory = system_memory(); self.memory_time = now
            state = dict(self.state)
            elapsed = max(0, now - self.started)
            total, processed = state['total'], state['processed']
            percent = min(100, processed * 100 / total) if total else 100 if total == 0 else None
            remaining = None
            if total is not None:
                if processed >= total:
                    remaining = 0
                elif processed and self.count_started is not None:
                    remaining = (total - processed) * (now - self.count_started) / processed
            state.update(current_time=datetime.now(KST).isoformat(), elapsed_minutes=elapsed / 60,
                         progress_percent=percent, estimated_remaining_seconds=remaining,
                         estimated_finish_at=(datetime.now(KST) + timedelta(seconds=remaining)).isoformat() if remaining is not None else None,
                         estimate_status='unknown_total' if total is None else 'collecting_samples', memory=self.memory)
            return state

    def write(self):
        state = self.snapshot()
        if self.terminal.render(state): return
        percent = '전체 수 확인 중' if state['progress_percent'] is None else f"{state['progress_percent']:.2f}%"
        print(f"DB prune 상태 조회 · {state['phase']} · {state['processed']:,}/{state['total'] if state['total'] is not None else '?'}"
              f" ({percent}) · 경과 {state['elapsed_minutes']:.2f}분 · {memory_line(state['memory'])}", file=sys.stderr, flush=True)

    def _heartbeat(self):
        while not self.stop.wait(self.interval):
            try: self.write()
            except Exception as exc:
                with self.lock: self.failure = str(exc)
                return

    def __exit__(self, kind, value, traceback):
        self.stop.set()
        self.thread.join(timeout=10)
        if self.thread.is_alive(): raise OSError('상태 조회 진행 화면 종료 대기 시간을 초과했습니다.')
        with self.lock:
            interrupted = kind is KeyboardInterrupt or (kind is SystemExit and value.code in {130, 143})
            self.state['status'] = 'interrupted' if interrupted else 'failed' if kind else 'completed'
        self.write()
