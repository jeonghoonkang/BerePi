import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from prune_capacity import deletion_summary
from prune_progress import PruneProgress, apply_lines
from prune_terminal import PruneTerminal


class TTY(io.StringIO):
    def isatty(self): return True


class ApplyEstimateTests(unittest.TestCase):
    def test_capacity_excludes_preserved_and_already_missing_json(self):
        value = deletion_summary({'pending': {'files': 3, 'bytes': 300}, 'deleting': {'files': 2, 'bytes': 200},
                                  'kept': {'files': 20, 'bytes': 20000}, 'deleted': {'files': 1, 'bytes': 100},
                                  'already_missing': {'files': 9, 'bytes': 900}})
        self.assertEqual(value['pending_files'], 5)
        self.assertEqual(value['pending_bytes'], 500)
        self.assertEqual(value['deleted_bytes'], 100)
        self.assertEqual(deletion_summary({})['pending_bytes'], 0)

    def test_whole_run_eta_includes_preparation_and_finalization_then_refines(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); db = root / 'db'; db.mkdir()
            monitor = PruneProgress(db, root / 'plan.sqlite', 'db-prune-apply')
            monitor.started = 0
            monitor.memory_provider = lambda: {}
            with patch('prune_progress.time.monotonic', return_value=0):
                monitor('apply-run-total', 100, 'plan')
                monitor('apply-run-bytes', 1024 * 1024, 'plan')
                monitor('apply-scope-total', 100, 'plan')
                monitor('apply-finalize-scan', 10000, 'plan')
                self.assertIsNone(monitor.snapshot()['estimated_finish_at'])
            with patch('prune_progress.time.monotonic', return_value=20):
                monitor('delete-total', 100, 'plan')
            for i in range(1, 11):
                with patch('prune_progress.time.monotonic', return_value=20 + i): monitor('delete', i, 'file')
            with patch('prune_progress.time.monotonic', return_value=30):
                state = monitor.snapshot()
            self.assertEqual(state['estimated_remaining_seconds'], 100)  # 90 files + 10s finalization.
            self.assertEqual(state['estimated_total_seconds'], 130)  # Also includes preparation.
            self.assertEqual(state['apply_stage'], '파일 검증·삭제')
            with patch('prune_progress.time.monotonic', return_value=120):
                monitor('delete', 100, 'file')
                monitor('apply-summary-start', 0, 'plan')
                monitor('apply-summary-total', 1000, 'plan')
            with patch('prune_progress.time.monotonic', return_value=122):
                monitor('apply-summary-records', 100, 'plan')
                state = monitor.snapshot()
            self.assertEqual(state['estimated_remaining_seconds'], 18)
            self.assertEqual(state['estimated_total_seconds'], 140)
            self.assertEqual(state['apply_stage'], '최종 결과 집계')
            with patch('prune_progress.time.monotonic', return_value=200):
                self.assertIsNone(monitor.snapshot()['estimated_finish_at'])  # Stalled I/O invalidates ETA.
            with patch('prune_progress.time.monotonic', return_value=220):
                monitor('apply-summary-records', 1000, 'plan')
                monitor('apply-summary-complete', 1000, 'plan')
                monitor.finish('completed')
                self.assertEqual(monitor.snapshot()['estimated_remaining_seconds'], 0)

    def test_cumulative_and_resume_counts_appear_immediately_above_targets(self):
        state = dict(apply_run_files=10, apply_run_bytes=1024, apply_scope_files=10,
                     apply_previous_processed_files=20, processed=3, apply_resuming=True,
                     apply_previous_run_files=5, apply_previous_inflight_files=2)
        lines = apply_lines(state)
        self.assertIn('직전 실행 처리 5개', lines[0])
        self.assertIn('미확정 2개', lines[0])
        self.assertIn('현재까지 처리 23개', lines[1])
        self.assertIn('이전 실행까지 20개 + 이번 실행 3개', lines[1])
        self.assertTrue(lines[2].startswith('이번 삭제 대상 10개'))

    def test_pretty_display_includes_capacity_and_whole_run_timing(self):
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        state = dict(operation='db-prune-apply', apply_ready=True, status='running', started_at=now, current_time=now,
                     log_file='/tmp/progress.log', elapsed_minutes=1, phase='delete', path='media/a.json',
                     processed=10, total=100, progress_percent=10, estimated_finish_at=now,
                     estimated_remaining_seconds=90, estimated_total_seconds=150, estimate_status='estimated',
                     apply_scope_files=100, apply_run_files=100, apply_run_bytes=1024 * 1024,
                     apply_stage='파일 검증·삭제')
        out, err = TTY(), TTY()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), patch.dict(os.environ, {'TERM': 'xterm'}), \
                patch.object(PruneTerminal, '_enable_ansi', return_value=True), \
                patch('prune_terminal.shutil.get_terminal_size', return_value=os.terminal_size((140, 30))):
            with PruneTerminal() as terminal: terminal.render(state)
        for text in ('예상 용량 1.00 MiB', '전체 작업 종료 예상', '전체 예상 소요 2.50분', '남은 1.50분'):
            self.assertIn(text, out.getvalue())


if __name__ == '__main__': unittest.main()
