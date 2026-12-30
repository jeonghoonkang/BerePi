"""Keep a recovery history in the shared memory index, never in rotated shards."""
import json
import hashlib
import os
import re
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

APP_DIR = Path(__file__).resolve().parents[1]
LAYOUT_VERSION = 1


def schema_code_info():
    """Fingerprint the schema/metadata code even outside a Git checkout."""
    names = ('reliable_layer/memory.py', 'reliable_layer/memory_layout.py',
             'reliable_layer/memory_startup.py', 'reliable_layer/memory_versions.py',
             'memory_commands.py', 'photo_memory.py')
    digest = hashlib.sha256()
    for name in names:
        path = APP_DIR/name
        digest.update(name.encode()+b'\0')
        digest.update(path.read_bytes() if path.is_file() else b'<not-installed>')
        digest.update(b'\0')
    return {'layout_version':LAYOUT_VERSION,'schema_code_hash':digest.hexdigest(),'files':list(names)}


def write_schema_checkpoint(root, info):
    descriptor, temporary = tempfile.mkstemp(dir=root,prefix='.schema-check-',suffix='.tmp')
    try:
        with os.fdopen(descriptor,'w',encoding='utf-8') as stream:
            json.dump(dict(info, checked_at=datetime.now(timezone.utc).isoformat()),stream,ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary,root/'schema-check.json')
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def public_remote(remote):
    """Discard userinfo, query strings and fragments. Reject opaque remotes."""
    if not remote:
        return None
    if '://' not in remote:
        match = re.fullmatch(r'(?:[^@/\s]+@)?([\w.-]+):([^?#\s]+)(?:[?#].*)?', remote)
        return f'ssh://{match[1]}/{match[2]}' if match else None
    try:
        url = urlsplit(remote)
        if url.scheme not in ('ssh', 'git', 'http', 'https') or not url.hostname:
            return None
        host = url.hostname
        if ':' in host:
            host = f'[{host}]'
        if url.port:
            host += f':{url.port}'
        return urlunsplit((url.scheme, host, url.path, '', ''))
    except ValueError:
        return None


def git(*args):
    try:
        return subprocess.run(['git', '-C', str(APP_DIR), *args], timeout=4, check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True).stdout.strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None


@lru_cache(maxsize=1)
def code_version():
    # Freeze the running revision. A subsequent git pull does not reload Python.
    revision = git('log', '-1', '--format=%H %cI', 'HEAD')
    commit, _, date = (revision or '').partition(' ')
    status = git('status', '--porcelain', '--untracked-files=normal', '--', '.') if commit else None
    return dict(commit_hash=commit or None, committed_at=date or None,
                git_url=public_remote(git('remote', 'get-url', 'origin')),
                dirty=None if status is None else int(bool(status)))


def entry_data(event, backup=None):
    return dict(code_version(), event=event, layout_version=LAYOUT_VERSION,
                recorded_at=datetime.now(timezone.utc).isoformat(timespec='seconds'), backup=backup)


def record(root, event, backup=None, *, entry=None):
    data = dict(entry) if entry is not None else entry_data(event, backup)
    with closing(sqlite3.connect(root/'index.sqlite3')) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS db_code_history (
            id INTEGER PRIMARY KEY, recorded_at TEXT NOT NULL, event TEXT NOT NULL,
            layout_version INTEGER NOT NULL, commit_hash TEXT, committed_at TEXT,
            git_url TEXT, dirty INTEGER, backup TEXT)""")
        db.execute("""INSERT INTO db_code_history
            (recorded_at,event,layout_version,commit_hash,committed_at,git_url,dirty,backup)
            VALUES (:recorded_at,:event,:layout_version,:commit_hash,:committed_at,:git_url,:dirty,:backup)""", data)
    return data


def history(root):
    index = root/'index.sqlite3'
    if not index.is_file():
        return []
    with closing(sqlite3.connect(index.as_uri()+'?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='db_code_history'").fetchone():
            return []
        return [dict(row) for row in db.execute('SELECT * FROM db_code_history ORDER BY id DESC')]


def write_backup_info(backup, data):
    (backup/'migration-code.json').write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


def history_page(root, page=1, event=''):
    """Return an authenticated UI page without opening the memory store for writing."""
    if event not in ('', 'create', 'migration', 'validated', 'restore'):
        raise ValueError('지원하지 않는 이력 유형입니다.')
    rows = [row for row in history(root) if not event or row['event'] == event]
    pages = max(1, (len(rows)+9)//10)
    page = min(pages, max(1, page))
    items = rows[(page-1)*10:page*10]
    for row in items:
        row['git_url'] = public_remote(row['git_url'])
        name = row.pop('backup')
        row.update(backup_path=None, backup_exists=False)
        if name and re.fullmatch(re.escape(root.name)+r'\.backup-[0-9a-f]{32}', name):
            path = root.parent/name
            row.update(backup_path=str(path), backup_exists=not path.is_symlink() and path.is_dir())
    return dict(ok=True, rows=items, page=page, pages=pages, total=len(rows))
