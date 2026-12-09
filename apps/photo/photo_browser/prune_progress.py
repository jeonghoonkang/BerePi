"""Bounded automatic progress logs with an independent heartbeat."""
import json
import hashlib
import os
import sys
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

from db_locks import exclusive_file_lock
from prune_memory import system_memory
from prune_preparation import PreparationProgress, preparing, preparation_lines

FORMAT = 'photo-browser-db-prune-progress-v1'
KST = timezone(timedelta(hours=9), 'KST')


def plan_lines(state):
    cache = []
    if state.get('operation') == 'db-prune-plan' and 'prep_cache_reused_files' in state:
        cache.append(f"검증 캐시 재사용 {state['prep_cache_reused_files']:,}개 · 내용 재검증 {state.get('prep_cache_rechecked_files', 0):,}개")
    if 'current_json_files' not in state:
        return cache
    label = '최초(재집계)' if state['initial_count_reconstructed'] else '최초'
    return cache + [
        f"{label} {state['initial_json_files']:,} · 현재 전체 {state['current_json_files']:,} · 이전 완료 {state['previous_json_files']:,}",
        f"누적 완료 {state['cumulative_json_files']:,} ({state['overall_percent']:.2f}%) · 남은 {state['remaining_json_files']:,}개",
    ]


def apply_lines(state):
    if 'apply_run_files' not in state: return []
    from db_audit import human_bytes
    previous = state.get('apply_previous_processed_files', 0)
    current = state.get('processed', 0)
    cumulative = state.get('apply_cumulative_processed_files', previous + current)
    lines = []
    if state.get('apply_resuming'):
        last = state.get('apply_previous_run_files')
        detail = f'직전 실행 처리 {last:,}개 · ' if last is not None else ''
        lines.append(f"이전 실행 재개 · {detail}중단 시 미확정 {state.get('apply_previous_inflight_files', 0):,}개 (재확인)")
    lines.append(f"현재까지 처리 {cumulative:,}개 · 이전 실행까지 {previous:,}개 + 이번 실행 {current:,}개")
    lines.append(f"이번 삭제 대상 {state['apply_run_files']:,}개 · 예상 용량 {human_bytes(state.get('apply_run_bytes', 0))}")
    if state.get('apply_scope_files') != state['apply_run_files']:
        lines.append(f"전체 삭제 대기 {state['apply_scope_files']:,}개 · 용량 {human_bytes(state.get('apply_scope_bytes', 0))}")
    if state.get('apply_finalizing'):
        total = state.get('apply_summary_total')
        processed = state.get('apply_summary_processed', 0)
        percent = (f'{processed * 100 / total:.2f}%' if total else '100.00%' if total == 0 else '전체 수 확인 중')
        lines.append(f"최종 집계 {processed:,}/{total if total is not None else '?'}개 ({percent})")
    return lines


def apply_timing_line(state):
    if state.get('operation') != 'db-prune-apply': return None
    if preparing(state):
        total, remaining = state.get('prep_estimated_total_seconds'), state.get('prep_remaining_seconds')
        elapsed = state.get('prep_elapsed_seconds', state.get('elapsed_seconds', 0))
        if total is None or remaining is None:
            return f'사전 검증 경과 {elapsed / 60:.2f}분 · 남은 시간 계산 중 (목록·속도 표본 확인)'
        return f'사전 검증 예상 소요 {total / 60:.2f}분 · 남은 {remaining / 60:.2f}분'
    total, remaining = state.get('estimated_total_seconds'), state.get('estimated_remaining_seconds')
    if total is None or remaining is None: return '전체 예상 소요·남은 시간: 계산 대기 (준비 또는 속도 표본 확인 중)'
    return f"전체 예상 소요 {total / 60:.2f}분 · 남은 {remaining / 60:.2f}분"


class PruneProgress:
    def __init__(self, db, plan, operation, interval=5, log_path=None, files=5, max_bytes=1024 * 1024, terminal=None):
        self.db = Path(db).expanduser().resolve()
        self.plan = Path(plan).expanduser().resolve()
        prefix = 'photo-db-prune-count-' if operation == 'db-prune-count' else 'photo-db-prune-'
        name = prefix + hashlib.sha256(str(self.db).encode()).hexdigest()[:12] + '.progress.log'
        self.path = Path(log_path).expanduser().absolute() if log_path else self.plan.parent / name
        if files not in {1, 5} or interval <= 0 or max_bytes < 4096:
            raise ValueError('진행 로그는 1개 또는 5개, 출력 간격은 양수여야 합니다.')
        if self.path.is_symlink():
            raise ValueError('진행 로그 경로는 심볼릭 링크일 수 없습니다.')
        self.path = self.path.resolve()
        roots = [self.db]
        config_path = self.db / 'config.json'
        if config_path.is_file():
            config = json.loads(config_path.read_text(encoding='utf-8'))
            if config.get('managed_root'):
                roots.append(Path(config['managed_root']).expanduser().resolve())
            roots.extend(Path(s['root']).expanduser().resolve() for s in config.get('sources', []) if s.get('protocol', 'file') == 'file')
        family = {self.path, Path(str(self.path) + '.lock'), Path(str(self.path) + '.tmp'), *(Path(f'{self.path}.{i}') for i in range(1, 5))}
        reserved = {self.plan, *(Path(str(self.plan) + suffix) for suffix in ('-journal', '-wal', '-shm'))}
        if family & reserved or any(path == root or path.is_relative_to(root) for path in family for root in roots):
            raise ValueError('진행 로그는 DB·원본·관리 디렉토리 밖에, SQLite 계획과 다른 파일로 지정하세요.')
        self.files, self.max_bytes, self.interval = files, max_bytes, interval
        self.terminal = terminal
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.failure = None
        self.started = time.monotonic()
        self.preparation = PreparationProgress(self.started) if operation in {'db-prune-apply', 'db-prune-refresh'} else None
        self.state = {'format': FORMAT, 'operation': operation, 'status': 'running',
                      'started_at': datetime.now(KST).isoformat(), 'phase': 'starting',
                      'path': str(self.db), 'phase_count': 0, 'processed': 0, 'total': None,
                      'scope': 'current_invocation', 'db': str(self.db), 'plan': str(self.plan), 'log_file': str(self.path)}
        self.samples = deque(maxlen=100)
        self.summary_samples = deque(maxlen=100)
        self.summary_started = None
        self.memory_provider = None
        self.baseline_memory = {}
        self.baseline_sampled_at = float('-inf')

    def _check_owned(self, path):
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f'진행 로그가 일반 파일이 아닙니다: {path}')
        if path.exists() and path.stat().st_size:
            with path.open('rb') as stream:
                try:
                    first = json.loads(stream.readline(65536))
                except (ValueError, UnicodeError):
                    raise ValueError(f'다른 파일을 진행 로그로 덮어쓸 수 없습니다: {path}')
            if not isinstance(first, dict) or first.get('format') != FORMAT:
                raise ValueError(f'다른 파일을 진행 로그로 덮어쓸 수 없습니다: {path}')

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file_lock = exclusive_file_lock(Path(str(self.path) + '.lock'))
        try:
            self.file_lock.__enter__()
        except ValueError as exc:
            raise ValueError('같은 진행 로그를 다른 작업이 사용 중입니다. --progress-log 경로를 바꾸세요.') from exc
        try:
            for path in [self.path, Path(str(self.path) + '.tmp'), *(Path(f'{self.path}.{i}') for i in range(1, 5))]:
                self._check_owned(path)
            if self.files == 1:
                for i in range(1, 5):
                    Path(f'{self.path}.{i}').unlink(missing_ok=True)
            self.write()
            print(f'DB prune 진행 로그: {self.path} · 최대 {self.files}개 파일', file=sys.stderr, flush=True)
            self.thread = threading.Thread(target=self._heartbeat, name='db-prune-progress', daemon=True)
            self.thread.start()
        except BaseException:
            self.file_lock.__exit__(*sys.exc_info())
            raise
        return self

    def __call__(self, phase, count, path):
        with self.lock:
            if self.failure:
                raise OSError(f'필수 진행 로그 저장 실패: {self.failure}')
            self.state.update(phase=phase, phase_count=count, path=str(path)[-4096:])
            if phase == 'prep-cache-reused': self.state['prep_cache_reused_files'] = count
            if phase == 'prep-cache-rechecked': self.state['prep_cache_rechecked_files'] = count
            if phase == 'prep-cache-path': self.state['prep_cache_file'] = str(path)
            if self.preparation is not None:
                self.preparation.update(phase, count, time.monotonic(), str(path))
            apply_fields = {'apply-scope-total': 'apply_scope_files', 'apply-scope-bytes': 'apply_scope_bytes',
                            'apply-run-total': 'apply_run_files', 'apply-run-bytes': 'apply_run_bytes',
                            'apply-previous-total': 'apply_previous_processed_files',
                            'apply-previous-inflight': 'apply_previous_inflight_files',
                            'apply-previous-run': 'apply_previous_run_files'}
            if phase in apply_fields: self.state[apply_fields[phase]] = count
            if phase == 'apply-resuming': self.state['apply_resuming'] = bool(count)
            if phase in {'apply-finalize-scan', 'apply-finalize-history'}:
                self.state.update(apply_finalize_baseline_seconds=count / 1000,
                                  apply_finalize_baseline_source='prior_summary' if phase.endswith('history') else 'sql_scan_x2')
            if phase in {'plan-total', 'refresh-copy-total'} and self.state['operation'] == 'db-prune-refresh': self.state['refresh_ready'] = True
            if phase == 'refresh-previous': self.state['refresh_previous_files'] = count
            if phase == 'delete-total': self.state['apply_ready'] = True
            if phase == 'apply-summary-start':
                self.state.update(apply_finalizing=True, apply_summary_processed=0, apply_summary_total=None)
                self.summary_started = time.monotonic()
                self.summary_samples.clear()
            elif phase == 'apply-summary-total':
                self.state['apply_summary_total'] = count
                self.summary_samples.append((0, time.monotonic()))
            elif phase in {'apply-summary-records', 'apply-summary-complete'}:
                self.state['apply_summary_processed'] = count
                if phase == 'apply-summary-records': self.summary_samples.append((count, time.monotonic()))

            if phase in {'plan-initial', 'plan-reconstructed'}:
                self.state.update(initial_json_files=count, initial_count_reconstructed=phase == 'plan-reconstructed')
            elif phase == 'plan-previous':
                self.state['previous_json_files'] = count
            elif phase == 'plan-scope':
                self.state['current_json_files'] = count
            elif phase in {'plan-total', 'delete-total', 'count-total', 'refresh-copy-total'}:
                self.state.update(total=count, processed=0)
                self.samples.clear()
                self.samples.append((0, time.monotonic()))
            elif phase in {'plan', 'delete', 'plan-check', 'delete-check', 'count', 'refresh-copy'}:
                self.state['processed'] = count
                if phase in {'plan', 'delete', 'count', 'refresh-copy'}:
                    self.samples.append((count, time.monotonic()))

    def set_memory_provider(self, provider):
        self.memory_provider = provider

    def snapshot(self):
        current = time.monotonic()
        with self.lock:
            result = dict(self.state)
            samples = list(self.samples)
            summary_samples = list(self.summary_samples)
            summary_started = self.summary_started
            if self.preparation is not None:
                result.update(self.preparation.snapshot(current, KST))
        elapsed = max(0, current - self.started)
        result.update(current_time=datetime.now(KST).isoformat(), elapsed_seconds=round(elapsed, 2), elapsed_minutes=round(elapsed / 60, 2),
                      progress_percent=None, estimated_remaining_seconds=None, estimated_finish_at=None,
                      estimated_total_seconds=None, estimate_status='unknown_total')
        total, processed = result['total'], result['processed']
        if 'apply_previous_processed_files' in result:
            result['apply_cumulative_processed_files'] = result['apply_previous_processed_files'] + processed
            result['apply_remaining_scope_files'] = max(0, result.get('apply_scope_files', 0) - processed)
        if 'current_json_files' in result:
            scope = result['current_json_files']
            completed = result['previous_json_files'] + processed
            result.update(cumulative_json_files=completed, remaining_json_files=max(0, scope - completed),
                          overall_percent=round(min(100, completed * 100 / scope), 2) if scope else 100)
        if total is not None:
            result['progress_percent'] = round(min(100, processed * 100 / total), 2) if total else 100
            result['estimate_status'] = 'collecting_samples'
            if processed >= total:
                result.update(estimated_remaining_seconds=0, estimated_finish_at=result['current_time'],
                              estimated_total_seconds=round(elapsed, 2), estimate_status='phase_complete')
            elif len(samples) >= min(10, total) + 1 and samples[-1][0] > samples[0][0]:
                average = (samples[-1][1] - samples[0][1]) / (samples[-1][0] - samples[0][0])
                idle = max(0, current - samples[-1][1])
                if idle > max(30, average * 3):
                    result['estimate_status'] = 'long_running_step'
                else:
                    remaining = max(1, (total - processed) * average - idle)
                    result.update(estimated_remaining_seconds=round(remaining, 2),
                                  estimated_finish_at=(datetime.now(KST) + timedelta(seconds=remaining)).isoformat(),
                                  estimated_total_seconds=round(elapsed + remaining, 2), estimate_status='estimated_current_phase')
        if result['phase'] == 'summary' and result['status'] == 'running':
            result.update(estimated_remaining_seconds=None, estimated_finish_at=None,
                          estimated_total_seconds=None, estimate_status='finalizing')
        if result['operation'] == 'db-prune-apply':
            self._apply_eta(result, summary_samples, summary_started, current, elapsed)
        if result['status'] in {'failed', 'interrupted'} or (result['status'] != 'running' and (total is None or processed < total)):
            result.update(estimated_remaining_seconds=None, estimated_finish_at=None,
                          estimated_total_seconds=None, estimate_status='stopped')
        if self.preparation is not None and result['status'] != 'running' and not result.get('prep_completed'):
            result.update(prep_remaining_seconds=None, prep_estimated_finish_at=None, prep_estimated_total_seconds=None)
        if self.memory_provider is not None:
            result['memory'] = self.memory_provider()
        else:
            # Show RSS before cache initialization, including server-stop waits.
            if current - self.baseline_sampled_at >= 2:
                self.baseline_memory = system_memory()
                self.baseline_sampled_at = current
            result['memory'] = dict(self.baseline_memory)
        result['estimated_total_minutes'] = round(result['estimated_total_seconds'] / 60, 2) if result['estimated_total_seconds'] is not None else None
        return result

    def _apply_eta(self, result, samples, started, current, elapsed):
        result['apply_stage'] = ('최종 결과 집계' if result.get('apply_finalizing') else
                                 '파일 검증·삭제' if result.get('apply_ready') else '사전 점검·현재 DB 검증')
        if result['status'] != 'running': return
        remaining = result['estimated_remaining_seconds']
        basis = 'recent_file_rate_plus_' + result.get('apply_finalize_baseline_source', 'unknown_summary')
        if not result.get('apply_ready'):
            remaining = None
            basis = 'preparing_apply'
        elif result.get('apply_finalizing'):
            total, processed = result.get('apply_summary_total'), result.get('apply_summary_processed', 0)
            baseline = result.get('apply_finalize_baseline_seconds')
            if total is not None and processed >= total:
                remaining = 0
            elif len(samples) >= 2 and samples[-1][0] > samples[0][0]:
                average = (samples[-1][1] - samples[0][1]) / (samples[-1][0] - samples[0][0])
                idle = max(0, current - samples[-1][1])
                remaining = max(1, (total - processed) * average - idle) if idle <= max(30, average * 3) else None
                basis = 'summary_stream_rate'
            elif baseline is not None and started is not None and current - started <= baseline * 2:
                remaining = max(1, baseline - (current - started))
                basis = 'summary_baseline'
            else:
                remaining = None
                basis = 'summary_collecting_samples'
        elif remaining is not None:
            baseline = result.get('apply_finalize_baseline_seconds')
            remaining = remaining + baseline if baseline is not None else None
        result.update(estimated_remaining_seconds=round(remaining, 2) if remaining is not None else None,
                      estimated_finish_at=(datetime.now(KST) + timedelta(seconds=remaining)).isoformat() if remaining is not None else None,
                      estimated_total_seconds=round(elapsed + remaining, 2) if remaining is not None else None,
                      estimate_status=basis)

    def write(self):
        result = self.snapshot()
        payload = (json.dumps(result, ensure_ascii=False) + '\n').encode('utf-8', errors='backslashreplace')
        if self.files == 1:
            temporary = Path(str(self.path) + '.tmp')
            try:
                with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'wb') as stream:
                    stream.write(payload); stream.flush()
                os.replace(temporary, self.path)
            finally:
                temporary.unlink(missing_ok=True)
        else:
            if self.path.exists() and self.path.stat().st_size + len(payload) > self.max_bytes:
                Path(f'{self.path}.4').unlink(missing_ok=True)
                for i in range(3, 0, -1):
                    old = Path(f'{self.path}.{i}')
                    if old.exists():
                        os.replace(old, Path(f'{self.path}.{i + 1}'))
                os.replace(self.path, Path(f'{self.path}.1'))
            with os.fdopen(os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), 'ab') as stream:
                stream.write(payload); stream.flush()
        if self.terminal is not None and self.terminal.render(result):
            return result
        pct = ('미확정' if result['progress_percent'] is None else f"{result['progress_percent']:.2f}%")
        eta = result['estimated_finish_at'] or f"계산 대기({result['estimate_status']})"
        if preparing(result): eta = result.get('prep_estimated_finish_at') or '사전 검증 목록·속도 확인 중'
        from prune_memory import memory_line
        memory = ' · ' + memory_line(result['memory']) if 'memory' in result else ''
        overall = ''.join(' · ' + line for line in plan_lines(result) + preparation_lines(result) + apply_lines(result))
        timing = apply_timing_line(result)
        if timing: overall += ' · ' + timing
        counter = f"처리 {result['processed']:,}/{result['total'] if result['total'] is not None else '?'} ({pct})"
        prefix = f"{result['processed']:,}"
        if preparing(result):
            from prune_preparation import preparation_header
            counter = preparation_header(result)
            prefix = '사전 검증'
        eta_label = '사전 검증 종료 예상' if preparing(result) else '종료 예상'
        print(f"{prefix} · [{result['current_time']}] {result['status']} · 시작 {result['started_at']} · {result['phase']}: {result['phase_count']:,}"
              f" · {counter}{overall}"
              f" · 경과 {result['elapsed_minutes']:.2f}분 · {eta_label} {eta} · {result['path']}{memory}", file=sys.stderr, flush=True)
        return result

    def _heartbeat(self):
        while not self.stop.wait(self.interval):
            try:
                self.write()
            except Exception as exc:
                with self.lock:
                    self.failure = str(exc)
                print(f'필수 진행 로그 저장 실패: {exc}', file=sys.stderr, flush=True)
                return

    def finish(self, status, result=None):
        with self.lock:
            self.state['status'] = status
            if result is not None:
                self.state['result_summary'] = {key: result[key] for key in
                    ('counts', 'reasons', 'reason_labels', 'total_json_files', 'remaining_json_files', 'deletion',
                     'last_plan_slice', 'last_apply_slice', 'slice_discovery_complete') if key in result}

    def __exit__(self, kind, value, traceback):
        self.stop.set()
        self.thread.join(timeout=10)
        try:
            if self.thread.is_alive():
                raise OSError('진행 로그 I/O가 지연되어 종료 확인에 실패했습니다.')
            if kind:
                with self.lock:
                    interrupted = kind is KeyboardInterrupt or (kind is SystemExit and value.code in {130, 143})
                    self.state.update(status='interrupted' if interrupted else 'failed', error=str(value)[-4096:])
                    diagnostics = getattr(value, 'reference_diagnostics', None)
                    if diagnostics is not None:
                        self.state['reference_diagnostics'] = diagnostics
            with self.lock:
                if not kind and self.state['status'] == 'running':
                    self.state['status'] = 'completed'
                self.state['finished_at'] = datetime.now(KST).isoformat()
                failure = self.failure
            if failure:
                raise OSError(f'필수 진행 로그 저장 실패: {failure}')
            self.final_state = self.write()
        finally:
            self.file_lock.__exit__(kind, value, traceback)
