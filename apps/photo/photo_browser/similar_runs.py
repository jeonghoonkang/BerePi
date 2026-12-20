"""Durable scan summaries, independent of the short-lived job reports and photo rows."""
import json
import time
from datetime import datetime

from library import now
from version_info import VERSION

SCHEMA = """
CREATE TABLE IF NOT EXISTS scan_runs(
    run_id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL,
    scope_run INTEGER NOT NULL, job_id TEXT, settings TEXT NOT NULL,
    started_at TEXT NOT NULL, updated_at TEXT NOT NULL, finished_at TEXT,
    elapsed_ms INTEGER NOT NULL DEFAULT 0, clock_warning TEXT,
    status TEXT NOT NULL, counts TEXT NOT NULL, error TEXT,
    content_version TEXT, result_version INTEGER,
    UNIQUE(scope, scope_run)
);
CREATE INDEX IF NOT EXISTS scan_run_order ON scan_runs(scope,run_id);
CREATE INDEX IF NOT EXISTS scan_running ON scan_runs(status) WHERE status='running';
"""
COUNTERS = ('phase', 'found', 'processed', 'matched', 'unchanged', 'total', 'remaining', 'invalid', 'groups')


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def counts(state):
    return encode({key: state[key] for key in COUNTERS if key in state})


def interrupt_unfinished(db):
    # Only the holder of Library.writing may declare another writer gone.
    # updated_at is the last durable checkpoint, never invent a finish time.
    db.execute("UPDATE scan_runs SET status='interrupted' WHERE status='running'")


class ScanRun:
    def __init__(self, db, state, selected, limit, auto_continue, version, job_id, managed_root=None):
        self.db = db
        self.scope = state['scope']
        interrupt_unfinished(db)
        previous = db.execute('SELECT updated_at FROM scan_runs ORDER BY run_id DESC LIMIT 1').fetchone()
        prior = db.execute('SELECT run_id,scope_run FROM scan_runs WHERE scope=? ORDER BY run_id DESC LIMIT 1',
                           (self.scope,)).fetchone()
        number = prior[1] + 1 if prior else 1
        settings = dict(sources=[dict(source_id=s['source_id'], root=s['root'], recursive=s.get('recursive', True))
                                 for s in selected], limit=limit, auto_continue=auto_continue,
                        managed_root=managed_root, previous_run_id=prior[0] if prior else None,
                        software=version or {'version': VERSION})
        self.start_ns = time.monotonic_ns()
        self.start = now()
        self.warning = None
        if previous and datetime.fromisoformat(self.start) < datetime.fromisoformat(previous[0]):
            self.warning = '이전 검색 기록보다 서버 시각이 이릅니다.'
        cursor = db.execute("""INSERT INTO scan_runs(scope,scope_run,job_id,settings,started_at,updated_at,
                               clock_warning,status,counts) VALUES(?,?,?,?,?,?,?,'running',?)""",
                            (self.scope, number, job_id, encode(settings), self.start, self.start,
                             self.warning, counts(state)))
        self.id = cursor.lastrowid
        state.update(run_id=self.id, scope_run=number)
        db.commit()

    def save(self, state, status='running', error=None):
        stamp = now()
        elapsed = (time.monotonic_ns() - self.start_ns) // 1_000_000
        wall = (datetime.fromisoformat(stamp) - datetime.fromisoformat(self.start)).total_seconds()
        if wall < 0 or abs(wall - elapsed / 1000) > 2:
            self.warning = '실행 중 서버 시각과 측정한 경과 시간이 달라졌습니다.'
        version = None
        if status == 'completed':
            previous = self.db.execute("""SELECT result_version,content_version FROM scan_runs
                WHERE scope=? AND result_version IS NOT NULL ORDER BY run_id DESC LIMIT 1""",
                                       (self.scope,)).fetchone()
            version = 1 if not previous else previous[0] + int(previous[1] != state['content_version'])
            state['result_version'] = version
        if self.warning:
            state['clock_warning'] = self.warning
        state['elapsed_ms'] = elapsed
        self.db.execute("""UPDATE scan_runs SET updated_at=?,finished_at=?,elapsed_ms=?,clock_warning=?,
            status=?, counts=coalesce(?,counts),error=?,content_version=?,result_version=? WHERE run_id=?""",
            (stamp, None if status == 'running' else stamp, elapsed, self.warning, status,
             None if status == 'failed' else counts(state), error, state.get('content_version') if version else None,
             version, self.id))
        # Commit counters and group changes in the same transaction.
        self.db.commit()


def history(db, scope=None, before=None, after=None, limit=10):
    """Keyset paging stays anchored even if a new scan starts between requests."""
    if ((before is not None and after is not None) or not 1 <= limit <= 100
            or any(not 0 < cursor < 2**63 for cursor in (before, after) if cursor is not None)):
        raise ValueError('실행 기록 조회 범위를 확인하세요.')
    params = (scope,) if scope else ()
    where = ' WHERE scope=?' if scope else ' WHERE 1'
    total, oldest, newest = db.execute('SELECT count(*),min(run_id),max(run_id) FROM scan_runs' + where,
                                       params).fetchone()
    if before is not None:
        where += ' AND run_id<?'
        params += (before,)
    if after is not None:
        where += ' AND run_id>?'
        params += (after,)
    order = ' ASC' if after is not None else ' DESC'
    rows = db.execute('SELECT * FROM scan_runs' + where + ' ORDER BY run_id' + order + ' LIMIT ?',
                      (*params, limit)).fetchall()
    if after is not None:
        rows.reverse()
    items = []
    for row in rows:
        item = dict(row)
        item.update(json.loads(item.pop('settings')))
        item.update(json.loads(item.pop('counts')))
        items.append(item)
    return dict(items=items, total=total,
                older=items[-1]['run_id'] if items and items[-1]['run_id'] > oldest else None,
                newer=items[0]['run_id'] if items and items[0]['run_id'] < newest else None)
