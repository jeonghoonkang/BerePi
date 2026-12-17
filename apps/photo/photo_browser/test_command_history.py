import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cli import main
from command_history import capture_command, read_commands, history_directory, remember_command


class CommandHistoryTests(unittest.TestCase):
    def test_capture_expanded_arguments_cwd_and_shell_source_without_evaluating(self):
        arguments = ['--db', '/photo db', 'db-prune-plan', '--plan', '/tmp/p.sqlite', '--resume']
        shell = 'DB="/photo db"; PLAN=/tmp/p.sqlite; photo_browser_cli --db "$DB" db-prune-plan --plan "$PLAN" --resume'
        with patch.dict(os.environ, {'PHOTO_BROWSER_SHELL_COMMAND': shell, 'PHOTO_BROWSER_SHELL_COMMAND_SOURCE': 'bash_history'}):
            result = capture_command(arguments, __file__)
            self.assertNotIn('PHOTO_BROWSER_SHELL_COMMAND', os.environ)
        self.assertEqual(shlex.split(result['command_posix']), result['argv'])
        self.assertEqual(result['argv'][2:], arguments)
        self.assertEqual(result['shell_command'], shell)
        self.assertEqual(result['shell_command_source'], 'bash_history')
        self.assertTrue(result['replay_posix'].startswith('cd '))

    def test_redacts_sensitive_values_in_argv_and_quoted_shell_assignments(self):
        with patch.dict(os.environ, {'PHOTO_BROWSER_SHELL_COMMAND': 'TELEGRAM_BOT_TOKEN="private; value"; DB=/db; photo_browser_cli --api-key secret-value'}):
            result = capture_command(['--token=private-token', '--password', 'password-value'], __file__)
        text = json.dumps(result)
        for value in ('private; value', 'private-token', 'password-value', 'secret-value'):
            self.assertNotIn(value, text)
        self.assertIn('DB=/db', text)
        self.assertIn('<redacted>', text)

    def test_recent_commands_are_read_only_newest_first_and_skip_old_and_bad_records(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'db'
            logs = history_directory(db); logs.mkdir()
            command = capture_command(['config'], __file__)
            def row(i, event='start'):
                return json.dumps({'kind': 'cli', 'event': event, 'time': str(i), 'id': str(i), 'command': command})
            (logs / '2026-12-04.jsonl').write_text(row(1) + '\n')
            latest = logs / '2026-12-05.jsonl'
            latest.write_text(row(2) + '\n{broken\n' + row(2, 'end') + '\n' + row(3) + '\n')
            before = latest.read_bytes()
            self.assertEqual([item['id'] for item in read_commands(db, 2)['items']], ['3', '2'])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(['--db', str(db), 'command-history', '--limit', '1']), 0)
            self.assertEqual(json.loads(out.getvalue())['items'][0]['id'], '3')
            self.assertEqual(before, latest.read_bytes())
            self.assertFalse(db.exists())

    def test_cli_records_command_in_runtime_and_prune_logs_then_recalls_it(self):
        with tempfile.TemporaryDirectory() as folder, patch('prune_completion.send_telegram'):
            db = Path(folder) / 'db'; (db / 'media').mkdir(parents=True)
            out, err = io.StringIO(), io.StringIO()
            arguments = ['--db', str(db), 'db-prune-plan', '--count-only', '--no-telegram-send', '--progress-log-files', '1']
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                with patch('builtins.input', return_value='y'), patch('refresh_history.history_path', return_value=Path(folder) / 'review.sqlite'):
                    self.assertEqual(main(arguments), 0, err.getvalue())
            result = json.loads(out.getvalue())
            final = json.loads(Path(result['progress_log']).read_text())
            self.assertEqual(final['command']['argv'][2:], arguments)
            history = read_commands(db)
            self.assertEqual(history['items'][0]['command']['argv'][2:], arguments)
            self.assertIn('실행 명령:', err.getvalue())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(['--db', str(db), 'command-history', '--limit', '1', '--format', 'shell']), 0)
            self.assertEqual(out.getvalue().strip(), final['command']['replay_posix'])
            self.assertEqual(len(read_commands(db)['items']), 1)

    def test_history_flag_uses_configured_db_and_returns_latest_hundred_without_running(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'db'
            logs = history_directory(db); logs.mkdir()
            rows = []
            for i in range(125):
                command = capture_command(['--db', str(db), 'db-prune-status', '--plan', f'/tmp/{i}.sqlite'], __file__)
                rows.append(json.dumps({'kind': 'cli', 'event': 'start', 'command': command,
                                        'time': '2026-12-05T09:15:30+09:00'}))
            path = logs / '2026-12-05.jsonl'
            path.write_text('\n'.join(rows) + '\n')
            original = path.read_bytes()
            out = io.StringIO()
            with patch.dict(os.environ, {'PHOTO_BROWSER_DB': str(db)}), \
                    patch('cli.dispatch', side_effect=AssertionError('must not execute')), contextlib.redirect_stdout(out):
                self.assertEqual(main(['--history']), 0)
            lines = out.getvalue().splitlines()
            self.assertEqual(len(lines), 100)
            self.assertTrue(lines[0].startswith('[2026-12-05T09:15:30+09:00] '))
            self.assertIn('/tmp/124.sqlite', lines[0])
            self.assertIn('/tmp/25.sqlite', lines[-1])
            self.assertEqual(path.read_bytes(), original)
            self.assertFalse(db.exists())

    def test_history_flag_empty_db_and_conflicting_command(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'missing'
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(main(['--db', str(db), '--history']), 0)
            self.assertEqual(out.getvalue(), '')
            self.assertIn('저장된 실행 명령이 없습니다', err.getvalue())
            self.assertFalse(history_directory(db).exists())
            for arguments in (['--history', 'config'], []):
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as failure:
                    main(arguments)
                self.assertEqual(failure.exception.code, 2)

    def test_persistent_history_retains_only_latest_hundred(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'db'
            for i in range(125):
                remember_command(db, {'id': str(i), 'name': 'config', 'command': {'command_posix': str(i)}})
            rows = read_commands(db)['items']
            self.assertEqual(len(rows), 100)
            self.assertEqual(rows[0]['id'], '124')
            self.assertEqual(rows[-1]['id'], '25')
            path = history_directory(db) / 'command-history.sqlite'
            with contextlib.closing(sqlite3.connect(path)) as connection:
                self.assertEqual(connection.execute('SELECT COUNT(*) FROM commands').fetchone()[0], 100)
            for limit in (0, 101):
                with self.assertRaises(ValueError): read_commands(db, limit)

    def test_first_write_migrates_recent_logs_before_trimming(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'db'
            directory = history_directory(db); directory.mkdir()
            rows = [{'id': str(i), 'event': 'start', 'kind': 'cli', 'name': 'config',
                     'command': {'command_posix': str(i)}} for i in range(120)]
            path = directory / '2026-12-05.jsonl'
            path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
            original = path.read_bytes()
            remember_command(db, {'id': '120', 'name': 'config', 'command': {'command_posix': '120'}})
            result = read_commands(db)['items']
            self.assertEqual(len(result), 100)
            self.assertEqual(result[0]['id'], '120')
            self.assertEqual(result[-1]['id'], '21')
            self.assertEqual(path.read_bytes(), original)

    def test_app_records_server_launch_before_serving_without_password_environment(self):
        from app import main as app_main
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); db = root / 'existing-db'
            arguments = ['--db', str(db), '--directory', '/source photos', '--port', '7078',
                         '--root', '/', '--host', '0.0.0.0', '--nominatim-docker']
            def serve(*args):
                record = read_commands(db)['items'][0]
                self.assertEqual(record['kind'], 'server')
                self.assertEqual(record['command']['argv'][2:], arguments)
                self.assertEqual(args[0].host, '0.0.0.0')
                self.assertTrue(args[0].nominatim_docker)
            out, err = io.StringIO(), io.StringIO()
            with patch('app.serve', side_effect=serve) as running, patch('app.faulthandler.enable'), \
                    patch.dict(os.environ, {'PHOTO_BROWSER_PASSWORD': 'test-only-password'}), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertIsNone(app_main(arguments))
            running.assert_called_once()
            self.assertIn('실행 명령:', err.getvalue())
            for path in history_directory(db).glob('*.jsonl'):
                self.assertNotIn('test-only-password', path.read_text())
                rows = [json.loads(line) for line in path.read_text().splitlines()]
                self.assertEqual([row['event'] for row in rows], ['start', 'end'])
                self.assertEqual(rows[-1]['command']['argv'][2:], arguments)
            self.assertNotIn('test-only-password', json.dumps(read_commands(db)))
            self.assertFalse(db.exists())

    def test_app_history_shares_cli_records_without_starting_server_or_writing(self):
        from app import main as app_main
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'db'
            for kind, name in [('cli', 'db-prune-plan'), ('server', 'serve')]:
                remember_command(db, {'id': kind, 'kind': kind, 'name': name,
                                      'command': {'command_posix': kind + '-test-command\ncontinued'}})
            path = history_directory(db) / 'command-history.sqlite'
            before = path.read_bytes()
            app_out, cli_out = io.StringIO(), io.StringIO()
            with patch.dict(os.environ, {'PHOTO_BROWSER_DB': str(db)}), \
                    patch('app.serve') as serve, patch('server_restart.ServerRestart') as restart, \
                    patch('app.faulthandler.enable') as enable, contextlib.redirect_stdout(app_out):
                self.assertEqual(app_main(['--history', '--nominatim-docker']), 0)
            serve.assert_not_called(); restart.assert_not_called(); enable.assert_not_called()
            with contextlib.redirect_stdout(cli_out):
                self.assertEqual(main(['--db', str(db), '--history']), 0)
            self.assertEqual(app_out.getvalue(), cli_out.getvalue())
            self.assertEqual(app_out.getvalue().splitlines(),
                             [r'[시각 기록 없음] server-test-command\ncontinued',
                              r'[시각 기록 없음] cli-test-command\ncontinued'])
            self.assertEqual(path.read_bytes(), before)
            self.assertFalse(db.exists())

    def test_app_start_failure_is_still_remembered(self):
        from app import main as app_main
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'db'
            with patch('app.serve', side_effect=ValueError('startup failure')), \
                    patch('app.faulthandler.enable'), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaisesRegex(ValueError, 'startup failure'):
                app_main(['--db', str(db)])
            self.assertEqual(read_commands(db)['items'][0]['kind'], 'server')
            rows = [json.loads(line) for file in history_directory(db).glob('*.jsonl') for line in file.read_text().splitlines()]
            self.assertEqual(rows[-1]['reason'], 'error')
            self.assertEqual(rows[-1]['code'], 1)

    def test_server_and_cli_share_one_hundred_entry_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'db'
            for i in range(105):
                kind = 'server' if i % 2 else 'cli'
                remember_command(db, {'id': str(i), 'kind': kind, 'name': kind,
                                      'command': {'command_posix': str(i)}})
            rows = read_commands(db)['items']
            self.assertEqual(len(rows), 100)
            self.assertEqual(rows[0]['id'], '104')
            self.assertEqual(rows[-1]['id'], '5')
            self.assertEqual({row['kind'] for row in rows}, {'cli', 'server'})

    @unittest.skipUnless(shutil.which('bash'), 'Bash required')
    def test_bash_wrapper_captures_current_line_and_expanded_arguments_after_cd(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copy2(Path(__file__).with_name('cli_history.bash'), root / 'cli_history.bash')
            (root / 'cli.py').write_text('import json, os, sys\nprint(json.dumps({"raw": os.environ.get("PHOTO_BROWSER_SHELL_COMMAND"), "argv": sys.argv[1:]}))\n')
            line = 'DB="/photo db"; PLAN=/tmp/p.sqlite; photo_browser_cli --db "$DB" db-prune-plan --plan "$PLAN" --resume'
            setup = ['unset HISTFILE', 'HISTCONTROL=; HISTIGNORE=; HISTSIZE=100; set -o history',
                     'source ' + shlex.quote(str(root / 'cli_history.bash')),
                     'export PHOTO_BROWSER_PYTHON=' + shlex.quote(sys.executable), 'cd /']
            env = dict(os.environ, TERM='dumb', PS1='', PS2='')
            result = subprocess.run([shutil.which('bash'), '--noprofile', '--norc', '-i'],
                                    input='\n'.join([*setup, line, 'exit', '']), text=True,
                                    capture_output=True, timeout=15, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            record = json.loads(result.stdout)
            self.assertEqual(record['raw'], line)
            self.assertEqual(record['argv'], ['--db', '/photo db', 'db-prune-plan', '--plan', '/tmp/p.sqlite', '--resume'])
            # With filters enabled, never misattribute the previous history line.
            setup.append('HISTCONTROL=ignoreboth')
            result = subprocess.run([shutil.which('bash'), '--noprofile', '--norc', '-i'],
                                    input='\n'.join([*setup, ' ' + line, 'exit', '']), text=True,
                                    capture_output=True, timeout=15, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['raw'], '')


if __name__ == '__main__': unittest.main()
