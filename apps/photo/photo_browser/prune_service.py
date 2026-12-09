"""Run one offline maintenance command, then restore the recorded local server."""
import argparse
from contextlib import ExitStack
from datetime import datetime
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

import psutil

from db_locks import exclusive_file_lock, LockBusyError
from server_control import RUNTIME, REQUEST, history, load_record, lock_available


def live_record(record):
    try:
        process = psutil.Process(record['pid'])
        return (abs(process.create_time() - record['process_started_at']) < .01
                and process.is_running() and process.status() != psutil.STATUS_ZOMBIE)
    except (psutil.Error, KeyError, TypeError):
        return False


def launch_snapshot(db):
    """Read the saved command; keep environment values in this process only."""
    db = Path(db).expanduser().resolve()
    if not db.is_dir(): raise ValueError('DB 디렉토리가 없습니다.')
    record = load_record(db / RUNTIME)
    if record is None:
        rows = history(db)
        record = rows[-1] if rows else None
    if not isinstance(record, dict) or record.get('db') != str(db) or record.get('state') not in {'running', 'stopped'}:
        raise ValueError('대상 DB의 서버 실행 기록이 없습니다. 수정된 코드로 서버를 한 번 실행하거나 --no-restart-server를 사용하세요.')
    command, cwd = record.get('launch_command'), record.get('cwd')
    if (not isinstance(command, list) or not command or any(not isinstance(arg, str) or '\0' in arg for arg in command)
            or not isinstance(cwd, str) or not Path(cwd).is_dir() or not Path(command[0]).is_file()):
        raise ValueError('재시작할 Python 명령 기록이 없습니다. 수정된 코드로 서버를 한 번 재실행하거나 --no-restart-server를 사용하세요.')
    environment = dict(os.environ)
    if not lock_available(db):
        # Both process creation time and command identify the live owner. A PID
        # from an old history record alone is never sufficient.
        try:
            process = psutil.Process(record['pid'])
            born = record.get('process_started_at')
            if (record.get('state') != 'running' or not isinstance(born, (float, int))
                    or abs(process.create_time() - born) > .01
                    or process.cmdline()[1:] != command[1:]
                    or Path(process.cwd()).resolve() != Path(cwd).resolve()):
                raise ValueError('서버 실행 기록과 실제 프로세스가 일치하지 않습니다. 정리를 시작하지 않습니다.')
            environment = process.environ()
        except (psutil.Error, KeyError) as exc:
            raise ValueError('서버 실행 환경을 읽지 못했습니다. 같은 로컬 사용자로 실행하세요.') from exc
    environment['PHOTO_BROWSER_DB'] = str(db)
    return {'db': db, 'command': list(command), 'cwd': cwd, 'environment': environment,
            'instance_id': record.get('instance_id')}


def restore_server(snapshot, timeout=120, stream=None):
    stream = sys.stderr if stream is None else stream
    db = snapshot['db']
    deadline = time.monotonic() + timeout
    while True:
        current = load_record(db / RUNTIME)
        request = load_record(db / REQUEST)
        stopping = (current and request and request.get('instance_id') == current.get('instance_id')
                    and request.get('action') == 'stop_for_maintenance')
        if not lock_available(db):
            if current and current.get('db') == str(db) and current.get('state') == 'running' and not stopping and live_record(current):
                print(f"서버가 이미 실행 중입니다 (PID {current.get('pid')}). 중복 실행하지 않습니다.", file=stream, flush=True)
                return {'status': 'already_running', 'pid': current.get('pid')}
        else:
            try:
                # Wait for saved shutdown and any interrupted writer to release
                # ownership before launching another process.
                with ExitStack() as stack:
                    stack.enter_context(exclusive_file_lock(db / '.server.lock'))
                    stack.enter_context(exclusive_file_lock(db / '.write.lock'))
                    from source_health import audit_lock
                    stack.enter_context(audit_lock(db))
                break
            except (LockBusyError, OSError):
                pass
        if time.monotonic() >= deadline:
            raise ValueError('서버 종료 또는 DB 쓰기 잠금 해제를 확인하지 못해 재시작하지 않았습니다.')
        time.sleep(.2)
    if current and current.get('instance_id') != snapshot['instance_id']:
        raise ValueError('정리 중 서버 실행 기록이 바뀌었습니다. 새 명령을 추측하지 않고 재시작을 중단합니다.')
    directory = db.with_name(db.name + '.runtime-logs') / 'server-restarts'
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    log = directory / (datetime.now().strftime('%Y-%m-%d_%H%M%S_%f') + '.log')
    options = {'start_new_session': True} if os.name != 'nt' else {
        'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
    with log.open('xb') as output:
        process = subprocess.Popen(snapshot['command'], cwd=snapshot['cwd'], env=snapshot['environment'],
                                   stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                   close_fds=True, **options)
    print(f'Photo Browser 재시작: PID {process.pid} · 로그 {log}', file=stream, flush=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        record = load_record(db / RUNTIME)
        if (record and record.get('db') == str(db) and record.get('state') == 'running'
                and record.get('instance_id') != snapshot['instance_id'] and not lock_available(db)):
            threading.Thread(target=process.wait, name='photo-restored-server-reaper', daemon=True).start()
            print(f"Photo Browser 실행 확인: {record.get('host')}:{record.get('port')} · PID {record.get('pid')}",
                  file=stream, flush=True)
            return {'status': 'started', 'pid': record.get('pid'), 'log': str(log)}
        if process.poll() is not None:
            raise ValueError(f'Photo Browser 시작 실패 (종료 코드 {process.returncode}). 로그: {log}')
        time.sleep(.2)
    threading.Thread(target=process.wait, name='photo-restored-server-reaper', daemon=True).start()
    raise ValueError(f'{timeout:g}초 안에 서버 준비를 확인하지 못했습니다. 시작 프로세스는 유지됩니다. 로그: {log}')


def run_maintenance(db, command, timeout=120, stream=None):
    """Return the maintenance exit code after service restoration, even on error."""
    stream = sys.stderr if stream is None else stream
    db = Path(db).expanduser().resolve()
    with exclusive_file_lock(db / '.prune-service.lock'):
        snapshot = launch_snapshot(db)  # Fail before stopping a server without a usable command.
        print('정리 종료 후 이전 명령으로 Photo Browser를 다시 시작합니다.', file=stream, flush=True)
        process = None
        interrupted = [None]
        handlers = {}
        def handle(signum, frame):
            interrupted[0] = signum
            # Terminal Ctrl+C already reaches the shell and its Python child.
            # SIGTERM sent only to the supervisor must also request a saved stop.
            if signum == signal.SIGTERM and process is not None and os.name != 'nt':
                try:
                    children = psutil.Process(process.pid).children(recursive=True)
                    for child in reversed(children): child.send_signal(signal.SIGINT)
                    process.send_signal(signal.SIGINT)
                except (OSError, psutil.Error):
                    pass
        try:
            for signum in (signal.SIGINT, signal.SIGTERM):
                handlers[signum] = signal.signal(signum, handle)
            process = subprocess.Popen(command)
            code = process.wait()
            if interrupted[0] is not None:
                code = 128 + interrupted[0]
        finally:
            try:
                # Popen failures and normal/partial/cancelled/error exits all try
                # to restore service. A busy write lock prevents early startup.
                restore_server(snapshot, timeout, stream)
            except (OSError, ValueError) as exc:
                print(f'Photo Browser 자동 재시작 실패: {exc}', file=stream, flush=True)
                if 'code' in locals() and code in {0, 2}: code = 1
            finally:
                for signum, previous in handlers.items(): signal.signal(signum, previous)
        return code


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', required=True)
    parser.add_argument('--timeout', type=int, default=120)
    parser.add_argument('--bash', required=True)
    parser.add_argument('--script', required=True)
    parser.add_argument('arguments', nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if not 1 <= args.timeout <= 86400: parser.error('서버 시작 대기는 1~86400초입니다.')
    arguments = args.arguments[1:] if args.arguments[:1] == ['--'] else args.arguments
    try:
        return run_maintenance(args.db, [args.bash, args.script, *arguments, '--no-restart-server'], args.timeout)
    except (OSError, ValueError) as exc:
        print(f'서버 복구 준비 실패: {exc}', file=sys.stderr, flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
