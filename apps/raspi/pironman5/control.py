#!/usr/bin/env python3
"""Blink the standard Pironman 5's four WS2812 RGB LEDs via SPI0 MOSI."""

import argparse
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


SERVICE = 'pironman5.service'
LED_COUNT = 4


def frame(color):
    """Encode GRB at 2.4 MHz: zero=100, one=110, plus >80 us reset."""
    red, green, blue = color
    bits = ''.join('110' if byte & (1 << bit) else '100'
                   for byte in (green, red, blue) * LED_COUNT
                   for bit in range(7, -1, -1))
    return [0] * 32 + [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)] + [0] * 32


def systemctl(*args):
    return subprocess.run(['systemctl', *args, SERVICE], check=True, timeout=20)


def blink(spidev):
    active = subprocess.run(
        ['systemctl', 'is-active', '--quiet', SERVICE], timeout=10).returncode
    if active not in (0, 3, 4):
        raise RuntimeError('pironman5 서비스 상태를 확인할 수 없습니다.')
    spi = spidev.SpiDev()
    opened = False
    try:
        if active == 0:
            print('pironman5 서비스를 잠시 중지합니다.', flush=True)
            systemctl('stop')
        spi.open(0, 0)
        opened = True
        spi.max_speed_hz = 2_400_000
        spi.mode = 0
        spi.writebytes(frame((0, 0, 0)))
        time.sleep(0.3)
        for index in range(3):
            spi.writebytes(frame((32, 32, 32)))
            print(f'LED 깜빡임 {index + 1}/3', flush=True)
            time.sleep(0.4)
            spi.writebytes(frame((0, 0, 0)))
            time.sleep(0.4)
    finally:
        # Restart cooling/display control even if SPI cleanup fails.
        try:
            if opened:
                try:
                    spi.writebytes(frame((0, 0, 0)))
                finally:
                    spi.close()
        finally:
            if active == 0:
                systemctl('start')
                print('pironman5 서비스를 다시 시작했습니다.', flush=True)


def interrupted(signum, stack):
    raise KeyboardInterrupt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--blink', action='store_true', required=True,
                        help='Pironman 5 RGB LED 4개를 흰색으로 3번 깜빡입니다.')
    parser.parse_args(argv)
    if sys.platform != 'linux' or not hasattr(os, 'geteuid') or os.geteuid() != 0:
        print('Raspberry Pi에서 sudo python3 control.py --blink 로 실행하세요.', file=sys.stderr)
        return 1
    if not Path('/dev/spidev0.0').exists():
        print('/dev/spidev0.0이 없습니다. raspi-config에서 SPI를 활성화하세요.', file=sys.stderr)
        return 1
    try:
        import spidev
    except ImportError:
        print('sudo apt install python3-spidev 로 의존성을 설치하세요.', file=sys.stderr)
        return 1
    previous = signal.signal(signal.SIGTERM, interrupted)
    try:
        blink(spidev)
    except KeyboardInterrupt:
        print('깜빡임을 중단했습니다.', file=sys.stderr)
        return 130
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f'LED 제어 실패: {exc}', file=sys.stderr)
        return 1
    finally:
        signal.signal(signal.SIGTERM, previous)
    return 0


if __name__ == '__main__':
    sys.exit(main())
