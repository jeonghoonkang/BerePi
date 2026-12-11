import unittest
from unittest.mock import Mock, patch

import control


class BlinkTests(unittest.TestCase):
    def test_temperature_thresholds(self):
        for temperature, speed in ((49.9, 0), (50, 30), (60, 50), (67.5, 70), (75, 100)):
            with self.subTest(temperature=temperature), \
                 patch.object(control, 'read_temperature', return_value=temperature), \
                 patch('builtins.print') as output:
                control.check_temperature()
                self.assertIn(f'속도 {speed}%', output.call_args_list[1].args[0])
                self.assertIn('가동' if temperature >= 67.5 else '정지', output.call_args_list[2].args[0])

    def test_check_cli_without_root_or_spi(self):
        with patch.object(control, 'read_temperature', return_value=40), \
             patch.object(control.subprocess, 'run') as run, patch('builtins.print') as output:
            self.assertEqual(control.main(['--check-temp', '--gpio-fan-mode', '0']), 0)
            self.assertIn('가동', output.call_args_list[2].args[0])
            run.assert_not_called()

    def test_sensor_errors(self):
        for error in (OSError('sensor missing'), ValueError('invalid')):
            with patch.object(control, 'read_temperature', side_effect=error), patch('builtins.print'):
                self.assertEqual(control.main(['--check-temp']), 1)

    def test_sensor_units_and_invalid_values(self):
        with patch.object(control.Path, 'read_text', return_value='48700\n'):
            self.assertEqual(control.read_temperature(), 48.7)
        for value in ('nan', 'inf', '-1000', 'broken'):
            with patch.object(control.Path, 'read_text', return_value=value), self.assertRaises(ValueError):
                control.read_temperature()

    def test_three_flashes_and_service_restoration(self):
        module = Mock()
        spi = module.SpiDev.return_value
        with patch.object(control.subprocess, 'run', return_value=Mock(returncode=0)) as run, \
             patch.object(control.time, 'sleep'), patch('builtins.print'):
            control.blink(module)
        frames = [call.args[0] for call in spi.writebytes.call_args_list]
        self.assertEqual(frames.count(control.frame((32, 32, 32))), 3)
        self.assertEqual(frames[-1], control.frame((0, 0, 0)))
        self.assertEqual(run.call_args.args[0], ['systemctl', 'start', control.SERVICE])
        spi.close.assert_called_once()

    def test_spi_failure_still_restores_service(self):
        module = Mock()
        module.SpiDev.return_value.open.side_effect = OSError('SPI failure')
        with patch.object(control.subprocess, 'run', return_value=Mock(returncode=0)) as run, \
             patch('builtins.print'), self.assertRaises(OSError):
            control.blink(module)
        self.assertEqual(run.call_args.args[0], ['systemctl', 'start', control.SERVICE])

    def test_inactive_service_stays_inactive(self):
        with patch.object(control.subprocess, 'run', return_value=Mock(returncode=3)) as run, \
             patch.object(control.time, 'sleep'), patch('builtins.print'):
            control.blink(Mock())
        self.assertEqual(run.call_count, 1)

    def test_encoding(self):
        encoded = control.frame((255, 0, 0))
        self.assertEqual(encoded[32:41], [0x92, 0x49, 0x24, 0xdb, 0x6d, 0xb6, 0x92, 0x49, 0x24])


if __name__ == '__main__':
    unittest.main()
