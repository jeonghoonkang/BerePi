import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from prune_preparation import PreparationProgress, preparation_header, preparation_lines
from prune_progress import PruneProgress, KST
from prune_terminal import PruneTerminal


class TTY(io.StringIO):
    def isatty(self): return True


class PreparationTests(unittest.TestCase):
    def test_discovery_has_numbered_stage_and_real_elapsed_without_unknown_delete_counter(self):
        tracker = PreparationProgress(0)
        tracker.update('prep-discovery', 0, 2)
        tracker.update('discovering-references', 123, 3)
        state = tracker.snapshot(10, KST)
        self.assertEqual(state['prep_elapsed_seconds'], 10)
        self.assertEqual(state['prep_discovered_paths'], 123)
        self.assertIn('2/4', preparation_header(state))
        self.assertNotIn('0/?', preparation_header(state))
        self.assertIsNone(state['prep_estimated_finish_at'])

    def test_byte_rate_eta_restarts_at_phase_boundary_and_freezes_when_complete(self):
        tracker = PreparationProgress(0)
        tracker.update('prep-total-files', 4, 10)
        tracker.update('prep-total-bytes', 400, 10)
        tracker.update('prep-reference-start', 0, 10)
        tracker.update('prep-work', 100, 12)
        tracker.update('prep-files', 1, 12)
        state = tracker.snapshot(12, KST)
        self.assertEqual(state['prep_percent'], 25)
        self.assertEqual(state['prep_remaining_seconds'], 6)
        self.assertEqual(state['prep_estimated_total_seconds'], 18)
        tracker.update('prep-work', 200, 14)
        tracker.update('prep-files', 2, 14)
        tracker.update('prep-current-start', 0, 20)
        tracker.update('current', 1000, 21)
        tracker.update('prep-work', 300, 22)
        state = tracker.snapshot(22, KST)
        self.assertEqual(state['prep_step'], 4)
        self.assertEqual(state['prep_items_processed'], 1000)
        self.assertEqual(state['prep_remaining_seconds'], 2)
        self.assertIsNone(tracker.snapshot(80, KST)['prep_estimated_finish_at'])
        tracker.update('prep-work', 400, 85)
        tracker.update('prep-files', 4, 85)
        tracker.update('prep-complete', 4, 85)
        state = tracker.snapshot(100, KST)
        self.assertEqual(state['prep_elapsed_seconds'], 85)
        self.assertEqual(state['prep_percent'], 100)
        self.assertEqual(state['prep_remaining_seconds'], 0)
        self.assertTrue(state['prep_estimated_finish_at'].endswith('+09:00'))

    def test_pretty_heartbeat_and_log_show_preparation_while_deletion_stays_zero(self):
        out, err = TTY(), TTY()
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'TERM': 'xterm'}), \
                patch.object(PruneTerminal, '_enable_ansi', return_value=True), \
                patch('prune_terminal.shutil.get_terminal_size', return_value=os.terminal_size((140, 30))), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            root = Path(folder); db = root / 'db'; db.mkdir()
            with PruneTerminal() as terminal:
                with PruneProgress(db, root / 'plan.sqlite', 'db-prune-apply', interval=.01, files=1, terminal=terminal) as monitor:
                    monitor('prep-discovery', 0, 'db')
                    monitor('prep-total-files', 20, 'db')
                    monitor('prep-total-bytes', 2 * 1024 * 1024, 'db')
                    monitor('prep-total-allocated', 1024 * 1024, 'db')
                    monitor('prep-duplicates-allocated', 4096, 'db')
                    monitor('prep-file-bytes', 2048, 'large.json')
                    monitor('prep-reference-start', 0, 'db')
                    threading.Event().wait(.02)
                    monitor('prep-work', 1024 * 1024, 'large.json')
                    monitor('prep-files', 10, 'large.json')
                    threading.Event().wait(.07)  # Independent heartbeat with no callbacks.
                    state = json.loads(monitor.path.read_text())
                    self.assertEqual(state['prep_allocated_bytes'], 1024 * 1024)
                    self.assertEqual(state['prep_current_file_bytes'], 2048)
                    self.assertEqual(state['processed'], 0)
                    self.assertIsNone(state['total'])
                    self.assertEqual(state['prep_percent'], 50)
                    self.assertEqual(state['prep_processed_files'], 10)
                    self.assertIsNotNone(state['prep_estimated_finish_at'])
            text = out.getvalue()
        self.assertIn('사전 검증 종료 예상:', text)
        self.assertIn('50.00%', text)
        self.assertIn('duplicates JSON 디스크', text)
        self.assertIn('현재 파일 2.00 KiB', text)
        self.assertIn('사전 검증 예상 소요', text)
        self.assertIn('1.00 MiB ·', text)
        self.assertIn('사전 검증 파일 10/20개', text)
        self.assertNotIn('처리 0/?', text)

    def test_capacity_distinguishes_logical_allocated_and_current_file_sizes(self):
        from types import SimpleNamespace
        from prune_capacity import allocated_size
        self.assertEqual(allocated_size(SimpleNamespace(st_size=8192, st_blocks=2)), (1024, False))
        self.assertEqual(allocated_size(SimpleNamespace(st_size=8192, st_blocks=0)), (0, False))
        self.assertEqual(allocated_size(SimpleNamespace(st_size=8192)), (8192, True))
        tracker = PreparationProgress(0)
        for phase, count in [('prep-total-files', 5), ('prep-total-bytes', 8192),
                             ('prep-total-allocated', 4096), ('prep-allocation-estimated', 1),
                             ('prep-duplicates-files', 2), ('prep-duplicates-bytes', 4096),
                             ('prep-duplicates-allocated', 2048), ('prep-file-bytes', 1024)]:
            tracker.update(phase, count, 1, 'duplicates/current.json')
        state = dict(tracker.snapshot(2, KST), operation='db-prune-apply')
        text = '\n'.join(preparation_lines(state))
        self.assertIn('논리 8.00 KiB · 디스크 ~4.00 KiB', text)
        self.assertIn('duplicates JSON 디스크 ~2.00 KiB · 현재 파일 1.00 KiB', text)
        self.assertEqual(state['prep_current_file'], 'duplicates/current.json')
        self.assertEqual(state['prep_duplicates_files'], 2)
        tracker.update('prep-complete', 5, 3)
        completed = dict(tracker.snapshot(4, KST), operation='db-prune-apply', apply_ready=True)
        self.assertIn('디스크 ~4.00 KiB', preparation_lines(completed)[0])

    def test_stopped_operation_drops_future_preparation_eta(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'db'; db.mkdir()
            monitor = PruneProgress(db, Path(folder) / 'plan.sqlite', 'db-prune-apply')
            monitor.memory_provider = lambda: {}
            with patch('prune_progress.time.monotonic', return_value=10):
                monitor('prep-total-bytes', 100, 'db')
                monitor('prep-reference-start', 0, 'db')
            with patch('prune_progress.time.monotonic', return_value=11):
                monitor('prep-work', 50, 'file')
                self.assertIsNotNone(monitor.snapshot()['prep_estimated_finish_at'])
                monitor.finish('interrupted')
                self.assertIsNone(monitor.snapshot()['prep_estimated_finish_at'])


if __name__ == '__main__': unittest.main()
