import base64
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request, urlopen

import psutil

from db_locks import exclusive_file_lock
from library import atomic_json
from prune_service import launch_snapshot, restore_server, run_maintenance
from server_control import RUNTIME, REQUEST, ensure_server_stopped
import test_db_prune


class PruneServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name).resolve()
        self.record = {'db': str(self.db), 'state': 'stopped', 'pid': os.getpid(), 'instance_id': 'original',
                       'cwd': str(self.db), 'launch_command': [sys.executable, '-u', 'app.py'],
                       'process_started_at': psutil.Process().create_time()}
        atomic_json(self.db / RUNTIME, self.record)

    def test_stopped_server_uses_recorded_command_and_current_environment(self):
        with patch.dict(os.environ, {'SERVICE_RESTORE_TEST': 'current'}):
            snapshot = launch_snapshot(self.db)
        self.assertEqual(snapshot['command'], self.record['launch_command'])
        self.assertEqual(snapshot['environment']['SERVICE_RESTORE_TEST'], 'current')
        self.assertNotIn('SERVICE_RESTORE_TEST', (self.db / RUNTIME).read_text())

    def test_live_environment_is_kept_in_memory_only(self):
        self.record['state'] = 'running'
        atomic_json(self.db / RUNTIME, self.record)
        process = Mock()
        process.create_time.return_value = self.record['process_started_at']
        process.cmdline.return_value = self.record['launch_command']
        process.cwd.return_value = str(self.db)
        process.environ.return_value = {'PRIVATE_TOKEN': 'in-memory-test-only'}
        with patch('prune_service.lock_available', return_value=False), patch('prune_service.psutil.Process', return_value=process):
            snapshot = launch_snapshot(self.db)
        self.assertEqual(snapshot['environment']['PRIVATE_TOKEN'], 'in-memory-test-only')
        self.assertEqual(snapshot['environment']['PHOTO_BROWSER_DB'], str(self.db))
        self.assertNotIn('PRIVATE_TOKEN', (self.db / RUNTIME).read_text())

    def test_stale_pid_is_rejected_before_work_starts(self):
        self.record['state'] = 'running'
        atomic_json(self.db / RUNTIME, self.record)
        process = Mock()
        process.create_time.return_value = self.record['process_started_at'] + 100
        with patch('prune_service.lock_available', return_value=False), \
                patch('prune_service.psutil.Process', return_value=process), patch('prune_service.subprocess.Popen') as start:
            with self.assertRaisesRegex(ValueError, '일치하지'):
                run_maintenance(self.db, ['never-run'])
        start.assert_not_called()

    def test_missing_command_refuses_to_stop_or_run_maintenance(self):
        self.record.pop('launch_command')
        atomic_json(self.db / RUNTIME, self.record)
        with patch('prune_service.subprocess.Popen') as start:
            with self.assertRaisesRegex(ValueError, '명령 기록'):
                run_maintenance(self.db, ['never-run'])
        start.assert_not_called()

    def test_normal_partial_cancelled_and_failed_work_all_restore_service(self):
        for code in (0, 2, 1, 130, 143):
            with self.subTest(code=code), patch('prune_service.subprocess.Popen') as start, \
                    patch('prune_service.restore_server') as restore:
                start.return_value.wait.return_value = code
                result = run_maintenance(self.db, ['work'], stream=io.StringIO())
                self.assertEqual(result, code)
                restore.assert_called_once()
                start.return_value.wait.assert_called_once()

    def test_restart_failure_is_reported_and_does_not_claim_success(self):
        with patch('prune_service.subprocess.Popen') as start, \
                patch('prune_service.restore_server', side_effect=ValueError('startup failed')):
            start.return_value.wait.return_value = 2
            output = io.StringIO()
            code = run_maintenance(self.db, ['work'], stream=output)
        self.assertEqual(code, 1)
        self.assertIn('자동 재시작 실패', output.getvalue())

    def test_existing_live_server_is_not_started_twice(self):
        self.record['state'] = 'running'
        atomic_json(self.db / RUNTIME, self.record)
        with patch('prune_service.lock_available', return_value=False), patch('prune_service.subprocess.Popen') as start:
            result = restore_server({'db': self.db}, stream=io.StringIO())
        self.assertEqual(result['status'], 'already_running')
        start.assert_not_called()

    def test_busy_writer_prevents_premature_server_start(self):
        snapshot = launch_snapshot(self.db)
        with exclusive_file_lock(self.db / '.write.lock'), patch('prune_service.subprocess.Popen') as start:
            with self.assertRaises(ValueError): restore_server(snapshot, timeout=.001, stream=io.StringIO())
        start.assert_not_called()

    def test_accepted_stop_is_not_mistaken_for_a_healthy_running_server(self):
        snapshot = launch_snapshot(self.db)
        self.record['state'] = 'running'
        atomic_json(self.db / RUNTIME, self.record)
        atomic_json(self.db / REQUEST, {'instance_id': self.record['instance_id'], 'action': 'stop_for_maintenance'})
        with patch('prune_service.lock_available', return_value=False), patch('prune_service.subprocess.Popen') as start:
            with self.assertRaisesRegex(ValueError, '종료 또는 DB 쓰기 잠금'):
                restore_server(snapshot, timeout=.001, stream=io.StringIO())
        start.assert_not_called()


class PruneServiceProcessTests(unittest.TestCase):
    setUp = test_db_prune.DBPruneTests.setUp
    write = test_db_prune.DBPruneTests.write

    def test_timed_plan_restores_real_server_command_environment_and_http(self):
        app_dir = Path(__file__).resolve().parent
        boots = self.root / 'boots.txt'
        wrapper = self.root / 'start.py'
        wrapper.write_text(
            'import sys, os, json, socket\n'
            'socket.getfqdn = lambda name="": "localhost"\n'
            f'sys.path.insert(0, {str(app_dir)!r})\n'
            f'with open({str(boots)!r}, "a") as out:\n'
            '    out.write(json.dumps({"argv":sys.orig_argv,"marker":os.environ.get("RESTORE_TEST_MARKER")})+"\\n")\n'
            'from app import main\nmain()\n', encoding='utf-8')
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
        env = {**os.environ, 'PHOTO_BROWSER_PASSWORD': 'restore-process-only', 'RESTORE_TEST_MARKER': 'preserved',
               'HOME': str(self.root), 'USERPROFILE': str(self.root), 'PYTHONUTF8': '1'}
        command = [sys.executable, '-u', str(wrapper), '--root', str(self.root), '--directory', str(self.source),
                   '--db', str(self.db), '--host', '127.0.0.1', '--port', str(port),
                   '--source-check-interval', '0', '--version-log-interval', '0']
        with (self.root / 'initial-server.log').open('w') as log:
            process = subprocess.Popen(command, cwd=self.root, env=env, stdout=log, stderr=log)
            try:
                deadline = time.monotonic() + 20
                while not (self.db / RUNTIME).exists() and time.monotonic() < deadline:
                    if process.poll() is not None: self.fail((self.root / 'initial-server.log').read_text(errors='replace'))
                    time.sleep(.05)
                self.assertTrue((self.db / RUNTIME).exists())
                first = json.loads((self.db / RUNTIME).read_text(encoding='utf-8'))
                work = ('import sys; sys.path.insert(0, ' + repr(str(app_dir)) + '); '
                        'from db_prune import plan_prune; '
                        f'r=plan_prune({str(self.db)!r},{str(self.plan)!r},stopped=True,under={self.folder!r},max_seconds=.000001); '
                        'raise SystemExit(2 if r["status"]=="partial" else 0)')
                with patch.dict(os.environ, {'RESTORE_TEST_MARKER': 'different-parent-environment'}):
                    code = run_maintenance(self.db, [sys.executable, '-X', 'utf8', '-c', work],
                                           timeout=20, stream=io.StringIO())
                self.assertEqual(code, 2)
                current = json.loads((self.db / RUNTIME).read_text(encoding='utf-8'))
                self.assertNotEqual(first['instance_id'], current['instance_id'])
                auth = 'Basic ' + base64.b64encode(b'test:restore-process-only').decode()
                req = Request(f'http://127.0.0.1:{port}/api/server-lifecycle', headers={'Authorization': auth})
                with urlopen(req, timeout=5) as response:
                    self.assertEqual(json.load(response)['instance_id'], current['instance_id'])
                records = [json.loads(line) for line in boots.read_text().splitlines()]
                self.assertEqual(len(records), 2)
                self.assertEqual(records[0]['argv'], records[1]['argv'])
                self.assertEqual(records[1]['marker'], 'preserved')
                self.assertTrue(self.old.exists())
            finally:
                try: ensure_server_stopped(self.db, timeout=10, stream=io.StringIO())
                finally:
                    if process.poll() is None:
                        try: process.wait(timeout=5)
                        except subprocess.TimeoutExpired: process.terminate()
                    process.wait(timeout=10)


if __name__ == '__main__':
    unittest.main()
