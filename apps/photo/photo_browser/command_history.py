"""Shared server/CLI command history; recorded text is never executed."""
from collections import deque
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import sys

HISTORY_LIMIT = 100

SECRET = re.compile(r'(?:token|password|passwd|secret|api[-_]?key)', re.I)
VALUE = r'''(?:"(?:\\.|[^"\\])*"|'[^']*'|[^;\s]+)'''
ASSIGNMENT = re.compile(r'\b([A-Za-z_][A-Za-z_0-9]*\s*=\s*)(' + VALUE + ')')
OPTION = re.compile(r'(--[A-Za-z][\w-]*)([=\s]+)(' + VALUE + ')')


def redact_shell(text):
    text = ASSIGNMENT.sub(lambda m: m[1] + "'<redacted>'" if SECRET.search(m[1]) else m[0], text)
    return OPTION.sub(lambda m: m[1] + m[2] + "'<redacted>'" if SECRET.search(m[1]) else m[0], text)


def capture_command(arguments, script):
    argv = [sys.executable, str(Path(script).resolve()), *map(str, arguments)]
    hide = False
    safe = []
    for value in argv:
        if hide:
            safe.append('<redacted>'); hide = False; continue
        key, sep, _ = value.partition('=')
        if value.startswith('--') and SECRET.search(key):
            safe.append(key + '=<redacted>' if sep else key)
            hide = not sep
        else:
            safe.append(value)
    try: cwd = os.getcwd()
    except OSError: cwd = None
    command = shlex.join(safe)
    result = {'argv': safe, 'command_posix': command,
              'replay_posix': ('cd ' + shlex.quote(cwd) + ' && ' + command) if cwd else command, 'cwd': cwd,
              'shell_command_source': 'not_available'}
    # Consume explicit per-process input so child commands cannot inherit it.
    raw = os.environ.pop('PHOTO_BROWSER_SHELL_COMMAND', '')
    source = os.environ.pop('PHOTO_BROWSER_SHELL_COMMAND_SOURCE', 'environment')
    if raw:
        result.update(shell_command=redact_shell(raw)[:16384],
                      shell_command_source=source if source == 'bash_history' else 'environment',
                      shell_command_truncated=len(raw) > 16384)
    return result


def history_directory(db):
    db = Path(db).expanduser().resolve()
    return db.with_name(db.name + '.runtime-logs') if db.name else db / 'runtime-logs'


def _read_log_commands(db, limit=HISTORY_LIMIT):
    if not 1 <= limit <= HISTORY_LIMIT: raise ValueError('조회 개수는 1~100이어야 합니다.')
    directory = history_directory(db)
    result = []
    if directory.is_dir():
        for path in sorted(directory.glob('????-??-??.jsonl'), reverse=True):
            recent = deque(maxlen=limit - len(result))
            with path.open('r', encoding='utf-8', errors='replace') as stream:
                while True:
                    line = stream.readline(1024 * 1024 + 1)
                    if not line: break
                    if len(line) > 1024 * 1024:
                        while line and not line.endswith('\n'): line = stream.readline(65536)
                        continue
                    try: row = json.loads(line)
                    except ValueError: continue
                    if not isinstance(row, dict) or row.get('event') != 'start' or row.get('kind') not in {'cli', 'server'}: continue
                    command = row.get('command')
                    if not isinstance(command, dict) or not command.get('command_posix'): continue
                    recent.append({key: row.get(key) for key in ('time', 'id', 'kind', 'name', 'pid')} | {'command': command})
            result.extend(reversed(recent))
            if len(result) >= limit: break
    return {'directory': str(directory), 'items': result}


def remember_command(db, row):
    """Retain at most 100 commands; serialize writers with a short SQLite lock."""
    directory = history_directory(db)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / 'command-history.sqlite'
    connection = sqlite3.connect(str(path), timeout=2)
    try:
        connection.execute('BEGIN IMMEDIATE')
        connection.execute('CREATE TABLE IF NOT EXISTS commands('
                           'seq INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, value TEXT NOT NULL)')
        if connection.execute('SELECT 1 FROM commands LIMIT 1').fetchone() is None:
            # Preserve the most recent existing records when enabling retention.
            for item in reversed(_read_log_commands(db)['items']):
                if item.get('id') is not None:
                    connection.execute('INSERT OR IGNORE INTO commands(id,value) VALUES (?,?)',
                                       (item['id'], json.dumps(item, ensure_ascii=False)))
        item = {key: row.get(key) for key in ('time', 'id', 'kind', 'name', 'pid', 'command')}
        connection.execute('INSERT OR IGNORE INTO commands(id,value) VALUES (?,?)',
                           (row['id'], json.dumps(item, ensure_ascii=False)))
        connection.execute('DELETE FROM commands WHERE seq NOT IN '
                           '(SELECT seq FROM commands ORDER BY seq DESC LIMIT ?)', (HISTORY_LIMIT,))
        connection.commit()
    finally:
        # Connection context managers commit/rollback but do not close.
        connection.close()


def read_commands(db, limit=HISTORY_LIMIT):
    if not 1 <= limit <= HISTORY_LIMIT: raise ValueError('조회 개수는 1~100이어야 합니다.')
    directory = history_directory(db)
    path = directory / 'command-history.sqlite'
    if not path.exists(): return _read_log_commands(db, limit)
    try:
        connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)
        try:
            items = [json.loads(value) for (value,) in connection.execute(
                'SELECT value FROM commands ORDER BY seq DESC LIMIT ?', (limit,))]
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise ValueError('명령 히스토리를 읽을 수 없습니다: ' + str(exc)) from exc
    return {'directory': str(directory), 'items': items}


def print_commands(db, limit=HISTORY_LIMIT, output_format='text', empty_notice=True):
    """Shared read-only history display for both executable entry points."""
    try:
        history = read_commands(db, limit)
    except (OSError, ValueError) as exc:
        print('실행 명령 조회 오류: ' + str(exc), file=sys.stderr)
        return 1
    if empty_notice and not history['items']:
        print('저장된 실행 명령이 없습니다. 명령 기록 기능 적용 후 실행한 내역부터 조회할 수 있습니다.', file=sys.stderr)
    if output_format in {'text', 'shell'}:
        for item in history['items']:
            command = item['command']
            line = command.get('replay_posix', command['command_posix'])
            if output_format == 'text':
                started = item.get('time') or '시각 기록 없음'
                line = f'[{started}] {line}'
                line = line.replace('\r', r'\r').replace('\n', r'\n')
            print(line)
    else:
        print(json.dumps(history, ensure_ascii=False, indent=2))
    return 0
