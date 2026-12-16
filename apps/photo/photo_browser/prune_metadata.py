"""Reviewed retirement of historical metadata; never modifies media or current chunks."""
from contextlib import closing, ExitStack
from datetime import datetime, timezone, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid

from db_audit import DBAudit, link
from db_locks import exclusive_file_lock
from db_prune import (connect_plan, metadata as prune_metadata, set_meta, offline, working_context,
                      meaningful, covers, reference_key, SliceBudget, SliceExpired, VerificationCache, signature)

FORMAT = 'photo-browser-metadata-review-v1'
CORE = ('media_id', 'sha256', 'size_bytes')


def now():
    return datetime.now(timezone.utc).isoformat()


def metadata(conn):
    result = {key: json.loads(value) for key, value in conn.execute('SELECT key,value FROM meta')}
    if result.get('format') != FORMAT:
        raise ValueError('지원하지 않는 메타데이터 보고서입니다.')
    return result


def differences(old, current, field=''):
    """Emit historical values not covered, using precisely prune's coverage rules.

    Lists are compared as unordered subsets, not by array position. An unmatched
    historical list member is reported together with the current list.
    """
    if covers(old, current):
        return
    if isinstance(old, dict) and isinstance(current, dict):
        for key, value in old.items():
            name = field + '.' + key if field else key
            if key not in current:
                yield name, 'missing_field', value, None
            else:
                yield from differences(value, current[key], name)
    elif isinstance(old, list) and isinstance(current, list):
        for value in old:
            if not any(covers(value, other) for other in current):
                yield field + '[]', 'historical_list_member_missing', value, current
                # Also name the concrete location field when its counterpart is
                # unambiguous. With multiple same-role locations retain the full
                # unmatched member rather than inventing an alignment.
                if isinstance(value, dict):
                    candidates = [other for other in current if isinstance(other, dict)
                                  and ('role' not in value or other.get('role') == value['role'])]
                    if len(candidates) == 1:
                        yield from differences(value, candidates[0], field + '[]')
    else:
        yield field, 'type_changed' if type(old) != type(current) else 'value_changed', old, current


def preview(value):
    encoded = json.dumps(value, ensure_ascii=False)
    return value if len(encoded) <= 2000 else {'truncated': True, 'text': encoded[:2000]}


def external(path, db, context=None):
    """Reject media/DB overlaps and symlink ancestors, including nonexistent targets."""
    raw = Path(path).expanduser().absolute()
    for parent in (raw, *raw.parents):
        if parent.exists() or parent.is_symlink():
            if link(parent.lstat()):
                raise ValueError('외부 기록·백업 경로의 링크·정션은 허용하지 않습니다.')
    path = raw.resolve()
    roots = [Path(db).resolve()]
    if context:
        roots.append(context.managed)
        roots.extend(Path(s['root']).expanduser().resolve() for s in context.config.get('sources', [])
                     if s.get('protocol', 'file') == 'file')
    for root in roots:
        if path == root or path.is_relative_to(root) or root.is_relative_to(path):
            raise ValueError('보고서·백업은 DB·원본·managed 경로와 겹치지 않는 위치에 저장하세요.')
    return path


def open_review(path, readonly=False):
    path = Path(path).expanduser().absolute()
    if path.is_symlink() or (path.exists() and link(path.lstat())):
        raise ValueError('보고서 링크·정션은 허용하지 않습니다.')
    if not path.is_file():
        raise ValueError('보고서 파일이 없습니다.')
    conn = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) if readonly else sqlite3.connect(path)
    conn.execute('PRAGMA trusted_schema=OFF')
    conn.execute('PRAGMA cache_size=-512')
    try:
        if metadata(conn).get('format') != FORMAT:
            raise ValueError('지원하지 않는 메타데이터 보고서입니다.')
    except BaseException:
        conn.close()
        raise
    return conn


def init_review(path, db, source_plan, fingerprint):
    with Path(path).open('xb'):
        pass
    conn = sqlite3.connect(path)
    conn.executescript('''
        CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);
        CREATE TABLE files(path TEXT PRIMARY KEY);
        CREATE TABLE entries(path TEXT PRIMARY KEY,sha TEXT,size INTEGER,reason TEXT,
            fields TEXT,state TEXT,backup_sha TEXT,archived_at TEXT);
        CREATE INDEX entries_state ON entries(state);
        CREATE TABLE fields(field TEXT,kind TEXT,occurrences INTEGER,json_files INTEGER,examples TEXT,
            PRIMARY KEY(field,kind));
    ''')
    for key, value in dict(format=FORMAT, report_id=uuid.uuid4().hex, db=str(db),
                           source_plan=str(source_plan), fingerprint=fingerprint,
                           created_at=now(), cursor=0, complete=False,
                           core_fields=list(CORE), retained_generation='current_index',
                           candidate_validation='metadata_only; apply verifies source and managed SHA-256').items():
        set_meta(conn, key, value)
    conn.commit()
    return conn


def assess(context, data, collect=True):
    page = json.loads(data)
    items = page.get('items') if isinstance(page, dict) else None
    if not isinstance(items, list) or not items:
        return 'invalid_or_empty_chunk', []
    changes, reason, ids = [], '', []
    for old in items:
        if not isinstance(old, dict):
            return 'invalid_or_empty_chunk', changes
        current = context.items.get(old.get('media_id'))
        if current is None:
            reason = reason or 'missing_current_item'
            if collect:
                changes.append(('media_id', 'missing_current_item', old.get('media_id'), None, old.get('media_id')))
            continue
        valid = (re.fullmatch(r'[0-9a-fA-F]{64}', str(old.get('sha256', ''))) is not None
                 and isinstance(old.get('size_bytes'), int) and not isinstance(old.get('size_bytes'), bool)
                 and old['size_bytes'] >= 0 and all(type(old.get(k)) == type(current.get(k))
                                                 and old.get(k) == current.get(k) for k in CORE))
        if not valid:
            reason = reason or 'core_mismatch'
        ids.append(current['media_id'])
        if collect:
            changes.extend((*diff, old['media_id']) for diff in differences(meaningful(old), meaningful(current)))
    # No physical reads during diagnosis: apply performs actual SHA verification.
    return reason or 'core_match', changes


def report_summary(conn, path):
    result = metadata(conn)
    result['report'] = str(path)
    result['counts'] = {state: {'files': count, 'bytes': size or 0}
                        for state, count, size in conn.execute(
                            'SELECT state,count(*),sum(size) FROM entries GROUP BY state')}
    result['reasons'] = {reason: count for reason, count in conn.execute(
        'SELECT reason,count(*) FROM entries GROUP BY reason')}
    if 'match_evidence' in {row[1] for row in conn.execute('PRAGMA table_info(entries)')}:
        result['match_examples'] = [{'path': path, 'state': state, **json.loads(evidence)} for path, state, evidence in conn.execute(
            'SELECT path,state,match_evidence FROM entries WHERE match_evidence IS NOT NULL LIMIT 3')]
    return result


def state_rows(conn, columns, states):
    """Small keyset pages allow durable writes without a live SELECT cursor."""
    for state in states:
        cursor = 0
        while True:
            rows = conn.execute(f'SELECT rowid,{columns} FROM entries WHERE state=? AND rowid>? '
                                'ORDER BY rowid LIMIT 100', (state, cursor)).fetchall()
            if not rows:
                break
            for row in rows:
                cursor = row[0]
                yield row[1:]


def export_report(conn, path):
    """Stream bounded examples per field; never accumulate millions of file rows."""
    result = report_summary(conn, path)
    output = Path(str(path) + '.json')
    temporary = output.with_name(output.name + '.tmp')
    for candidate in (output, temporary):
        if candidate.exists() or candidate.is_symlink():
            if link(candidate.lstat()):
                raise ValueError('보고서 출력 링크·정션은 허용하지 않습니다.')
    with temporary.open('w', encoding='utf-8') as stream:
        stream.write('{"summary":' + json.dumps(result, ensure_ascii=False, indent=2) + ',\n"differences":[\n')
        first = True
        for field, kind, occurrences, files, examples in conn.execute(
                'SELECT field,kind,occurrences,json_files,examples FROM fields ORDER BY json_files DESC,field,kind'):
            if not first:
                stream.write(',\n')
            first = False
            stream.write(json.dumps(dict(field=field, kind=kind, occurrences=occurrences,
                                         json_files=files, examples=json.loads(examples)), ensure_ascii=False, indent=2))
        stream.write('\n]}\n')
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, output)
    result['json_report'] = str(output)
    return result


def review_metadata(db, source_plan, report, *, stopped=False, resume=False, max_files=None,
                    max_seconds=None, examples=3, progress=None, stop_timeout=120):
    db = Path(db).expanduser().resolve()
    report = external(report, db)
    source_plan = external(source_plan, db)
    outputs = (report, Path(str(report) + '.json'), Path(str(report) + '.json.tmp'), Path(str(report) + '.lock'))
    if source_plan in outputs or report.exists() != resume:
        raise ValueError('새 보고서 경로 또는 기존 보고서의 --resume을 지정하세요. 원본 plan은 덮어쓸 수 없습니다.')
    if not resume and any(path.exists() for path in outputs[1:3]):
        raise ValueError('보고서 출력 파일이 이미 있습니다. 새 보고서 경로를 지정하세요.')
    report.parent.mkdir(parents=True, exist_ok=True)
    budget = SliceBudget(max_seconds)
    with exclusive_file_lock(str(report) + '.lock'), offline(db, stopped, stop_timeout), \
            working_context(db, 64 * 1024 * 1024, progress, None) as context, \
            closing(connect_plan(source_plan, readonly=True)) as source:
        external(report, db, context)
        external(source_plan, db, context)
        if prune_metadata(source).get('db') != str(db):
            raise ValueError('원본 prune 계획의 DB가 다릅니다.')
        with closing(open_review(report) if resume else init_review(report, db, source_plan, context.fingerprint)) as conn:
            meta = metadata(conn)
            if any(meta.get(k) != v for k, v in [('db', str(db)), ('source_plan', str(source_plan)),
                                                ('fingerprint', context.fingerprint)]):
                raise ValueError('DB·참조 또는 원본 plan이 바뀌었습니다. 새 보고서를 생성하세요.')
            processed, stop, relative = 0, None, None
            try:
                rows = source.execute("SELECT rowid,path FROM files WHERE rowid>? AND reason=? "
                                      "AND state IN ('kept','kept_after_change') ORDER BY rowid",
                                      (meta['cursor'], 'historical_metadata_not_covered'))
                for rowid, relative in rows:
                    budget.check()
                    if max_files is not None and processed >= max_files:
                        stop = 'max_files'
                        break
                    changes, sha, size = [], '', 0
                    try:
                        safe_relative(relative)
                        data = context.audit.read_bytes(relative)
                        sha, size = hashlib.sha256(data).hexdigest(), len(data)
                        reason, changes = assess(context, data)
                        if reference_key(relative) in context.protected:
                            reason = 'protected_reference'
                    except (OSError, ValueError, TypeError, KeyError):
                        reason = 'unreadable_or_invalid_json'
                    per_field = {}
                    for field, kind, old, current, mid in changes:
                        key = (field, kind)
                        per_field.setdefault(key, []).append(dict(path=relative, media_id=mid,
                                                                 old=preview(old), current=preview(current)))
                    for (field, kind), values in per_field.items():
                        previous = conn.execute('SELECT occurrences,json_files,examples FROM fields WHERE field=? AND kind=?',
                                                (field, kind)).fetchone()
                        count, files, samples = previous if previous else (0, 0, '[]')
                        samples = (json.loads(samples) + values[:examples])[:examples]
                        conn.execute('INSERT OR REPLACE INTO fields VALUES (?,?,?,?,?)',
                                     (field, kind, count + len(values), files + 1, json.dumps(samples, ensure_ascii=False)))
                    conn.execute('INSERT INTO entries(path,sha,size,reason,fields,state,backup_sha,archived_at) VALUES (?,?,?,?,?,?,?,?)',
                                 (relative, sha, size, reason, json.dumps(sorted({d[0] for d in changes})),
                                  'pending' if reason == 'core_match' else 'kept', None, None))
                    set_meta(conn, 'cursor', rowid)
                    processed += 1
                    # Bound fsync overhead on millions of candidates. Save cursor,
                    # entries and all counters together; interruptions replay <=99.
                    if processed % 100 == 0:
                        conn.commit()
                    if progress:
                        progress('metadata-review', processed, relative)
                else:
                    set_meta(conn, 'complete', True)
                    conn.commit()
                # max_files and a time check between rows are clean checkpoints.
                conn.commit()
            except (SliceExpired, KeyboardInterrupt) as exc:
                if isinstance(exc, SliceExpired):
                    conn.commit()
                stop = 'time_limit' if isinstance(exc, SliceExpired) else 'interrupted'
            except Exception:
                stop = 'failed'
                raise
            finally:
                # A signal during a row must not persist half its counters.
                conn.rollback()
                set_meta(conn, 'last_stop', stop)
                conn.commit()
                result = export_report(conn, report)
            return result


def safe_relative(relative):
    if DBAudit.reference(relative) != relative or not relative.startswith('media/') or not relative.endswith('.json'):
        raise ValueError('정리 대상은 media 하위 JSON만 허용합니다.')
    return relative


class CurrentMatch:
    """Bind each retired item to a retained chunk and verified physical files.

    The scratch SQLite map is disk backed. Document hashes come from preflight,
    never from a retired chunk. Stat checks keep millions of deletions practical;
    a changed document is reread and must have exactly the original digest.
    """
    def __init__(self, context):
        self.context, self.documents = context, {}
        self.physical_stamps = {}
        context.connection.execute('CREATE TABLE IF NOT EXISTS match_current(id TEXT PRIMARY KEY,path TEXT)')
        index = self.load('index.json', 'reference')
        paths = [DBAudit.reference(chunk['path']) for chunk in json.loads(index)['chunks']]
        expected = {row[0] for row in context.connection.execute('SELECT path FROM current')}
        if len(paths) != len(set(paths)) or set(paths) != expected:
            raise ValueError('현재 index.json과 검증된 청크 목록이 다릅니다.')
        for relative in paths:
            page = json.loads(self.load(relative, 'current'))
            for item in page['items']:
                if item != context.items.get(item.get('media_id')):
                    raise ValueError('현재 JSON 항목이 사전 검증 정보와 다릅니다: ' + relative)
                context.connection.execute('INSERT INTO match_current VALUES (?,?)', (item['media_id'], relative))
        context.connection.commit()

    def load(self, relative, role):
        expected = self.context.connection.execute(
            'SELECT sha256 FROM observed_references WHERE role=? AND path=?', (role, relative)).fetchone()
        if expected is None:
            raise ValueError('현재 JSON의 사전 검증 해시가 없습니다: ' + relative)
        path = self.context.audit.safe_file(relative)
        before = signature(path.stat())
        data = self.context.audit.read_bytes(relative)
        if signature(path.stat()) != before or hashlib.sha256(data).hexdigest() != expected[0]:
            raise ValueError('현재 JSON이 검증 중 변경되었습니다: ' + relative)
        self.documents[relative] = (before, expected[0], role)
        return data

    def document_unchanged(self, relative):
        before, _, role = self.documents[relative]
        if signature(self.context.audit.safe_file(relative).stat()) != before:
            self.load(relative, role)

    def stable(self, chunks):
        self.document_unchanged('index.json')
        for relative in chunks:
            self.document_unchanged(relative)
        for path, before in self.physical_stamps.items():
            for parent in (path, *path.parents):
                if link(parent.lstat()):
                    raise ValueError('검증된 사진 경로가 링크로 변경되었습니다: ' + str(path))
            if signature(path.stat()) != before:
                raise ValueError('사진 파일이 JSON 매칭 검증 중 변경되었습니다: ' + str(path))

    def verify(self, data):
        self.physical_stamps = {}
        chunks, digest = set(), hashlib.sha256()
        items = json.loads(data)['items']
        self.document_unchanged('index.json')
        for old in items:
            mid = old['media_id']
            row = self.context.connection.execute('SELECT path FROM match_current WHERE id=?', (mid,)).fetchone()
            if row is None:
                raise ValueError('사진이 현재 인덱스의 JSON에 없습니다: ' + mid)
            relative = row[0]
            self.document_unchanged(relative)
            chunks.add(relative)
            current = self.context.items.get(mid)
            if current is None or any(type(old.get(k)) != type(current.get(k)) or old.get(k) != current.get(k) for k in CORE):
                raise ValueError('현재 JSON과 사진 핵심 필드가 일치하지 않습니다: ' + mid)
            matched = dict(media_id=mid, sha256=current['sha256'], size_bytes=current['size_bytes'], current_chunk=relative)
            for role in ('source', 'managed'):
                for location in current['locations']:
                    if location['role'] != role or (role == 'managed' and location.get('status') != 'available'):
                        continue
                    if location.get('protocol') != 'file' or not location.get('path'):
                        continue
                    path = Path(location['path']).expanduser().absolute()
                    try:
                        before = signature(path.stat())
                        valid = self.context.physical(location, current, role)
                        if valid and signature(path.stat()) == before:
                            self.physical_stamps[path] = before
                            matched[role] = {'path': str(path), 'signature': before}
                            break
                    except OSError:
                        continue
                else:
                    raise ValueError('실제 원본·managed 검증 실패: ' + role + '_not_verified · ' + mid)
            digest.update(json.dumps(matched, sort_keys=True).encode())
        self.stable(chunks)
        return dict(checked_at=now(), matched_items=len(items), index_sha256=self.documents['index.json'][1],
                    retained_chunks=[{'path': path, 'sha256': self.documents[path][1]} for path in sorted(chunks)],
                    match_sha256=digest.hexdigest())


def matcher(context):
    if not hasattr(context, 'metadata_matcher'):
        context.metadata_matcher = CurrentMatch(context)
    return context.metadata_matcher


def evidence_column(conn):
    if 'match_evidence' not in {row[1] for row in conn.execute('PRAGMA table_info(entries)')}:
        conn.execute('ALTER TABLE entries ADD COLUMN match_evidence TEXT')
        conn.commit()


def checked_data(context, relative, expected):
    safe_relative(relative)
    if reference_key(relative) in context.protected:
        raise ValueError('현재 인덱스·작업·복구 참조로 보호된 JSON입니다.')
    data = context.audit.read_bytes(relative)
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError('보고서 생성 이후 과거 JSON이 변경되었습니다.')
    reason, _ = assess(context, data, collect=False)
    if reason != 'core_match':
        raise ValueError('핵심 필드 불일치: ' + reason)
    context.last_match_evidence = matcher(context).verify(data)
    return data


def backup_file(root, relative):
    safe_relative(relative)
    path = root / relative
    for parent in (path, *path.parents):
        if parent.exists() or parent.is_symlink():
            if link(parent.lstat()):
                raise ValueError('백업 내부 링크·정션은 허용하지 않습니다.')
        if parent == root:
            break
    return path


def save_backup(root, relative, data, sha):
    path = backup_file(root, relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        temporary = path.with_name(path.name + '.tmp-' + uuid.uuid4().hex)
        try:
            with temporary.open('xb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if hashlib.sha256(temporary.read_bytes()).hexdigest() != sha:
                raise ValueError('백업 SHA-256 검증 실패')
            os.replace(temporary, path)
            if os.name != 'nt':
                # Persist backup directory entries before the DB copy is unlinked.
                for parent in (path.parent, *path.parent.parents):
                    descriptor = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        os.fsync(descriptor)
                    finally:
                        os.close(descriptor)
                    if parent == root.parent:
                        break
        finally:
            temporary.unlink(missing_ok=True)
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        raise ValueError('동일 백업 경로에 내용이 다른 파일이 있습니다.')


def apply_metadata(db, report, confirm, *, stopped=False, mode='backup', backup_dir=None,
                   accept_metadata_loss=False, max_files=None, max_seconds=None, progress=None, stop_timeout=120):
    if not accept_metadata_loss:
        raise ValueError('과거 메타데이터 제외를 승인하려면 --accept-metadata-loss를 지정하세요.')
    if mode not in ('backup', 'delete') or (mode == 'backup' and not backup_dir):
        raise ValueError('backup 모드에는 --backup-dir이 필요합니다.')
    db = Path(db).expanduser().resolve()
    report = external(report, db)
    budget = SliceBudget(max_seconds)
    with exclusive_file_lock(str(report) + '.lock'), closing(open_review(report)) as conn:
        meta = metadata(conn)
        if meta['db'] != str(db) or meta['report_id'] != confirm:
            raise ValueError('DB 또는 확인 report_id가 일치하지 않습니다.')
        if meta.get('mode') and meta['mode'] != mode:
            raise ValueError('이 보고서는 이미 다른 처리 모드로 실행했습니다.')
        evidence_column(conn)
        with offline(db, stopped, stop_timeout), working_context(db, 64 * 1024 * 1024, progress, None) as context:
            external(report, db, context)
            if context.fingerprint != meta['fingerprint']:
                raise ValueError('보고서 이후 현재 DB·참조가 변경되었습니다. 새 보고서를 생성하세요.')
            context.verification_cache = VerificationCache(conn, context.memory)
            context.slice_budget = budget
            root = None
            if mode == 'backup':
                root = external(backup_dir, db, context) / meta['report_id']
                if meta.get('backup_root') and meta['backup_root'] != str(root):
                    raise ValueError('이전 실행과 동일한 백업 디렉토리를 지정하세요.')
                if report == root or report.is_relative_to(root) or root.is_relative_to(report):
                    raise ValueError('보고서와 백업 경로가 겹칩니다.')
                root.mkdir(parents=True, exist_ok=True)
                set_meta(conn, 'backup_root', str(root))
            set_meta(conn, 'mode', mode)
            conn.commit()
            processed, stop, relative = 0, None, None
            try:
                candidates = state_rows(conn, 'path,sha', ('archiving', 'deleting', 'pending'))
                for relative, sha in candidates:
                    budget.check()
                    if max_files is not None and processed >= max_files:
                        stop = 'max_files'
                        break
                    evidence = None
                    target = db / safe_relative(relative)
                    if not target.exists():
                        state = conn.execute('SELECT state FROM entries WHERE path=?', (relative,)).fetchone()[0]
                        if state not in ('archiving', 'deleting'):
                            raise ValueError('대상 JSON이 외부에서 삭제되었습니다: ' + relative)
                        if root:
                            backup = backup_file(root, relative)
                            if hashlib.sha256(backup.read_bytes()).hexdigest() != sha:
                                raise ValueError('중단된 작업의 백업 검증 실패')
                    else:
                        data = checked_data(context, relative, sha)
                        if root:
                            save_backup(root, relative, data, sha)
                        # Durable intent before unlink: resume reconciles a crash after unlink.
                        conn.execute('UPDATE entries SET state=?,backup_sha=?,archived_at=?,match_evidence=? WHERE path=?',
                                     ('archiving' if root else 'deleting', sha if root else None, now(),
                                      json.dumps(context.last_match_evidence), relative))
                        conn.commit()
                        # Re-read JSON immediately before unlink; physical verification is cached per stat.
                        checked_data(context, relative, sha)
                        evidence = context.last_match_evidence
                        context.audit.safe_file(relative).unlink()
                    # checked_data just verified the unlinked target; retain the
                    # proof on the same row as its completion state.
                    if evidence is not None:
                        conn.execute('UPDATE entries SET match_evidence=? WHERE path=?',
                                     (json.dumps(evidence), relative))
                    conn.execute('UPDATE entries SET state=? WHERE path=?', ('archived' if root else 'deleted', relative))
                    conn.commit()
                    processed += 1
                    if progress:
                        progress('metadata-' + mode, processed, relative)
            except (SliceExpired, KeyboardInterrupt) as exc:
                stop = 'time_limit' if isinstance(exc, SliceExpired) else 'interrupted'
            except Exception as exc:
                stop = 'failed'
                conn.rollback()
                set_meta(conn, 'last_match_failure', dict(path=relative, error=str(exc), checked_at=now()))
                conn.commit()
                raise
            finally:
                conn.rollback()
                set_meta(conn, 'last_apply_stop', stop)
                set_meta(conn, 'last_apply_verification', context.verification_cache.stats)
                conn.commit()
                result = export_report(conn, report)
            return result


def purge_backups(db, report, *, older_than_days=30, confirm=None, max_files=None, progress=None,
                  stopped=False, stop_timeout=120):
    """Preview by default; only removes manifest-listed, hash-matching old backups."""
    if older_than_days < 1:
        raise ValueError('보관 기간은 최소 1일입니다.')
    db = Path(db).expanduser().resolve()
    report = external(report, db)
    with exclusive_file_lock(str(report) + '.lock'), closing(open_review(report)) as conn, ExitStack() as stack:
        meta = metadata(conn)
        if meta['db'] != str(db) or (confirm is not None and confirm != meta['report_id']):
            raise ValueError('DB 또는 확인 report_id가 일치하지 않습니다.')
        if not meta.get('backup_root'):
            raise ValueError('백업 이력이 없는 보고서입니다.')
        # Read config without constructing Library, and reject newly overlapping roots.
        config = json.loads(DBAudit(db).read_bytes('config.json'))
        class Roots:
            managed = Path(config['managed_root']).expanduser().resolve()
        roots = Roots()
        roots.config = config
        root = external(meta['backup_root'], db, roots)
        if root.name != meta['report_id']:
            raise ValueError('백업 루트가 report_id와 일치하지 않습니다.')
        context = None
        if confirm is not None:
            stack.enter_context(offline(db, stopped, stop_timeout))
            context = stack.enter_context(working_context(db, 64 * 1024 * 1024, progress, None))
            external(root, db, context)
            evidence_column(conn)
            context.verification_cache = VerificationCache(conn, context.memory)
        cutoff = datetime.now(timezone.utc) - timedelta(days=older_than_days)
        count, size, samples = 0, 0, []
        candidates = state_rows(conn, 'path,backup_sha,size,archived_at', ('purging', 'archived'))
        for relative, sha, byte_count, archived in candidates:
            if not archived or datetime.fromisoformat(archived) > cutoff:
                continue
            if max_files is not None and count >= max_files:
                break
            path = backup_file(root, relative)
            state = conn.execute('SELECT state FROM entries WHERE path=?', (relative,)).fetchone()[0]
            present = path.exists()
            if not present and state != 'purging':
                raise ValueError('백업 파일이 외부에서 삭제되었습니다: ' + relative)
            if present:
                if path.stat().st_size != byte_count or byte_count > 64 * 1024 * 1024:
                    raise ValueError('백업 내용이 바뀌어 삭제하지 않습니다: ' + relative)
                before = signature(path.stat())
                with path.open('rb') as stream:
                    data = stream.read(byte_count + 1)
                if len(data) != byte_count or signature(path.stat()) != before or hashlib.sha256(data).hexdigest() != sha:
                    raise ValueError('백업 내용이 바뀌어 삭제하지 않습니다: ' + relative)
                if context is not None:
                    try:
                        reason, _ = assess(context, data, collect=False)
                        if reason != 'core_match':
                            raise ValueError('현재 JSON과 백업 사진 항목이 일치하지 않습니다: ' + reason)
                        proof = matcher(context).verify(data)
                    except (OSError, ValueError) as exc:
                        set_meta(conn, 'last_match_failure', dict(path=relative, error=str(exc), checked_at=now()))
                        conn.commit()
                        export_report(conn, report)
                        raise
            if len(samples) < 10:
                samples.append(str(path))
            if confirm is not None:
                if present:
                    conn.execute("UPDATE entries SET state='purging',match_evidence=? WHERE path=?",
                                 (json.dumps(proof), relative))
                else:
                    conn.execute("UPDATE entries SET state='purging' WHERE path=?", (relative,))
                conn.commit()
                if present:
                    if signature(path.stat()) != before:
                        raise ValueError('백업 파일이 삭제 직전 변경되었습니다: ' + relative)
                    matcher(context).stable([value['path'] for value in proof['retained_chunks']])
                    path.unlink()
                elif path.exists():
                    raise ValueError('삭제 중 복구 대상으로 기록된 백업이 다시 생겼습니다: ' + relative)
                conn.execute("UPDATE entries SET state='backup_deleted' WHERE path=?", (relative,))
                conn.commit()
            count += 1
            size += byte_count
            if progress:
                progress('metadata-purge', count, relative)
        if confirm is not None:
            export_report(conn, report)
        return dict(report_id=meta['report_id'], preview=confirm is None, older_than_days=older_than_days,
                    files=count, bytes=size, samples=samples)
