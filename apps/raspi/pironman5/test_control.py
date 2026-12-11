import unittest
from unittest.mock import Mock, patch

import control


class BlinkTests(unittest.TestCase):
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
