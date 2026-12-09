"""Run Photo Browser's Python and Node tests with the same entry point in CI."""
import argparse
from collections import deque
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import psutil


APP = Path(__file__).resolve().parents[1]


def positive(value):
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError('시간 제한은 양의 정수 초 단위입니다.')
    if number < 1: raise argparse.ArgumentTypeError('시간 제한은 1초 이상이어야 합니다.')
    return number


def test_environment(root):
    # Only child processes receive this sandbox. Never change the operator's
    # environment or allow a default DB/history path to point at real data.
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(('PHOTO_BROWSER_', 'TELEGRAM_'))}
    home = root / 'home'
    home.mkdir()
    env.update(PYTHONUTF8='1', PYTHONIOENCODING='utf-8', HOME=str(home), USERPROFILE=str(home),
               PHOTO_BROWSER_DB=str(root / 'db'), PHOTO_BROWSER_ROOT=str(root), PHOTO_BROWSER_START=str(root))
    return env


def kill_owned_tree(process):
    """Stop only descendants of the test process we launched."""
    try:
        children = psutil.Process(process.pid).children(recursive=True)
    except psutil.Error:
        children = []
    for child in reversed(children):
        try: child.kill()
        except psutil.Error: pass
    try: process.kill()
    except OSError: pass
    process.wait()


def run_command(name, command, timeout, env, report_dir):
    log = report_dir / (name + '.log')
    result = {'name': name, 'command': command, 'log': str(log), 'timeout_seconds': timeout}
    started = time.monotonic()
    print(f'[RUN] {name} · timeout {timeout}s · {log}', flush=True)
    with log.open('w', encoding='utf-8') as output:
        try:
            process = subprocess.Popen(command, cwd=APP, env=env, stdin=subprocess.DEVNULL,
                                       stdout=output, stderr=subprocess.STDOUT)
        except OSError as exc:
            output.write(str(exc))
            result.update(status='failed', exit_code=1, error=str(exc))
        else:
            try:
                code = process.wait(timeout=timeout)
                result.update(status='passed' if code == 0 else 'failed', exit_code=code)
            except subprocess.TimeoutExpired:
                kill_owned_tree(process)
                result.update(status='timeout', exit_code=124)
            except KeyboardInterrupt:
                kill_owned_tree(process)
                result.update(status='interrupted', exit_code=130)
    result['duration_seconds'] = round(time.monotonic() - started, 3)
    print(f'[{result["status"].upper()}] {name} · {result["duration_seconds"]}s', flush=True)
    if result['status'] != 'passed':
        with log.open(encoding='utf-8', errors='replace') as source:
            print(''.join(deque(source, maxlen=60))[-12000:], flush=True)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--suite', choices=['all', 'python', 'javascript'], default='all')
    parser.add_argument('--python-timeout', type=positive, default=900, help='Python 전체 테스트 제한 초 (기본 900)')
    parser.add_argument('--javascript-timeout', type=positive, default=60, help='각 JavaScript 파일 제한 초 (기본 60)')
    parser.add_argument('--report-dir', type=Path, default=APP / '.test-results', help='JSON 결과와 실행 로그 디렉토리')
    args = parser.parse_args(argv)
    report_dir = args.report_dir.expanduser().resolve()
    report_dir.mkdir(parents=True, exist_ok=True)
    report = {'started_at': datetime.now(timezone.utc).isoformat(), 'suite': args.suite, 'status': 'running', 'results': []}
    report_path = report_dir / 'summary.json'
    def save():
        report['failed'] = any(row['status'] != 'passed' for row in report['results'])
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    save()
    with tempfile.TemporaryDirectory(prefix='photo-browser-tests-') as directory:
        env = test_environment(Path(directory))
        jobs = []
        if args.suite in {'all', 'python'}:
            if not any(APP.glob('test*.py')):
                report['results'].append({'name': 'python', 'status': 'failed', 'exit_code': 1,
                                          'error': 'Python 테스트 파일을 찾지 못했습니다.'})
                save()
            else:
                jobs.append(('python', [sys.executable, '-m', 'unittest', 'discover', '-s', '.', '-p', 'test*.py', '-v'], args.python_timeout))
        if args.suite in {'all', 'javascript'}:
            node = shutil.which('node')
            paths = sorted(APP.glob('test*.js'))
            if not node or not paths:
                error = 'Node.js가 필요합니다.' if not node else 'JavaScript 테스트 파일을 찾지 못했습니다.'
                report['results'].append({'name': 'javascript', 'status': 'failed', 'exit_code': 1, 'error': error})
                print(error, file=sys.stderr, flush=True)
                save()
            else:
                jobs.extend((path.stem, [node, str(path)], args.javascript_timeout) for path in paths)
        for name, command, timeout in jobs:
            result = run_command(name, command, timeout, env, report_dir)
            report['results'].append(result)
            save()
            if result['status'] == 'interrupted': break
    report['finished_at'] = datetime.now(timezone.utc).isoformat()
    report['status'] = ('interrupted' if any(row['status'] == 'interrupted' for row in report['results'])
                        else 'failed' if any(row['status'] != 'passed' for row in report['results']) else 'passed')
    save()
    print(f'결과: {report_path}', flush=True)
    if any(row['status'] == 'interrupted' for row in report['results']): return 130
    return 1 if report['failed'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
