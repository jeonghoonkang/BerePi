"""Raspberry Pi undervoltage monitor and PulseDAV status probe."""
from __future__ import annotations

import argparse
import logging
import re
import subprocess
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from time_utils import SEOUL


LOG_PATH = Path(__file__).with_name("power_check.log")
POLL_SECONDS = 10
NORMAL_SECONDS = 30 * 60
LOW = 0x1
LOW_HISTORY = 0x10000


def is_pi() -> bool:
    try:
        return b"Raspberry Pi" in Path("/proc/device-tree/model").read_bytes()
    except OSError:
        return False


def read_flags() -> int | None:
    try:
        output = subprocess.check_output(
            ["vcgencmd", "get_throttled"], timeout=3, stderr=subprocess.DEVNULL
        )
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.fullmatch(rb"throttled=0x([0-9a-fA-F]+)", output.strip())
    return int(match[1], 16) if match else None


def describe(flags: int | None) -> str:
    if flags is None:
        return "전원 확인 불가 (vcgencmd 설치 및 권한 확인)"
    if flags & LOW:
        status = "저전압 경고: 예기치 않은 종료 위험, 어댑터와 케이블 점검 필요"
    elif flags & LOW_HISTORY:
        status = "현재 저전압 없음, 이번 부팅 이후 저전압 이력 있음"
    else:
        status = "저전압 감지 내역 없음"
    return f"{status} (get_throttled={flags:#x})"


def power_report() -> str:
    return describe(read_flags()) if is_pi() else ""


def monitor(logger: logging.Logger, once: bool = False) -> None:
    previous = None
    last_log = None
    last_low = False
    while True:
        start = time.monotonic()
        flags = read_flags()
        state = None if flags is None else flags & (LOW | LOW_HISTORY)
        low = bool(state and state & LOW)
        if (last_log is None or state != previous or low
                or (flags is None and last_low) or start - last_log >= NORMAL_SECONDS):
            message = describe(flags)
            if flags is not None and last_low and not low:
                message = "저전압 해소: " + message
            logger.info("%s %s", datetime.now(SEOUL).strftime("%Y-%m-%d %H:%M:%S KST"), message)
            last_log = start
        previous = state
        if flags is not None:
            last_low = low
        if once:
            return
        time.sleep(max(0, start + POLL_SECONDS - time.monotonic()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="한 번만 확인하고 기록")
    args = parser.parse_args()
    if not is_pi():
        parser.error("Raspberry Pi 모델을 확인할 수 없습니다.")
    logging.basicConfig(level=logging.INFO, format="%(message)s", handlers=[
        RotatingFileHandler(LOG_PATH, maxBytes=2_000_000, backupCount=3, encoding="utf-8"),
        logging.StreamHandler(),
    ])
    monitor(logging.getLogger("power"), args.once)
