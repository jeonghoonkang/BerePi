import unittest
from unittest.mock import Mock, patch

import Power_check as power
import pulsedav


class PowerTests(unittest.TestCase):
    def test_probe(self):
        with patch.object(power, "is_pi", return_value=True), patch.object(
            power.subprocess, "check_output",
            side_effect=[b"throttled=0x50005\n", b"throttled=0x10000",
                         b"throttled=0x4", b"invalid", FileNotFoundError()]
        ):
            self.assertIn("저전압 경고", power.power_report())
            self.assertIn("이력 있음", power.power_report())
            self.assertIn("내역 없음", power.power_report())
            self.assertIn("확인 불가", power.power_report())
            self.assertIn("확인 불가", power.power_report())
        with patch.object(power, "is_pi", return_value=False):
            self.assertEqual(power.power_report(), "")

    def test_recording_intervals(self):
        logger = Mock()
        samples = [0] * 181 + [0x10001, 0x10001, None, 0x10000, 0x10000]
        with patch.object(power, "read_flags", side_effect=samples), patch.object(
            power, "time"
        ) as clock:
            clock.monotonic.side_effect = (i * 10 for i in range(len(samples)+1) for _ in range(2))
            with self.assertRaises(StopIteration):
                power.monitor(logger)
        self.assertEqual(clock.sleep.call_count, len(samples))
        self.assertTrue(all(c.args == (10,) for c in clock.sleep.call_args_list))
        entries = [c.args[-1] for c in logger.info.call_args_list]
        self.assertEqual(len(entries), 6)
        self.assertEqual(entries[:2], [power.describe(0)] * 2)
        self.assertEqual(entries[2:4], [power.describe(0x10001)] * 2)
        self.assertIn("확인 불가", entries[4])
        self.assertIn("해소", entries[5])

    def test_markdown(self):
        settings = pulsedav.default_settings()
        settings["include"] = {}
        snapshot = {
            "hostname": "pi", "os": "Linux", "uptime_minutes": 5,
            "collected_at": "2026-12-26 10:00:00 KST", "power": power.describe(1),
            "network": dict.fromkeys(["internal_ip", "public_ip", "gateway", "ddns_name", "ssh_port"], ""),
        }
        self.assertIn("전원: 저전압 경고", pulsedav.format_markdown(settings, snapshot, False))
