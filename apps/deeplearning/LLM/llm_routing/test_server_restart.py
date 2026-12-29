import contextlib
from io import StringIO
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import server_routing as routing
from server_restart import RestartManager


class RestartManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root / 'run.sh').write_text('#!/bin/bash\nexit 0\n')
        (self.root / 'server_routing.py').write_text('print("ready")\n')
        self.manager = RestartManager(self.root, self.root / 'logs', 'old-instance')

    def test_pull_failure_keeps_current_server_and_reports_git_output(self):
        self.manager.prepare()
        shutdown = Mock()
        result = subprocess.CompletedProcess([], 1, 'local changes would be overwritten')
        with patch('server_restart.subprocess.run', return_value=result) as run:
            self.manager._run(shutdown)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[0], ['git', 'pull', '--ff-only'])
        self.assertEqual(run.call_args.kwargs['cwd'], self.root)
        self.assertEqual(run.call_args.kwargs['env']['GIT_TERMINAL_PROMPT'], '0')
        self.assertEqual(self.manager.status()['phase'], 'failed')
        self.assertIn('local changes', self.manager.status()['output'])
        self.assertFalse(self.manager.ready)
        shutdown.assert_not_called()

    def test_success_pulls_checks_and_requests_shutdown_in_order(self):
        self.manager.prepare()
        shutdown = Mock()
        with patch('server_restart.subprocess.run', return_value=subprocess.CompletedProcess([], 0, 'ok')) as run:
            self.manager._run(shutdown)
        self.assertEqual([call.args[0] for call in run.call_args_list], [
            ['git', 'pull', '--ff-only'], ['bash', '-n', str(self.root / 'run.sh')],
            [sys.executable, '-m', 'py_compile', str(self.root / 'server_routing.py')],
            [sys.executable, str(self.root / 'server_routing.py'), '--check-memory']])
        self.assertTrue(self.manager.ready)
        self.assertEqual(self.manager.status()['phase'], 'restarting')
        shutdown.assert_called_once_with()
        with patch('server_restart.os.chdir') as chdir, patch('server_restart.os.execvpe') as execute:
            self.manager.exec_run_script('127.0.0.1', 4567)
        chdir.assert_called_once_with(self.root)
        self.assertEqual(execute.call_args.args[:2], ('bash', ['bash', str(self.root / 'run.sh')]))
        self.assertEqual(execute.call_args.args[2]['LLM_ROUTING_HOST'], '127.0.0.1')
        self.assertEqual(execute.call_args.args[2]['LLM_ROUTING_PORT'], '4567')

    def test_timeout_and_syntax_failure_never_stop_server(self):
        for results in ([subprocess.TimeoutExpired('git', 120)],
                        [subprocess.CompletedProcess([], 0, 'ok')]*3 + [subprocess.CompletedProcess([], 1, 'DB check failed')],
                        [subprocess.CompletedProcess([], 0, 'ok'), subprocess.CompletedProcess([], 2, 'syntax error')]):
            with self.subTest(results=results):
                manager = RestartManager(self.root, self.root / 'logs', 'instance')
                manager.prepare()
                shutdown = Mock()
                with patch('server_restart.subprocess.run', side_effect=results):
                    manager._run(shutdown)
                self.assertEqual(manager.status()['phase'], 'failed')
                self.assertFalse(manager.ready)
                shutdown.assert_not_called()

    def test_duplicate_requests_share_job_and_one_worker(self):
        first, launch_first = self.manager.prepare()
        second, launch_second = self.manager.prepare()
        self.assertTrue(launch_first)
        self.assertFalse(launch_second)
        self.assertEqual(first['job_id'], second['job_id'])
        with patch('server_restart.threading.Thread') as thread:
            self.manager.launch(Mock())
            self.manager.launch(Mock())
        thread.assert_called_once()
        thread.return_value.start.assert_called_once()

    def test_actual_bash_handoff_keeps_pid_and_uses_current_host_port(self):
        # All Git operations stay inside this isolated test; no real repository is touched.
        bin_dir = self.root / 'bin'
        bin_dir.mkdir()
        git = bin_dir / 'git'
        git.write_text('#!/bin/bash\nprintf pulled > "$RESTART_TEST_GIT_MARKER"\n')
        git.chmod(0o755)
        marker = self.root / 'result.json'
        git_marker = self.root / 'pulled'
        script = ('import json,os; from pathlib import Path; '
                  'assert Path(os.environ["RESTART_TEST_GIT_MARKER"]).read_text()=="pulled"; '
                  'Path(os.environ["RESTART_TEST_MARKER"]).write_text(json.dumps({'
                  '"pid":os.getpid(),"host":os.environ["LLM_ROUTING_HOST"],'
                  '"port":os.environ["LLM_ROUTING_PORT"]}))')
        (self.root / 'run.sh').write_text('#!/bin/bash\nexec ' + shlex.quote(sys.executable) + ' -c ' + shlex.quote(script) + '\n')
        driver = ('from pathlib import Path; from server_restart import RestartManager; '
                  'import sys; p=Path(sys.argv[1]); m=RestartManager(p,p/"logs","old"); '
                  'm.prepare(); m._run(lambda:None); m.exec_run_script("127.0.0.1",4567)')
        env = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ['PATH'],
                   PYTHONPATH=str(Path(routing.__file__).parent),
                   RESTART_TEST_MARKER=str(marker), RESTART_TEST_GIT_MARKER=str(git_marker))
        process = subprocess.Popen([sys.executable, '-c', driver, str(self.root)], env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        _, error = process.communicate(timeout=20)
        self.assertEqual(process.returncode, 0, error.decode())
        self.assertEqual(json.loads(marker.read_text()), {'pid': process.pid, 'host': '127.0.0.1', 'port': '4567'})


class RestartEndpointTests(unittest.TestCase):
    def handler(self):
        handler = routing.RoutingHandler.__new__(routing.RoutingHandler)
        handler.path = '/api/server/restart'
        handler.require_auth = Mock(return_value=True)
        handler.read_json = Mock(return_value={})
        handler.write_json = Mock()
        handler.server = Mock()
        return handler

    def test_restart_and_status_require_admin_login(self):
        with patch.object(routing, 'get_restart_manager') as manager:
            for method in ('do_GET', 'do_POST'):
                handler = self.handler()
                handler.require_auth.return_value = False
                getattr(handler, method)()
            manager.assert_not_called()

    def test_response_precedes_shutdown_worker_and_duplicate_does_not_launch(self):
        for launch in (True, False):
            handler = self.handler()
            manager = Mock()
            manager.prepare.return_value = ({'phase': 'pulling', 'instance_id': 'old'}, launch)
            events = []
            handler.write_json.side_effect = lambda *args: events.append('response')
            manager.launch.side_effect = lambda *args: events.append('launch')
            with patch.object(routing, 'get_restart_manager', return_value=manager):
                handler.do_POST()
            self.assertEqual(events, ['response', 'launch'] if launch else ['response'])
            self.assertEqual(handler.write_json.call_args.args[1], 202)

    def test_main_closes_server_before_executing_bash(self):
        events = []
        server = Mock(server_address=('127.0.0.1', 4567))
        server.__enter__ = Mock(return_value=server)
        server.__exit__ = Mock(return_value=False)
        server.server_bind.side_effect = lambda: events.append('bind')
        server.server_activate.side_effect = lambda: events.append('listen')
        server.serve_forever.side_effect = lambda: events.append('serve')
        server.server_close.side_effect = lambda: events.append('close')
        manager = Mock(ready=True)
        telegram = Mock()
        manager.exec_run_script.side_effect = lambda *args: events.append('exec')
        with (patch.object(routing, 'HOST', '127.0.0.1'), patch.object(routing, 'PORT', 4567),
              patch.object(sys, 'argv', ['server_routing.py', '--host', '127.0.0.1', '--port', '4567']),
              patch.object(routing.memory_startup,'router_lock',return_value=contextlib.nullcontext()),
              patch.object(routing.memory_startup,'startup',side_effect=lambda path: events.append('migration')),
              patch.object(routing, 'ensure_default_config'), patch.object(routing, 'persist_assigned_api_numbers'),
              patch.object(routing, 'ensure_admin_password'), patch.object(routing, 'start_webdav_reporter'),
              patch.object(routing, 'sync_ollama_proxy_servers'), patch.object(routing, 'get_telegram_bridge', return_value=telegram),
              patch.object(routing, 'get_restart_manager', return_value=manager),
              patch.object(routing, 'ThreadingHTTPServer', return_value=server),
              patch.dict(routing.PROXY_SERVERS, {}, clear=True), contextlib.redirect_stdout(StringIO())):
            routing.main()
        self.assertEqual(events, ['bind', 'migration', 'listen', 'serve', 'close', 'exec'])
        telegram.start_on_server_start.assert_called_once_with()
        telegram.stop.assert_called_once_with()
        manager.exec_run_script.assert_called_once_with('127.0.0.1', 4567)


if __name__ == '__main__':
    unittest.main()
