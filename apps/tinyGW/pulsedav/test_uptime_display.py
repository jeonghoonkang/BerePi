import unittest

import pulsedav


class UptimeDisplayTests(unittest.TestCase):
    def report(self, minutes, first=False, reboot=False, memo=""):
        settings = pulsedav.default_settings()
        settings['include'] = {}
        settings['metadata']['memo'] = memo
        snapshot = {
            'collected_at': '2026-10-10 12:00:00 KST',
            'hostname': 'test', 'os': 'Linux', 'uptime_minutes': minutes,
            'network': dict.fromkeys(
                ['internal_ip', 'public_ip', 'gateway', 'ddns_name', 'ssh_port'], ''),
        }
        return pulsedav.format_markdown(settings, snapshot, first, reboot)

    def test_node_memo_preserves_line_breaks_and_limits_report(self):
        report = self.report(60, memo="서울\r\n\r\n서버실\n점검\n금요일\n제외")
        self.assertIn("## 노드 메모\n\n    서울\n\n    서버실\n    점검\n    금요일", report)
        self.assertNotIn("제외", report)
        self.assertNotIn("## 노드 메모", self.report(60, memo="  \n "))

    def test_long_uptime_crosses_month_boundary(self):
        self.assertIn(
            'up 이후 44456분 (2026-09-09 15:04 KST부터, 30일 20시간 동작중)',
            self.report(44456),
        )

    def test_boot_message_variants_and_duration_boundaries(self):
        for minutes, duration in [(0, '0일 0시간'), (59, '0일 0시간'),
                                  (60, '0일 1시간'), (1440, '1일 0시간')]:
            for first, reboot, prefix in [(False, False, ''),
                                         (True, False, '부팅한 직후 전송, '),
                                         (True, True, 'reboot 시점 전송, ')]:
                with self.subTest(minutes=minutes, first=first, reboot=reboot):
                    report = self.report(minutes, first, reboot)
                    self.assertIn(f'상태 메세지: {prefix}up 이후 {minutes}분', report)
                    self.assertIn(f'{duration} 동작중)', report)


if __name__ == '__main__':
    unittest.main()
