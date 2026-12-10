"""Offline coverage for optional Telegram delivery and WebDAV integration."""
import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import pulsedav as dav


class TelegramTests(unittest.TestCase):
    def test_manual_disk_test_ignores_threshold_and_preserves_settings(self):
        settings = {'telegram': {'enabled': False, 'config_path': 'bot.conf'}}
        with patch.object(dav, 'get_ip_route_default', return_value=('192.168.1.2', 'gw')), \
             patch.object(dav, 'get_public_ip', return_value='203.0.113.1'), \
             patch.object(dav, 'hostname', return_value='test-host'), \
             patch.object(dav, 'get_disk_usage', return_value='disk 50% /'), \
             patch.object(dav, 'get_disk_forecast', return_value='80% 미만') as forecast, \
             patch.object(dav, 'send_telegram_report', return_value={'status': 'sent'}) as send, \
             patch.object(dav, 'upload_remote_file') as upload, \
             patch.object(dav, 'save_state') as save:
            result = dav.send_telegram_disk_test(settings)
        self.assertEqual(result['status'], 'sent')
        self.assertIn('disk 50% /', result['preview'])
        self.assertIn('203.0.113.1', result['preview'])
        forecast.assert_called_once_with(persist=False)
        self.assertTrue(send.call_args.args[0]['telegram']['enabled'])
        self.assertIsNone(send.call_args.args[2])
        self.assertFalse(settings['telegram']['enabled'])
        upload.assert_not_called()
        save.assert_not_called()

    def test_text_only_send_creates_no_attachment(self):
        with patch.object(dav.subprocess, 'run', return_value=Mock(returncode=0)) as run, \
             patch.object(dav.tempfile, 'TemporaryDirectory') as temporary:
            result = dav.send_telegram_report({'telegram': {'enabled': True}}, '디스크 96%', None)
        self.assertEqual(result['status'], 'sent')
        self.assertEqual(run.call_args.args[0], ['telegram-send', '--', '디스크 96%'])
        temporary.assert_not_called()

    def test_disabled_does_not_run_command(self):
        with patch.object(dav.subprocess, 'run') as run:
            self.assertEqual(dav.send_telegram_report({}, 'report', 'pulse.md')['status'], 'disabled')
            run.assert_not_called()

    def test_file_content_config_and_cleanup(self):
        paths = []
        def run(command, **kwargs):
            self.assertEqual(command[:3], ['/opt/bin/telegram-send', '--config', str(dav.APP_DIR / 'bot.conf')])
            path = Path(command[-1])
            paths.append(path)
            self.assertEqual(path.read_text(), '# 상태\n' + 'x' * 5000)
            self.assertEqual(kwargs['timeout'], 12)
            self.assertEqual(command[command.index('--caption') + 1],
                             '🖥️ Host: gw\n🏠 Local IP: 192.168.1.2\n🌐 Public IP: 203.0.113.1\n💽 /dev/sda1 (/): 96%')
            return Mock(returncode=0)
        settings = {'telegram': {'enabled': True, 'executable': '/opt/bin/telegram-send',
                                 'config_path': 'bot.conf', 'timeout_seconds': 12}}
        with patch.object(dav.subprocess, 'run', side_effect=run):
            result = dav.send_telegram_report(settings, '# 상태\n' + 'x' * 5000, 'pulse.md',
                {'hostname': 'gw', 'network': {'internal_ip': '192.168.1.2', 'public_ip': '203.0.113.1'},
                 'disk': 'Filesystem Size(GiB) Used(GiB) Available(GiB) Use% Mounted on\n/dev/sda1 100 96 4 96% /'})
        self.assertEqual(result['status'], 'sent')
        self.assertFalse(paths[0].exists())

    def test_memo_in_uploaded_report_caption_and_host_summary(self):
        import check_tinyGW_all as check

        settings = dav.default_settings()
        settings['telegram']['enabled'] = True
        settings['metadata']['memo'] = '서울\r\n\r\n서버실\n점검\n금요일\n제외'
        settings['include'] = {}
        snapshot = dict(hostname='gw', os='Linux', uptime_minutes=5, disk='disk',
                        collected_at='2026-12-10 12:00:00 KST',
                        network=dict.fromkeys(['internal_ip', 'public_ip', 'gateway', 'ddns_name', 'ssh_port'], 'test'))
        snapshot['network']['internal_ip'] = '10.0.0.45'
        with patch.object(dav, 'validate_settings', return_value=[]), \
             patch.object(dav, 'load_state', return_value={}), patch.object(dav, 'save_state'), \
             patch.object(dav, 'boot_marker', return_value='boot'), \
             patch.object(dav, 'hostname', return_value='gw'), \
             patch.object(dav, 'collect_snapshot', return_value=snapshot), \
             patch.object(dav, 'build_host_remote_dirs', return_value=['host']), \
             patch.object(dav, 'upload_remote_file', return_value=[]) as upload, \
             patch.object(dav, 'prune_old_remote_files', return_value=[]), \
             patch.object(dav.subprocess, 'run', return_value=Mock(returncode=0)) as run:
            dav.send_once(settings)
        _, path, data = upload.call_args.args
        self.assertRegex(Path(path).name, r'^pulse_\d{8}_\d{6}_10_0_0_45\.md$')
        report = check.parse_report(Path(path), data.decode('utf-8'))
        command = run.call_args.args[0]
        for message in (command[command.index('--caption') + 1], check.render([report], [])):
            self.assertIn('📝 메모: 서울\n\n서버실\n점검\n금요일', message)
            self.assertNotIn('제외', message)

    def test_failures_are_nonfatal(self):
        for failure in (FileNotFoundError(), subprocess.TimeoutExpired('telegram-send', 1)):
            with self.subTest(failure=failure), patch.object(dav.subprocess, 'run', side_effect=failure):
                self.assertEqual(dav.send_telegram_report({'telegram': {'enabled': True}}, 'report', 'pulse.md')['status'], 'failed')
        with patch.object(dav.subprocess, 'run', return_value=Mock(returncode=1)):
            self.assertEqual(dav.send_telegram_report({'telegram': {'enabled': True}}, 'report', 'pulse.md')['status'], 'failed')

    def test_both_report_types_upload_and_send_once_for_multiple_targets(self):
        for sender in (dav.send_once, dav.send_iptime_list):
            with self.subTest(sender=sender.__name__), \
                 patch.object(dav, 'validate_settings', return_value=[]), \
                 patch.object(dav, 'load_state', return_value={}), \
                 patch.object(dav, 'save_state'), \
                 patch.object(dav, 'boot_marker', return_value='boot'), \
                 patch.object(dav, 'collect_snapshot', return_value={'uptime_minutes': 5}), \
                 patch.object(dav, 'format_markdown', return_value='report'), \
                 patch.object(dav, 'get_iptime_report', return_value='iptime'), \
                 patch.object(dav, 'format_iptime_markdown', return_value='report'), \
                 patch.object(dav, 'build_host_remote_dirs', return_value=['host/a', 'host/b']), \
                 patch.object(dav, 'upload_remote_file', return_value=[]) as upload, \
                 patch.object(dav, 'prune_old_remote_files', return_value=[]), \
                 patch.object(dav, 'send_telegram_report', return_value={'status': 'failed'}) as telegram:
                result = sender(dav.default_settings())
                self.assertEqual(upload.call_count, 2)
                expected = [unittest.mock.ANY, 'report', result['file_name']]
                if sender is dav.send_once:
                    expected.append(unittest.mock.ANY)
                telegram.assert_called_once_with(*expected)
                self.assertEqual(result['telegram']['status'], 'failed')
                self.assertEqual(len(result['remote_paths']), 2)


if __name__ == '__main__':
    unittest.main()
