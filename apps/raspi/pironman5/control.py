#!/usr/bin/env python3
"""Pironman 5 RGB LED 제어 및 CPU 온도 기반 팬 권장 상태 확인."""

import argparse
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


SERVICE = 'pironman5.service'
LED_COUNT = 4
GPIO_FAN_MODES = {0: ('Always On', None), 1: ('Performance', 50),
                  2: ('Cool', 60), 3: ('Balanced', 67.5), 4: ('Quiet', 70)}


def read_temperature():
    temperature = float(Path('/sys/class/thermal/thermal_zone0/temp').read_text().strip()) / 1000
    if not math.isfinite(temperature) or not 0 <= temperature <= 150:
        raise ValueError('CPU 온도 센서 값이 유효하지 않습니다.')
    return temperature


def check_temperature(gpio_fan_mode=3):
    temperature = read_temperature()
    speed = next((speed for threshold, speed in
                  ((75, 100), (67.5, 70), (60, 50), (50, 30))
                  if temperature >= threshold), 0)
    mode, threshold = GPIO_FAN_MODES[gpio_fan_mode]
    gpio_on = threshold is None or temperature >= threshold
    print(f'현재 CPU 온도: {temperature:.1f} °C')
    print(f'CPU FAN 권장: {"가동" if speed else "정지"} (기본 팬 곡선 속도 {speed}%)')
    criterion = '항상 가동' if threshold is None else f'{threshold:g} °C 이상 가동'
    print(f'케이스 GPIO FAN 권장: {"가동" if gpio_on else "정지"} '
          f'(판단 모드: {mode}, {criterion})')
    print('온도 기준 권장 결과입니다. 실제 회전 상태는 측정하지 않으며 팬 제어는 변경하지 않습니다.')
    print('사용자 팬 곡선·히스테리시스 및 실제 서비스 모드에 따라 동작은 다를 수 있습니다.')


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
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument('--blink', action='store_true',
                        help='Pironman 5 RGB LED 4개를 흰색으로 3번 깜빡입니다.')
    actions.add_argument('--check-temp', action='store_true', help='CPU 온도와 팬 가동/정지 권장 상태 출력')
    parser.add_argument('--gpio-fan-mode', type=int, choices=GPIO_FAN_MODES, default=None,
                        help='온도 판단용 케이스 팬 모드 0~4 (생략 시 Balanced=3 가정)')
    args = parser.parse_args(argv)
    if args.gpio_fan_mode is not None and not args.check_temp:
        parser.error('--gpio-fan-mode는 --check-temp와 함께 사용하세요.')
    if args.check_temp:
        try:
            if args.gpio_fan_mode is None:
                print('케이스 팬 모드는 Balanced(3)로 가정합니다. 실제 모드는 --gpio-fan-mode로 지정하세요.')
            check_temperature(3 if args.gpio_fan_mode is None else args.gpio_fan_mode)
        except (OSError, ValueError) as exc:
            print(f'온도 측정 실패: {exc}', file=sys.stderr)
            return 1
        return 0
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
