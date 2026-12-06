"""Byte-weighted preparation progress, separate from deletion counters."""
from collections import deque
from datetime import datetime, timedelta

from db_audit import human_bytes


class PreparationProgress:
    def __init__(self, started):
        self.started = started
        self.finished = None
        self.finished_at = None
        self.step = 1
        self.label = '계획·삭제 대상 확인'
        self.discovered = self.files = self.items = self.work = 0
        self.total_files = self.total_bytes = None
        self.capacity = {}
        self.samples = deque(maxlen=100)

    def _stage(self, step, label, now):
        if self.step != step:
            self.samples.clear()
            self.samples.append((self.work, now))
        self.step, self.label = step, label

    def update(self, phase, count, now, path=None):
        if self.finished is not None: return
        fields = {'prep-cache-reused': 'prep_cache_reused_files', 'prep-cache-rechecked': 'prep_cache_rechecked_files',
                  'prep-total-allocated': 'prep_allocated_bytes', 'prep-duplicates-files': 'prep_duplicates_files',
                  'prep-duplicates-bytes': 'prep_duplicates_bytes', 'prep-duplicates-allocated': 'prep_duplicates_allocated_bytes',
                  'prep-file-bytes': 'prep_current_file_bytes'}
        if phase in fields:
            self.capacity[fields[phase]] = count
            if phase == 'prep-file-bytes': self.capacity['prep_current_file'] = path
        elif phase == 'prep-allocation-estimated': self.capacity['prep_allocation_estimated'] = bool(count)
        if phase == 'prep-cache-rebuild':
            self.discovered = self.files = self.items = self.work = 0
            self.total_files = self.total_bytes = None
            self.capacity.clear(); self.samples.clear()
            self._stage(1, '캐시 오류 · 전체 재검증 준비', now)
        elif phase == 'prep-discovery': self._stage(2, '검증 목록 수집', now)
        elif phase == 'discovering-references': self.discovered = count
        elif phase == 'prep-total-files': self.total_files = count
        elif phase == 'prep-total-bytes':
            self.total_bytes = count
            self.samples.clear(); self.samples.append((0, now))
        elif phase == 'prep-reference-start': self._stage(3, '참조 기록 검증', now)
        elif phase == 'prep-current-start': self._stage(4, '현재 DB 검증·인덱스 구성', now)
        elif phase == 'prep-work':
            self.work = max(self.work, min(count, self.total_bytes) if self.total_bytes is not None else count)
            if not self.samples or self.work > self.samples[-1][0]: self.samples.append((self.work, now))
        elif phase == 'prep-files': self.files = count
        elif phase == 'current': self.items = count
        elif phase == 'prep-complete':
            self.files = count
            self.finished = now
            self.work = self.total_bytes or 0
            self.finished_at = datetime.now().astimezone().isoformat()
            self.label = '사전 검증 완료'

    def snapshot(self, now, timezone):
        elapsed = max(0, (self.finished if self.finished is not None else now) - self.started)
        percent = None
        remaining = None
        basis = 'inventory' if self.total_bytes is None else 'collecting_samples'
        if self.finished is not None:
            percent, remaining, basis = 100, 0, 'complete'
        elif self.total_bytes:
            percent = min(99.99, self.work * 100 / self.total_bytes)
            if len(self.samples) >= 2 and self.samples[-1][0] > self.samples[0][0]:
                units = self.samples[-1][0] - self.samples[0][0]
                duration = self.samples[-1][1] - self.samples[0][1]
                idle = max(0, now - self.samples[-1][1])
                # Long parsing/I/O pauses invalidate a stale extrapolation.
                interval = self.samples[-1][1] - self.samples[-2][1]
                if duration > 0 and idle <= max(30, interval * 3):
                    remaining = max(1, (self.total_bytes - self.work) * duration / units - idle)
                    basis = 'recent_byte_work_rate'
                else: basis = 'long_running_step'
        return dict(self.capacity, prep_step=self.step, prep_steps=4, prep_label=self.label,
                    prep_discovered_paths=self.discovered, prep_processed_files=self.files,
                    prep_total_files=self.total_files, prep_processed_bytes=self.work, prep_total_bytes=self.total_bytes,
                    prep_items_processed=self.items, prep_percent=percent, prep_completed=self.finished is not None,
                    prep_elapsed_seconds=round(elapsed, 2), prep_estimate_status=basis,
                    prep_remaining_seconds=round(remaining, 2) if remaining is not None else None,
                    prep_estimated_total_seconds=round(elapsed + remaining, 2) if remaining is not None else None,
                    prep_estimated_finish_at=datetime.fromisoformat(self.finished_at).astimezone(timezone).isoformat() if self.finished is not None else
                        (datetime.now(timezone) + timedelta(seconds=remaining)).isoformat() if remaining is not None else None)


def preparing(state):
    return ((state.get('operation') == 'db-prune-apply' and not state.get('apply_ready')) or
            (state.get('operation') == 'db-prune-refresh' and not state.get('refresh_ready')))


def preparation_lines(state):
    if state.get('operation') not in {'db-prune-apply', 'db-prune-refresh'} or 'prep_step' not in state: return []
    if not preparing(state):
        if not state.get('prep_completed'): return []
        disk = state.get('prep_allocated_bytes')
        suffix = ' · 디스크 ' + ('~' if state.get('prep_allocation_estimated') else '') + human_bytes(disk) if disk is not None else ''
        if 'prep_cache_reused_files' in state:
            suffix += f" · 캐시 {state['prep_cache_reused_files']:,} / 재검증 {state.get('prep_cache_rechecked_files', 0):,}개"
        return [f"사전 검증 완료 · 소요 {state['prep_elapsed_seconds'] / 60:.2f}분 · 파일 {state['prep_processed_files']:,}개{suffix}"]
    total = state.get('prep_total_files')
    if total is None: return [f"검증 목록 확인 경로 {state['prep_discovered_paths']:,}개 · 경과 {state['prep_elapsed_seconds'] / 60:.2f}분"]
    lines = [f"사전 검증 파일 {state['prep_processed_files']:,}/{total:,}개 · 현재 DB 항목 {state['prep_items_processed']:,}개"]
    if 'prep_cache_reused_files' in state:
        lines.append(f"검증 캐시 재사용 {state['prep_cache_reused_files']:,}개 · 내용 재검증 {state.get('prep_cache_rechecked_files', 0):,}개")
    disk = state.get('prep_allocated_bytes')
    if disk is not None:
        prefix = '~' if state.get('prep_allocation_estimated') else ''
        lines.append(f"사전 검증 용량: 논리 {human_bytes(state['prep_total_bytes'])} · 디스크 {prefix}{human_bytes(disk)}")
        duplicates = state.get('prep_duplicates_allocated_bytes')
        details = []
        if duplicates is not None: details.append(f"duplicates JSON 디스크 {prefix}{human_bytes(duplicates)}")
        if state.get('prep_current_file_bytes') is not None:
            details.append('현재 파일 ' + human_bytes(state['prep_current_file_bytes']))
        if details: lines.append(' · '.join(details))
    return lines


def preparation_header(state):
    if state.get('prep_total_bytes') is None:
        return f"단계: 사전 검증 {state.get('prep_step', 1)}/4 · {state.get('prep_label', '계획 확인')} · 작업량 집계 중"
    percent = state.get('prep_percent')
    return (f"단계: 사전 검증 {state['prep_step']}/4 · {state['prep_label']} · 작업량 "
            f"{human_bytes(state['prep_processed_bytes'])}/{human_bytes(state['prep_total_bytes'])}"
            f" ({percent:.2f}%)" if percent is not None else f"단계: 사전 검증 {state['prep_step']}/4 · {state['prep_label']} · 속도 측정 중")
