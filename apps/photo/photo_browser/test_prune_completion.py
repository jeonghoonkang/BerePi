import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from cli import main
from prune_completion import PruneCompletion, completion_text, send_telegram


class PruneCompletionTests(unittest.TestCase):
    def values(self):
        return {'reason': 'normal', 'code': 0, 'duration_seconds': 115025,
                'result': {'status': 'ready', 'progress_log': '/var/tmp/prune.progress.log',
                           'counts': {'pending': {'files': 30}, 'kept': {'files': 10}},
                           'reasons': {'historical_metadata_not_covered': 10},
                           'completion': {'started_at': '2026-12-03T16:27:00+09:00',
                                          'finished_at': '2026-12-05T00:24:05+09:00',
                                          'processed': 40, 'total': 40, 'progress_percent': 100}}}

    def test_summary_distinguishes_ready_from_deletion_and_reports_log_and_reasons(self):
        message = completion_text({'name': 'db-prune-plan'}, self.values())
        for text in ('검사 완료 · 삭제 대기', '31시간 57분 5초', '처리: 40/40개', '삭제 대기: 30개',
                     'historical_metadata_not_covered: 10개', '/var/tmp/prune.progress.log',
                     '실제 JSON 삭제는 수행하지 않았습니다.'):
            self.assertIn(text, message)

    def test_long_duration_adds_days_and_preserves_total_hours_and_minutes(self):
        for duration, expected in (
                (149677, '41시간 34분 37초 (1일 17시간 34분 37초 · 2494.62분)'),
                (273600, '76시간 0분 0초 (3일 4시간 0분 0초 · 4560.00분)'),
                (86400, '24시간 0분 0초 (1일 0시간 0분 0초 · 1440.00분)'),
                (86399.6, '24시간 0분 0초 (1일 0시간 0분 0초 · 1439.99분)')):
            with self.subTest(duration=duration):
                values = self.values()
                values['duration_seconds'] = duration
                self.assertIn('소요 시간: ' + expected, completion_text({'name': 'db-prune-apply'}, values))

    def test_short_duration_keeps_existing_format(self):
        for duration, expected in ((0, '0시간 0분 0초 (0.00분)'),
                                   (3661, '1시간 1분 1초 (61.02분)'),
                                   (86399, '23시간 59분 59초 (1439.98분)')):
            with self.subTest(duration=duration):
                values = self.values()
                values['duration_seconds'] = duration
                self.assertIn('소요 시간: ' + expected, completion_text({'name': 'db-prune-plan'}, values))

    def test_day_duration_is_printed_and_sent_in_the_same_telegram_summary(self):
        with patch('prune_completion.send_telegram') as send, contextlib.redirect_stderr(io.StringIO()) as err:
            PruneCompletion()({'name': 'db-prune-apply'}, self.values())
        self.assertIn('1일 7시간 57분 5초', send.call_args.args[0])
        self.assertIn(send.call_args.args[0], err.getvalue())

    def test_print_without_send_and_explicit_api_transport_avoids_duplicate(self):
        api = Mock()
        with patch('prune_completion.send_telegram') as send, contextlib.redirect_stderr(io.StringIO()) as err:
            PruneCompletion(telegram_send=False)({'name': 'db-prune-plan'}, self.values())
            send.assert_not_called()
            PruneCompletion(api_notify=api)({'name': 'db-prune-plan'}, self.values())
            api.assert_called_once()
            send.assert_not_called()
        self.assertIn('진행 로그:', err.getvalue())

    def test_telegram_command_uses_stdin_without_shell_and_has_timeout(self):
        with patch('prune_completion.subprocess.run') as run:
            send_telegram('summary; $(never-execute)' * 300)
        args, kwargs = run.call_args
        self.assertEqual(args[0], ['telegram-send', '--stdin'])
        self.assertEqual(len(kwargs['input']), 3500)
        self.assertEqual(kwargs['timeout'], 15)
        self.assertTrue(kwargs['check'])
        self.assertNotIn('shell', kwargs)
        self.assertEqual(kwargs['stderr'], subprocess.DEVNULL)

    def test_missing_command_and_timeout_produce_actionable_diagnostics(self):
        for error, text in ((FileNotFoundError(), 'telegram-send --configure'),
                            (subprocess.TimeoutExpired('telegram-send', 15), '15초'),
                            (subprocess.CalledProcessError(1, 'telegram-send'), '설정과 네트워크')):
            with patch('prune_completion.subprocess.run', side_effect=error), \
                    contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(type(error)):
                send_telegram('message')
            self.assertIn(text, err.getvalue())

    def call_cli(self, root, *options, fail=None):
        db = root / 'db'; db.mkdir(exist_ok=True)
        def operation(*args, **kwargs):
            if fail is not None: raise fail
            progress = args[7]
            progress('plan-total', 40, 'media')
            progress('plan', 40, 'media/last.json')
            result = self.values()['result']
            result.pop('completion')
            return result
        out, err = io.StringIO(), io.StringIO()
        with patch('db_prune.plan_prune', side_effect=operation), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with patch('builtins.input', return_value='y'), patch('refresh_history.history_path', return_value=root / 'review.sqlite'):
                code = main(['--db', str(db), 'db-prune-plan', '--plan', str(root / 'plan.sqlite'),
                             '--server-stopped', '--progress-log-files', '1', *options])
        return code, out.getvalue(), err.getvalue()

    def test_cli_default_sends_once_and_preserves_stdout_json(self):
        with tempfile.TemporaryDirectory() as folder, patch('prune_completion.send_telegram') as send:
            code, out, err = self.call_cli(Path(folder))
            self.assertEqual(code, 0, err)
            result = json.loads(out)
            latest = json.loads(Path(result['progress_log']).read_text())
            self.assertEqual(latest['result_summary']['counts']['pending']['files'], 30)
            self.assertEqual(result['completion'], latest)
            send.assert_called_once()
            self.assertIn(result['progress_log'], send.call_args.args[0])
            self.assertIn('Telegram 종료 알림: 전송 완료', err)
            self.assertIn('DB prune 종료 요약', err)

    def test_cli_notification_failure_does_not_change_success_and_is_logged(self):
        with tempfile.TemporaryDirectory() as folder, patch('prune_completion.send_telegram', side_effect=OSError('private detail')):
            root = Path(folder)
            code, out, err = self.call_cli(root)
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)['status'], 'ready')
            self.assertNotIn('private detail', err)
            rows = [json.loads(line) for path in (root / 'db.runtime-logs').glob('*.jsonl') for line in path.read_text().splitlines()]
            self.assertEqual(rows[-1]['event'], 'notification_failed')

    def test_cli_failure_and_ctrl_c_send_failure_status_with_progress_log(self):
        for error in (ValueError('test failure'), KeyboardInterrupt()):
            with tempfile.TemporaryDirectory() as folder, patch('prune_completion.send_telegram') as send:
                code, out, err = self.call_cli(Path(folder), fail=error)
                self.assertEqual(code, 130 if isinstance(error, KeyboardInterrupt) else 1)
                self.assertEqual(out, '')
                send.assert_called_once()
                self.assertIn('중단' if code == 130 else '실패', send.call_args.args[0])
                self.assertIn('.progress.log', send.call_args.args[0])

    def test_count_only_summary_does_not_claim_a_plan_was_created(self):
        values = self.values()
        values['result'].update(status='counted', read_only=True)
        values['result']['completion']['plan'] = '/tmp/log-anchor-only.sqlite'
        text = completion_text({'name': 'db-prune-plan'}, values)
        self.assertIn('개수 집계 완료', text)
        self.assertNotIn('계획 파일:', text)

    def test_partial_status_is_not_reported_as_failure(self):
        values = self.values()
        values.update(reason='partial', code=2)
        values['result']['status'] = 'partial'
        text = completion_text({'name': 'db-prune-plan'}, values)
        self.assertIn('부분 검사 완료', text)
        self.assertNotIn('실패', text)

    def test_sigterm_sends_once_and_records_interrupted_status(self):
        with tempfile.TemporaryDirectory() as folder, patch('prune_completion.send_telegram') as send:
            root = Path(folder)
            with self.assertRaises(SystemExit) as interrupted:
                self.call_cli(root, fail=SystemExit(143))
            self.assertEqual(interrupted.exception.code, 143)
            send.assert_called_once()
            self.assertIn('중단', send.call_args.args[0])
            logs = list(root.glob('*.progress.log'))
            self.assertEqual(json.loads(logs[0].read_text())['status'], 'interrupted')

    def test_cli_opt_out_keeps_summary_without_sending(self):
        with tempfile.TemporaryDirectory() as folder, patch('prune_completion.send_telegram') as send:
            code, out, err = self.call_cli(Path(folder), '--no-telegram-send')
            self.assertEqual(code, 0, err)
            send.assert_not_called()
            self.assertIn('진행 로그:', err)
            json.loads(out)


if __name__ == '__main__': unittest.main()
