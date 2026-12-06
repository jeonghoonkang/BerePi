"""Review effective prune parameters before opening a plan or stopping a server."""
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys


def history_path():
    return Path.home() / '.photo_browser' / 'refresh-history.sqlite3'


def effective_settings(args):
    settings = vars(args).copy()
    for name in ('command', 'history'):
        settings.pop(name, None)
    for name in ('db', 'from_plan', 'plan', 'root'):
        if settings.get(name):
            settings[name] = str(Path(settings[name]).expanduser().resolve())
    if settings.get('progress_log'):
        settings['progress_log'] = str(Path(settings['progress_log']).expanduser().absolute())
    return settings


def display(key, value):
    if value is None:
        return '전체' if key == 'max_files' else '자동'
    if isinstance(value, bool):
        return '예' if value else '아니요'
    return json.dumps(value, ensure_ascii=False)


def confirm_prune(args):
    operation = 'db-prune-count' if getattr(args, 'count_only', False) else args.command
    label = {'db-prune-plan': '정리 계획 생성', 'db-prune-apply': '과거 JSON 영구 삭제',
             'db-prune-refresh': '정리 계획 갱신', 'db-prune-count': 'JSON 개수 조회'}[operation]
    settings = effective_settings(args)
    filename = history_path()
    filename.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(filename)) as db:
        # Earlier versions only recorded refreshes. Serialize the one-time migration.
        db.execute('BEGIN IMMEDIATE')
        db.execute("""CREATE TABLE IF NOT EXISTS runs(
            id INTEGER PRIMARY KEY, started TEXT, db_path TEXT, settings TEXT,
            approved INTEGER, outcome TEXT, finished TEXT, operation TEXT NOT NULL)""")
        if 'operation' not in {row[1] for row in db.execute('PRAGMA table_info(runs)')}:
            db.execute("ALTER TABLE runs ADD COLUMN operation TEXT NOT NULL DEFAULT 'db-prune-refresh'")
        db.execute('CREATE INDEX IF NOT EXISTS by_operation ON runs(operation, approved, db_path, id)')
        db.commit()
        last = db.execute('SELECT db_path,settings,started FROM runs WHERE operation=? AND approved=1 '
                          'ORDER BY id DESC LIMIT 1', (operation,)).fetchone()
        same = db.execute('SELECT settings,started FROM runs WHERE operation=? AND db_path=? AND approved=1 '
                          'ORDER BY id DESC LIMIT 1', (operation, settings['db'])).fetchone()
        prior = same or (last[1:] if last else None)
        before = json.loads(prior[0]) if prior else {}
        print(f'\nDB {label} ({args.command})', file=sys.stderr)
        if not same:
            print('처음 사용하는 DB입니다.', file=sys.stderr)
        if last and last[0] != settings['db']:
            print('DB 변경 · 직전 승인 DB ' + display('db', last[0]), file=sys.stderr)
        if prior:
            print('비교 기준 · 직전 승인 ' + prior[1], file=sys.stderr)
        known = db.execute('SELECT 1 FROM runs WHERE operation=? AND approved=1 AND db_path=? AND settings=? LIMIT 1',
                           (operation, settings['db'], json.dumps(settings, sort_keys=True))).fetchone()
        print('기존에 승인한 조건' if known else '처음 사용하는 실행 조건', file=sys.stderr)
        for key, value in settings.items():
            changed = prior and (key not in before or before[key] != value)
            old = display(key, before[key]) if key in before else '미지정'
            prefix = '변경' if changed else '    '
            comparison = old + ' → ' if changed else ''
            print(f"  {prefix} --{key.replace('_', '-')}  {comparison}{display(key, value)}", file=sys.stderr)
        if args.server_stopped and operation != 'db-prune-count':
            print('실행 중인 대상 내장 서버에 정상 종료를 요청할 수 있습니다.', file=sys.stderr)
        print(f'{label} 작업을 진행할까요? [y/N] ', end='', file=sys.stderr, flush=True)
        try:
            answer = input().strip().casefold()
        except (EOFError, KeyboardInterrupt, OSError):
            answer = ''
        approved = answer in {'y', 'yes', '예', '네'}
        stamp = datetime.now().astimezone().isoformat()
        row = db.execute('INSERT INTO runs(started,db_path,settings,approved,outcome,finished,operation) VALUES(?,?,?,?,?,?,?)',
                         (stamp, settings['db'], json.dumps(settings, sort_keys=True), approved,
                          'started' if approved else 'cancelled', None if approved else stamp, operation))
        db.commit()
        if not approved:
            print(f'{label} 작업을 취소했습니다.', file=sys.stderr)
            return None
        return filename, row.lastrowid


def finish_prune(record, code):
    filename, run_id = record
    outcome = {0: 'completed', 2: 'partial', 130: 'interrupted', 143: 'interrupted'}.get(code, 'failed')
    with closing(sqlite3.connect(filename)) as db:
        db.execute('UPDATE runs SET outcome=?,finished=? WHERE id=?',
                   (outcome, datetime.now().astimezone().isoformat(), run_id))
        db.commit()
