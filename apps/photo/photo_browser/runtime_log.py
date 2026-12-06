"""Daily process and command records next to the library database."""
import json
import os
import signal
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import psutil


def snapshot():
    values = {}
    try:
        process = psutil.Process()
        cpu = process.cpu_times()
        values.update(process_cpu_seconds=cpu.user + cpu.system,
                      process_ram_bytes=process.memory_info().rss,
                      host_ram_percent=psutil.virtual_memory().percent)
        network = psutil.net_io_counters()
        if network:
            values.update(host_rx_bytes=network.bytes_recv, host_tx_bytes=network.bytes_sent)
    except (OSError, psutil.Error):
        pass
    return values


class Activity:
    def __init__(self, db, kind, name, activity_id=None, command=None):
        db = Path(db).expanduser().resolve()
        self.directory = db.with_name(db.name + '.runtime-logs') if db.name else db / 'runtime-logs'
        self.fields = dict(kind=kind, name=name, id=activity_id or uuid.uuid4().hex, pid=os.getpid())
        if command is not None: self.fields['command'] = command
        self.started = time.monotonic()
        self.initial = snapshot()
        self.code = 0
        self.result = None
        self.error = None
        self.db = db
        self.write('start', self.initial)
        from library import json_activity
        self.json_delta = 0
        self.token = json_activity.set(self)

    def write(self, event, values):
        now = datetime.now().astimezone()
        row = dict(self.fields, event=event, time=now.isoformat(), **values)
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            path = self.directory / (now.date().isoformat() + '.jsonl')
            with open(path, 'ab', buffering=0) as stream:
                stream.write((json.dumps(row, ensure_ascii=False) + '\n').encode())
        except OSError as exc:
            print(f'실행 로그 기록 오류: {exc}', file=sys.stderr)
        if event == 'start' and self.fields['kind'] in {'cli', 'server'} and self.fields.get('command'):
            from command_history import remember_command
            import sqlite3
            try:
                remember_command(self.db, row)
            except (OSError, ValueError, sqlite3.Error) as exc:
                print(f'명령 히스토리 저장 오류: {exc}', file=sys.stderr)

    def finish(self, reason):
        from library import json_activity
        json_activity.reset(self.token)
        elapsed = time.monotonic() - self.started
        values = snapshot()
        for field in ('host_rx_bytes', 'host_tx_bytes', 'process_cpu_seconds'):
            if field in self.initial and field in values:
                diff = values[field] - self.initial[field]
                if diff >= 0:
                    values[field + '_delta'] = diff
        if elapsed and 'process_cpu_seconds_delta' in values:
            values['process_cpu_percent'] = round(100 * values['process_cpu_seconds_delta'] / elapsed, 2)
        values.update(db_json_write_delta_bytes=self.json_delta, duration_seconds=round(elapsed, 3), reason=reason, code=self.code)
        if self.result is not None:
            values['result'] = self.result
        if self.error is not None:
            values['error'] = self.error
        self.write('end', values)
        return values


@contextmanager
def execution(db, kind, name, *, notify=None, command=None):
    activity = Activity(db, kind, name, command=command)
    reason = 'normal'
    previous = {}

    def stop(signum, frame):
        raise SystemExit(128 + signum)

    try:
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGINT, signal.SIGTERM):
                previous[sig] = signal.signal(sig, stop)
        yield activity
    except BaseException as exc:
        activity.code = (exc.code if isinstance(exc, SystemExit) else
                         130 if isinstance(exc, KeyboardInterrupt) else 1)
        if isinstance(exc, Exception):
            activity.error = str(exc)
        raise
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        if activity.code:
            reason = {130: 'ctrl_c', 143: 'sigterm'}.get(activity.code, 'error')
            if activity.code == 2 and (activity.result or {}).get('status') in {'partial', 'partial_apply', 'partial_refresh'}:
                reason = 'partial'
        values = activity.finish(reason)
        if notify is not None:
            try:
                notify(activity.fields, values)
            except Exception as exc:
                activity.write('notification_failed', {'error_type': type(exc).__name__})
                print('Telegram 종료 알림 전송에 실패했습니다. 실행 로그를 확인하세요.', file=sys.stderr)
