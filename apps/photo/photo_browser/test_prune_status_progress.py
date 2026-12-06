import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from cli import main
from db_prune import FORMAT, connect_plan, set_meta, prune_status
from prune_status_progress import PruneStatusProgress
from prune_terminal import PruneTerminal


class TTY(io.StringIO):
    def isatty(self): return True


class PruneStatusTests(unittest.TestCase):
    def make_plan(self, root, count=2501):
        plan = root / 'plan.sqlite'
        connection = connect_plan(plan, create=True)
        try:
            for key, value in dict(format=FORMAT, db=str(root / 'db'), plan_id='copy-this-plan-id', status='ready').items():
                set_meta(connection, key, value)
            connection.executemany('INSERT INTO files VALUES (?,?,?,?,?,?)',
                ((f'media/{i}.json', 'sha', i + 1, 'eligible' if i % 2 else 'kept',
                  'verified' if i % 2 else 'historical_metadata_not_covered', 'pending' if i % 2 else 'kept') for i in range(count)))
            connection.commit()
        finally: connection.close()
        return plan

    def test_batched_summary_matches_existing_sql_and_does_not_modify_plan(self):
        with tempfile.TemporaryDirectory() as folder:
            plan = self.make_plan(Path(folder))
            expected = prune_status(plan)
            before = plan.read_bytes()
            events = []
            result = prune_status(plan, progress=lambda *args: events.append(args))
            self.assertEqual(result, expected)
            self.assertEqual(before, plan.read_bytes())
            records = [count for phase, count, _ in events if phase == 'status-records']
            self.assertEqual(records, [1000, 2000, 2501])
            self.assertIn(('status-plan-id', 0, expected['plan_id']), events)
            connection = connect_plan(plan, readonly=True)
            try:
                with self.assertRaises(sqlite3.OperationalError): connection.execute('DELETE FROM files')
            finally: connection.close()

    def test_empty_plan_progress_completes_without_division_by_zero(self):
        with tempfile.TemporaryDirectory() as folder:
            plan = self.make_plan(Path(folder), count=0)
            terminal = type('Terminal', (), {'render': lambda self, state: False})()
            with contextlib.redirect_stderr(io.StringIO()):
                with PruneStatusProgress(plan, terminal, .01) as monitor:
                    result = prune_status(plan, progress=monitor)
            self.assertEqual(result['counts'], {})
            self.assertEqual(monitor.snapshot()['progress_percent'], 100)

    def test_heartbeat_keeps_pretty_display_alive_while_sql_is_blocked_and_id_is_final(self):
        out, err = TTY(), TTY()
        def slow_status(plan, progress):
            progress('status-plan-id', 0, 'copy-this-plan-id')
            progress('status-counting', 0, plan)
            threading.Event().wait(.06)  # No callbacks during a long SQL count.
            progress('status-total', 2000, plan)
            progress('status-records', 1000, plan)
            threading.Event().wait(.06)
            progress('status-records', 2000, plan)
            return {'status': 'ready', 'plan_id': 'copy-this-plan-id'}
        with tempfile.TemporaryDirectory() as folder, patch('db_prune.prune_status', side_effect=slow_status), \
                patch.dict(os.environ, {'TERM': 'xterm'}), patch.object(PruneTerminal, '_enable_ansi', return_value=True), \
                patch('prune_terminal.shutil.get_terminal_size', return_value=os.terminal_size((100, 24))), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(['--db', folder, 'db-prune-status', '--plan', str(Path(folder) / 'plan.sqlite'),
                         '--progress-display', 'pretty', '--progress-interval', '.01'])
        self.assertEqual(code, 0, err.getvalue())
        self.assertGreater(out.getvalue().count('전체 수 확인 중'), 1)
        self.assertIn('50.00%', out.getvalue())
        self.assertIn('계획 파일:', out.getvalue())
        self.assertIn('RAM 사용(RSS)', out.getvalue())
        self.assertIn('SQLite 읽기 전용', out.getvalue())
        self.assertIn('\0337\033[r\0338', out.getvalue())
        self.assertEqual(err.getvalue().splitlines()[-1], 'plan_id: copy-this-plan-id')

    def test_plan_and_apply_footer_follows_notification_failure(self):
        for operation in ('db-prune-plan', 'db-prune-apply'):
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                function = 'db_prune.plan_prune' if operation == 'db-prune-plan' else 'db_prune.apply_prune'
                result = {'status': 'ready' if operation == 'db-prune-plan' else 'completed',
                          'plan_id': 'final-plan-id'}
                arguments = ['--db', str(root / 'db'), operation, '--plan', str(root / 'plan.sqlite'), '--server-stopped']
                if operation == 'db-prune-apply': arguments.extend(['--confirm', 'final-plan-id'])
                out, err = io.StringIO(), io.StringIO()
                with patch('builtins.input', return_value='y'), patch('refresh_history.history_path', return_value=root / 'review.sqlite'), \
                        patch(function, return_value=result), patch('prune_completion.send_telegram', side_effect=OSError('offline')), \
                        contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = main(arguments)
                self.assertEqual(code, 0, err.getvalue())
                self.assertEqual(err.getvalue().splitlines()[-1], 'plan_id: final-plan-id')
                self.assertEqual(json.loads(out.getvalue())['plan_id'], 'final-plan-id')

    def test_piped_stdout_remains_json_with_footer_on_stderr(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); plan = self.make_plan(root, count=12)
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main(['--db', str(root / 'db'), 'db-prune-status', '--plan', str(plan), '--progress-display', 'pretty'])
            self.assertEqual(code, 0, err.getvalue())
            self.assertEqual(json.loads(out.getvalue())['plan_id'], 'copy-this-plan-id')
            self.assertEqual(json.loads(out.getvalue())['deletion']['pending_bytes'], 42)
            self.assertIn('예상 삭제 용량 42.00 B', err.getvalue())
            self.assertNotIn('\033', out.getvalue())
            self.assertEqual(err.getvalue().splitlines()[-1], 'plan_id: copy-this-plan-id')
            self.assertFalse(any(root.glob('*.progress.log')))


if __name__ == '__main__': unittest.main()
