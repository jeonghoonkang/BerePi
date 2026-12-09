import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from scripts import run_tests
import psutil


class TestRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.app = self.root / 'app'
        self.app.mkdir()
        for name in ('test_one.py', 'test_b_ui.js', 'test_a_ui.js'):
            (self.app / name).write_text('')
        self.reports = self.root / 'reports'
        self.patch_app = patch.object(run_tests, 'APP', self.app)
        self.patch_app.start()
        self.addCleanup(self.patch_app.stop)

    def run_runner(self, processes, *arguments, node='node-for-test'):
        with patch.object(run_tests.subprocess, 'Popen', side_effect=processes) as start, \
                patch.object(run_tests.shutil, 'which', return_value=node), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = run_tests.main(['--report-dir', str(self.reports), *arguments])
        result = json.loads((self.reports / 'summary.json').read_text(encoding='utf-8'))
        return code, result, start

    def process(self, code=0):
        process = Mock()
        process.wait.return_value = code
        return process

    def test_failed_python_still_runs_every_javascript_file_in_sorted_order(self):
        code, report, start = self.run_runner([self.process(1), self.process(), self.process()])
        self.assertEqual(code, 1)
        self.assertTrue(report['failed'])
        self.assertEqual([row['name'] for row in report['results']], ['python', 'test_a_ui', 'test_b_ui'])
        self.assertEqual(start.call_count, 3)
        self.assertTrue((self.reports / 'python.log').is_file())

    def test_successful_suites_return_zero_and_record_logs(self):
        code, report, _ = self.run_runner([self.process(), self.process(), self.process()])
        self.assertEqual(code, 0)
        self.assertFalse(report['failed'])
        self.assertIn('finished_at', report)
        self.assertTrue(all(Path(row['log']).is_file() for row in report['results']))

    def test_missing_node_is_a_failure_but_python_is_still_executed(self):
        code, report, start = self.run_runner([self.process()], node=None)
        self.assertEqual(code, 1)
        self.assertEqual(start.call_count, 1)
        self.assertTrue(any(row['name'] == 'javascript' and row['status'] == 'failed' for row in report['results']))

    def test_timeout_kills_owned_process_tree_and_runs_next_suite(self):
        slow = self.process()
        slow.wait.side_effect = subprocess.TimeoutExpired('test', 3)
        with patch.object(run_tests, 'kill_owned_tree') as kill:
            code, report, start = self.run_runner([slow, self.process(), self.process()], '--python-timeout', '3')
        kill.assert_called_once_with(slow)
        self.assertEqual(code, 1)
        self.assertEqual(report['results'][0]['status'], 'timeout')
        self.assertEqual(start.call_count, 3)

    def test_interrupt_stops_remaining_suites_and_saves_report(self):
        interrupted = self.process()
        interrupted.wait.side_effect = KeyboardInterrupt
        with patch.object(run_tests, 'kill_owned_tree') as kill:
            code, report, start = self.run_runner([interrupted])
        kill.assert_called_once_with(interrupted)
        self.assertEqual(code, 130)
        self.assertEqual(start.call_count, 1)
        self.assertEqual(report['results'][0]['status'], 'interrupted')

    def test_child_db_home_and_credentials_are_isolated_from_operator(self):
        with patch.dict(os.environ, {'PHOTO_BROWSER_PASSWORD': 'operator-secret', 'TELEGRAM_BOT_TOKEN': 'operator-token',
                                     'PHOTO_BROWSER_DB': 'operating-db'}):
            code, report, start = self.run_runner([self.process()], '--suite', 'python')
            self.assertEqual(os.environ['PHOTO_BROWSER_DB'], 'operating-db')
        env = start.call_args.kwargs['env']
        self.assertNotIn('PHOTO_BROWSER_PASSWORD', env)
        self.assertNotIn('TELEGRAM_BOT_TOKEN', env)
        self.assertNotEqual(env['PHOTO_BROWSER_DB'], 'operating-db')
        self.assertEqual(Path(env['PHOTO_BROWSER_DB']).parent, Path(env['HOME']).parent)
        self.assertEqual(code, 0)
        self.assertNotIn('operator-secret', json.dumps(report))

    def test_missing_executable_is_logged_and_other_suites_continue(self):
        code, report, start = self.run_runner([OSError('executable missing'), self.process(), self.process()])
        self.assertEqual(code, 1)
        self.assertEqual(report['results'][0]['status'], 'failed')
        self.assertEqual(start.call_count, 3)

    def test_javascript_only_does_not_run_python(self):
        code, report, _ = self.run_runner([self.process(), self.process()], '--suite', 'javascript')
        self.assertEqual(code, 0)
        self.assertEqual(len(report['results']), 2)
        self.assertNotIn('python', [row['name'] for row in report['results']])

    def test_missing_python_tests_does_not_report_false_success(self):
        (self.app / 'test_one.py').unlink()
        code, report, start = self.run_runner([], '--suite', 'python')
        self.assertEqual(code, 1)
        self.assertEqual(report['status'], 'failed')
        start.assert_not_called()

    def test_real_timeout_stops_the_test_and_its_child(self):
        self.reports.mkdir()
        marker = self.root / 'child.pid'
        script = ('import subprocess,sys,time; from pathlib import Path; '
                  'child=subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"]); '
                  f'Path({str(marker)!r}).write_text(str(child.pid)); time.sleep(60)')
        with contextlib.redirect_stdout(io.StringIO()):
            result = run_tests.run_command('timeout-tree', [sys.executable, '-c', script], 2,
                                           dict(os.environ, PYTHONUTF8='1'), self.reports)
        self.assertEqual(result['status'], 'timeout')
        self.assertTrue(marker.exists())
        pid = int(marker.read_text())
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            try:
                child = psutil.Process(pid)
                if not child.is_running() or child.status() == psutil.STATUS_ZOMBIE: return
            except psutil.NoSuchProcess:
                return
            time.sleep(.05)
        try: child.kill()
        except psutil.Error: pass
        self.fail('Timed-out child process was left running')


if __name__ == '__main__':
    unittest.main()
