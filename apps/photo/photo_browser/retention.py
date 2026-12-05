"""Local retention settings and offline maintenance for redundant media JSON."""
import re
import shutil
import tempfile
import time
from pathlib import Path

from db_locks import exclusive_file_lock, LockBusyError
from library import atomic_json, now, read_json

DEFAULTS = {'mode': 'off', 'days': 30, 'generations': 3, 'warning_percent': 80, 'interval_hours': 24}
GENERATION = re.compile(r'media_([0-9a-f]{32})_[0-9]+\.json')


def validate(data):
    if not isinstance(data, dict) or set(data) != set(DEFAULTS):
        raise ValueError('보관 정책의 모든 설정을 입력하세요.')
    if data['mode'] not in ('off', 'preview', 'auto'):
        raise ValueError('실행 모드를 확인하세요.')
    for key, maximum in [('days', 36500), ('generations', 10000), ('warning_percent', 100), ('interval_hours', 8760)]:
        if type(data[key]) is not int or not 1 <= data[key] <= maximum:
            raise ValueError(f'{key} 값은 1~{maximum} 사이의 정수여야 합니다.')
    return data


def filter_plan(db, connection, policy):
    """Keep whole generations, ranking historical generations per media directory."""
    from db_prune import VerificationCache
    connection.execute('CREATE TEMP TABLE generations(folder, gen, modified, PRIMARY KEY(folder, gen))')
    connection.execute('CREATE TEMP TABLE candidates(path PRIMARY KEY, folder, gen)')
    for relative, saved in connection.execute("SELECT path,file_signature FROM files WHERE verdict='eligible'"):
        path = db / relative
        match = GENERATION.fullmatch(path.name)
        if not match:
            continue
        info = path.stat()
        if VerificationCache.encoded_signature(info) != saved:
            continue
        folder, gen = str(path.parent), match[1]
        connection.execute('INSERT INTO candidates VALUES (?,?,?)', (relative, folder, gen))
        connection.execute('''INSERT INTO generations VALUES (?,?,?)
            ON CONFLICT(folder,gen) DO UPDATE SET modified=max(modified,excluded.modified)''',
            (folder, gen, info.st_mtime_ns))
    cutoff = time.time_ns() - policy['days'] * 86400 * 10**9
    connection.execute("""WITH ranked AS (
        SELECT folder,gen,modified,dense_rank() OVER (PARTITION BY folder ORDER BY modified DESC) AS position
        FROM generations)
        UPDATE files SET verdict='kept',state='kept',reason='retention_policy'
        WHERE verdict='eligible' AND path NOT IN (
            SELECT path FROM candidates JOIN ranked USING(folder,gen)
            WHERE position > ? AND modified < ?)""", (policy['generations'], cutoff))


class Retention:
    def __init__(self, db):
        self.db = Path(db).expanduser().resolve()
        self.home = self.db.parent / (self.db.name + '.retention')
        self.settings = self.home / 'policy.json'
        self.history = self.home / 'history.json'

    def policy(self):
        return validate(read_json(self.settings, DEFAULTS.copy()))

    def records(self):
        records = read_json(self.history, [])
        if not isinstance(records, list) or any(not isinstance(row, dict) or
                not isinstance(row.get('finished'), (int, float)) or 'policy' not in row for row in records):
            raise ValueError('보관 정책 실행 이력을 확인할 수 없습니다.')
        return records

    def status(self):
        policy = self.policy()
        history = self.records()
        disk = shutil.disk_usage(self.db)
        percent = round(100 * disk.used / disk.total, 1) if disk.total else None
        return dict(policy=policy, last=history[0] if history else None,
                    disk_percent=percent, warning=percent is not None and percent >= policy['warning_percent'])

    def save(self, data):
        policy = validate(data)
        self.home.mkdir(mode=0o700, exist_ok=True)
        with exclusive_file_lock(self.home / 'maintenance.lock'):
            atomic_json(self.settings, policy)
        return self.status()

    def run(self, force=False):
        if not self.settings.exists():
            return {'status': 'off'}
        with exclusive_file_lock(self.home / 'maintenance.lock'):
            policy = self.policy()
            if policy['mode'] == 'off':
                return {'status': 'off'}
            history = self.records()
            if history and not force and history[0]['policy'] == policy:
                if time.time() - history[0]['finished'] < policy['interval_hours'] * 3600:
                    return {'status': 'waiting'}
            record = {'started_at': now(), 'policy': policy}
            try:
                record.update(self.execute(policy))
            except LockBusyError:
                return {'status': 'busy'}
            except Exception as exc:
                record.update(status='failed', error=str(exc))
            record.update(finished=time.time(), finished_at=now())
            atomic_json(self.history, [record] + history[:99])
            return record

    def execute(self, policy):
        from db_prune import plan_prune, apply_prune
        with tempfile.TemporaryDirectory(dir=self.home) as folder:
            plan = Path(folder) / 'plan.sqlite'
            report = plan_prune(self.db, plan, stopped=True, retention=policy)
            if report['status'] != 'ready':
                raise ValueError('검사가 완료되지 않아 정리를 보류했습니다.')
            pending = report['counts'].get('pending', {})
            result = dict(status='preview', candidates=pending.get('files', 0),
                          candidate_bytes=pending.get('bytes', 0), deleted=0, deleted_bytes=0)
            if policy['mode'] == 'auto':
                if self.policy() != policy:
                    raise ValueError('설정이 변경되어 자동 정리를 중단했습니다.')
                if result['candidates']:
                    report = apply_prune(self.db, plan, report['plan_id'], stopped=True,
                                         reverify_all=True, automatic=True)
                deleted = report['counts'].get('deleted', {})
                result.update(status='completed' if report['status'] == 'ready' else report['status'],
                              deleted=deleted.get('files', 0), deleted_bytes=deleted.get('bytes', 0))
            return result


def register_retention(app, library):
    from flask import jsonify, request
    store = Retention(library.db)
    app.extensions['retention'] = store

    @app.get('/api/db-retention')
    def retention_status():
        return jsonify(store.status())

    @app.put('/api/db-retention')
    def save_retention():
        return jsonify(store.save(request.get_json()))
