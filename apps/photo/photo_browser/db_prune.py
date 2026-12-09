"""Offline two-phase pruning of proven redundant media JSON, never media bytes."""
from collections import Counter
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import shlex
import sys
import time
import tempfile

from prune_memory import AdaptiveMemory
from prune_diagnostics import HashPair, create_snapshot, save_snapshot, mismatch_error

from db_audit import DBAudit, link
from db_locks import exclusive_file_lock
from library import EXTENSIONS, uid


FORMAT = 'photo-browser-verified-json-prune-v1'
STRING_MARKER = re.compile(rb'["\\]')
REASONS = {'verified': '현재 DB 정보 및 실제 소스·managed SHA-256 일치',
           'protected_reference': '현재 인덱스 또는 작업·복구 기록에서 참조',
           'historical_metadata_not_covered': '과거에만 있거나 현재와 다른 메타데이터·경로·상태가 있음',
           'missing_current_item': '현재 DB에 같은 media_id가 없음', 'invalid_hash': '과거 항목의 SHA-256 형식 오류',
           'invalid_or_empty_chunk': '미디어 JSON 형식 오류 또는 빈 청크',
           'source_not_verified': '실제 로컬 원본의 존재·SHA-256을 확인할 수 없음 (원격 포함)',
           'managed_not_verified': '현재 managed의 존재·SHA-256을 확인할 수 없음',
           'missing_during_refresh': '계획 갱신 중 후보 파일이 없음을 확인',
           'unreadable_or_invalid_json': 'JSON 읽기·형식·읽기 한도 문제', 'json_changed_after_plan': '계획 후 과거 JSON 내용 변경'}


def signature(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


class SliceExpired(Exception):
    """A resumable time limit, never a verification failure."""


class SliceBudget:
    def __init__(self, seconds):
        if seconds is not None and (not isinstance(seconds, (int, float)) or not 0 < seconds <= 86400):
            raise ValueError('시간 한도는 0초 초과, 86400초 이하여야 합니다.')
        self.seconds, self.started = seconds, time.monotonic()

    def check(self):
        if self.seconds is not None and time.monotonic() - self.started >= self.seconds:
            raise SliceExpired

    def snapshot(self, reason=None):
        return {'max_seconds': self.seconds, 'elapsed_seconds': round(time.monotonic() - self.started, 3),
                'stop_reason': reason}


def slice_files(db, under, connection, budget):
    """Persistent directory frontier; finished folders are not walked again.

    An interrupted folder is re-listed, with completed files skipped by the
    plan's primary key. No complete six-million-path inventory is required.
    """
    connection.execute('CREATE TABLE IF NOT EXISTS scan_folders(path TEXT PRIMARY KEY)')
    if not metadata(connection).get('slice_discovery_started'):
        connection.execute('INSERT OR IGNORE INTO scan_folders VALUES (?)', (under,))
        set_meta(connection, 'slice_discovery_started', True)
        connection.commit()
    while True:
        budget.check()
        row = connection.execute('SELECT path FROM scan_folders ORDER BY path LIMIT 1').fetchone()
        if row is None: return
        relative = row[0]
        if DBAudit.reference(relative) != relative or not (relative == under or relative.startswith(under + '/')):
            raise ValueError('시간 분할 계획의 디렉토리 범위가 올바르지 않습니다.')
        folder = db / relative
        unsafe = False
        for parent in [folder, *folder.parents]:
            if parent == db: break
            if not parent.exists() or link(parent.lstat()):
                unsafe = True; break
        if not unsafe:
            with os.scandir(folder) as entries:
                for entry in entries:
                    budget.check()
                    info = entry.stat(follow_symlinks=False)
                    if link(info): continue
                    path = Path(entry.path)
                    if stat.S_ISDIR(info.st_mode):
                        connection.execute('INSERT OR IGNORE INTO scan_folders VALUES (?)', (path.relative_to(db).as_posix(),))
                    elif stat.S_ISREG(info.st_mode) and path.suffix.lower() == '.json':
                        yield path
        connection.execute('DELETE FROM scan_folders WHERE path=?', (relative,))
        connection.commit()


class VerificationCache:
    """Durable evidence, stored in the existing SQLite plan, not per-file JSON."""
    def __init__(self, connection, memory, force=False):
        self.connection, self.memory, self.force = connection, memory, force
        columns = {row[1] for row in connection.execute('PRAGMA table_info(files)')}
        for name, kind in [('file_signature', 'TEXT'), ('dependency_group', 'INTEGER')]:
            if name not in columns:
                connection.execute(f'ALTER TABLE files ADD COLUMN {name} {kind}')
        connection.executescript(
            'CREATE TABLE IF NOT EXISTS physical_checks(path TEXT PRIMARY KEY,sha TEXT,signature TEXT);'
            'CREATE TABLE IF NOT EXISTS dependency_groups(id INTEGER PRIMARY KEY,digest TEXT UNIQUE,media_ids TEXT);')
        self.stats = Counter(json_reused=0, json_revalidated=0, media_hash_reused=0, media_rehashed=0)

    @staticmethod
    def encoded_signature(info):
        return json.dumps(signature(info), separators=(',', ':'))

    def physical_hit(self, path, sha, info):
        if self.force or not info.st_ino:
            return False
        row = self.connection.execute('SELECT sha,signature FROM physical_checks WHERE path=?', (path,)).fetchone()
        valid = row == (sha.lower(), self.encoded_signature(info))
        if valid: self.stats['media_hash_reused'] += 1
        return valid

    def save_physical(self, path, sha, info):
        self.connection.execute('INSERT OR REPLACE INTO physical_checks VALUES (?,?,?)',
                                (path, sha.lower(), self.encoded_signature(info)))

    def group_for(self, ids):
        values = json.dumps(ids, separators=(',', ':'))
        key = hashlib.sha256(values.encode()).hexdigest()
        result = self.memory.get(('verification-group-key', key))
        if result is None:
            self.connection.execute('INSERT OR IGNORE INTO dependency_groups(digest,media_ids) VALUES (?,?)', (key, values))
            result = self.connection.execute('SELECT id FROM dependency_groups WHERE digest=?', (key,)).fetchone()[0]
            self.memory.put(('verification-group-key', key), result)
        return result

    def ids_for(self, group):
        result = self.memory.get(('verification-group-ids', group))
        if result is None:
            row = self.connection.execute('SELECT media_ids FROM dependency_groups WHERE id=?', (group,)).fetchone()
            if row is None: return None
            ids = json.loads(row[0])
            if not isinstance(ids, list) or not ids or any(not isinstance(mid, str) for mid in ids):
                raise ValueError('계획의 검증 의존 항목이 올바르지 않습니다.')
            result = ids
            self.memory.put(('verification-group-ids', group), result)
        return result


def reference_key(value):
    return value.casefold() if os.name == 'nt' else value


def covers(old, current):
    """Every nonempty historical metadata value must still be represented."""
    if old is None or old == '' or old == [] or old == {}:
        return True
    if isinstance(old, dict):
        return isinstance(current, dict) and all(key in current and covers(value, current[key]) for key, value in old.items())
    if isinstance(old, list):
        return isinstance(current, list) and all(any(covers(value, other) for other in current) for value in old)
    return type(old) == type(current) and old == current


def meaningful(item):
    result = {key: value for key, value in item.items() if key not in {'revision', 'last_seen_at', 'verification', 'locations'}}
    result['locations'] = [{key: value for key, value in loc.items() if key not in {'status', 'verified_at', 'merge_verification'}}
                           for loc in item.get('locations', [])]
    return result


def walk(root, skip_media=False, on_path=None, with_stat=False):
    # Keep one directory iterator per depth, not a list of every pending folder.
    root = Path(root)
    stack = []
    try:
        if on_path: on_path(root)
        stack.append((root, os.scandir(root)))
        while stack:
            folder, entries = stack[-1]
            entry = next(entries, None)
            if entry is None:
                entries.close(); stack.pop(); continue
            if on_path: on_path(Path(entry.path))
            info = entry.stat(follow_symlinks=False)
            if link(info):
                if skip_media: raise ValueError(f'참조 검사 경로에 링크·정션이 있습니다: {entry.path}')
                continue
            if stat.S_ISDIR(info.st_mode):
                if not (skip_media and folder == root and entry.name == 'media'):
                    child = Path(entry.path)
                    if on_path: on_path(child)
                    stack.append((child, os.scandir(child)))
            elif stat.S_ISREG(info.st_mode):
                yield (Path(entry.path), info) if with_stat else Path(entry.path)
    finally:
        for _, entries in stack: entries.close()


def strings(path, maximum, hasher=None, on_read=None):
    """Bounded streaming JSON string scanner, including escaped Unicode paths."""
    token = bytearray()
    inside = escaped = False
    with path.open('rb') as stream:
        while True:
            data = stream.read(1024 * 1024)
            if not data: break
            if hasher is not None: hasher.update(data)
            position = 0
            if escaped:
                token.append(data[0]); position = 1; escaped = False
            while position < len(data):
                if not inside:
                    start = data.find(b'"', position)
                    if start < 0: break
                    token = bytearray(b'"'); inside = True; position = start + 1
                match = STRING_MARKER.search(data, position)
                end = match.end() if match else len(data)
                token.extend(data[position:end]); position = end
                if len(token) > maximum:
                    raise ValueError(f'참조 문자열 읽기 한도 초과: {path}')
                if not match: break
                if match.group() == b'"':
                    yield json.loads(token)
                    token.clear(); inside = False
                elif position == len(data):
                    escaped = True
                else:
                    token.append(data[position]); position += 1
            if on_read: on_read(len(data))
        if inside:
            raise ValueError(f'미완성 JSON 문자열이 있어 참조 확인을 중단합니다: {path}')


@contextmanager
def offline(db, acknowledged, stop_timeout=120, *, automatic=False):
    if not acknowledged:
        raise ValueError('서버 확인·정상 종료를 허용하려면 --server-stopped를 지정하세요.')
    from server_control import ensure_server_stopped
    if not automatic:
        ensure_server_stopped(db, stop_timeout)
    with exclusive_file_lock(db / '.server.lock'), exclusive_file_lock(db / '.write.lock'):
        from source_health import audit_lock
        with audit_lock(db):
            if (db / '.photo-browser-pair-pending.json').exists():
                raise ValueError('미완료 DB 경로 트랜잭션이 있습니다. 먼저 정상 실행하여 복구하세요.')
            for path in (db / 'jobs').glob('*.json'):
                with path.open('rb') as stream:
                    prefix = stream.read(65536)
                found = re.search(rb'"status"\s*:\s*"([^"\\]+)"', prefix)
                if not found:
                    raise ValueError(f'작업 상태를 확인할 수 없습니다: {path}')
                if found.group(1) in {b'queued', b'running', b'stopping'}:
                    raise ValueError(f'실행·대기 상태의 작업 기록이 있습니다: {path}. 먼저 중지·저장 또는 복구하세요.')
            yield


class DiskSet:
    def __init__(self, connection):
        self.connection, self.count = connection, 0
        connection.execute('CREATE TABLE protected(path TEXT PRIMARY KEY) WITHOUT ROWID')

    def add(self, path):
        self.count += self.connection.execute('INSERT OR IGNORE INTO protected VALUES (?)', (path,)).rowcount

    def __contains__(self, path):
        return self.connection.execute('SELECT 1 FROM protected WHERE path=?', (path,)).fetchone() is not None

    def __len__(self): return self.count


class DiskItems:
    def __init__(self, connection, memory):
        self.connection, self.memory, self.count = connection, memory, 0
        connection.execute('CREATE TABLE items(id TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID')

    def __contains__(self, mid):
        return self.connection.execute('SELECT 1 FROM items WHERE id=?', (mid,)).fetchone() is not None

    def __setitem__(self, mid, item):
        self.connection.execute('INSERT INTO items VALUES (?,?)', (mid, json.dumps(item, ensure_ascii=True)))
        self.count += 1

    def get(self, mid):
        if mid is None: return None
        key = ('item', mid)
        value = self.memory.get(key)
        if value is not None: return value
        row = self.connection.execute('SELECT value FROM items WHERE id=?', (mid,)).fetchone()
        if row is None: return None
        value = json.loads(row[0])
        self.memory.put(key, value)
        return value

    def __getitem__(self, mid):
        value = self.get(mid)
        if value is None: raise KeyError(mid)
        return value

    def __len__(self): return self.count


@contextmanager
def working_context(db, maximum, progress, memory_budget_mib, prepare=None, *, full_preflight=False, fingerprint_version=2):
    from prune_preflight_cache import PreflightCache, CacheInvalid
    if fingerprint_version not in {1, 2}: raise ValueError('지원하지 않는 사전 검증 해시 버전입니다.')
    memory = AdaptiveMemory(memory_budget_mib)
    if hasattr(progress, 'set_memory_provider'): progress.set_memory_provider(memory.snapshot)
    if prepare is not None: prepare()
    for attempt in range(2):
        cache = None
        connection = None
        with tempfile.TemporaryDirectory(prefix='photo-db-prune-') as temporary:
            try:
                cache = PreflightCache(db, maximum, force=full_preflight or fingerprint_version == 1 or attempt > 0)
                connection = sqlite3.connect(str(Path(temporary) / 'lookup.sqlite'))
                tune_sqlite(connection)
                connection.execute('PRAGMA journal_mode=OFF')
                if progress: progress('prep-cache-path', 0, str(cache.path))
                context = Context(db, maximum, progress, connection, memory, cache, fingerprint_version)
            except CacheInvalid:
                if cache: cache.close(); cache = None
                if attempt: raise
                PreflightCache.remove(Path(db) / '.prune-preflight.sqlite')
                if progress: progress('prep-cache-rebuild', 0, str(db))
                continue
            else:
                # Exceptions from deletion/planning must never trigger a retry.
                try: yield context
                finally:
                    if cache: cache.close(); cache = None
                return
            finally:
                if cache: cache.close()
                if connection: connection.close()


def tune_sqlite(connection):
    connection.execute('PRAGMA cache_size=-512')
    connection.execute('PRAGMA mmap_size=0')
    connection.execute('PRAGMA temp_store=FILE')


class PruneAudit(DBAudit):
    def __init__(self, db, maximum, memory):
        self.memory = memory
        super().__init__(db, maximum)

    def read_bytes(self, relative, limit=None):
        path = self.safe_file(relative)
        before = signature(path.stat())
        size, maximum = before[2], limit or self.max_json_bytes
        if size > maximum: raise ValueError('JSON 읽기 한도를 초과했습니다.')
        self.memory.require_json(size)
        # BufferedReader.read(maximum) can allocate the entire maximum even
        # for a tiny file. Use the observed size, and reject concurrent growth.
        with path.open('rb') as stream:
            data = stream.read(size + 1)
        if len(data) != size or signature(path.stat()) != before:
            raise ValueError('JSON이 읽는 동안 변경되었습니다.')
        return data


class Context:
    def __init__(self, db, maximum, progress, connection, memory, cache, fingerprint_version):
        self.connection, self.memory = connection, memory
        original_progress = progress
        def report(phase, count, path):
            memory.check()
            if original_progress: original_progress(phase, count, path)
        progress = report
        if progress: progress('initializing', 0, str(db))
        self.audit = PruneAudit(db, maximum, memory)
        if self.audit.manifest is None:
            raise ValueError('현재 index.json을 정상적으로 읽어야 정리할 수 있습니다.')
        self.db, self.maximum, self.progress = self.audit.db, maximum, progress
        if progress: progress('config', 0, 'config.json')
        self.config = json.loads(self.audit.read_bytes('config.json'))
        self.managed = Path(self.config['managed_root']).expanduser().resolve()
        if self.managed == self.db or self.managed.is_relative_to(self.db) or self.db.is_relative_to(self.managed):
            raise ValueError('DB와 managed 경로가 겹쳐 정리할 수 없습니다.')
        self.items = DiskItems(connection, memory)
        fingerprint = hashlib.sha256()
        self.fingerprint_version = fingerprint_version
        create_snapshot(connection, 'observed_references')
        self.protected = DiskSet(connection)
        connection.execute('CREATE TABLE current(path TEXT PRIMARY KEY, size INTEGER) WITHOUT ROWID')
        connection.execute('CREATE TABLE refs(path TEXT PRIMARY KEY, size INTEGER) WITHOUT ROWID')
        progress('prep-discovery', 0, str(self.db))
        from prune_capacity import allocated_size
        current_files = current_bytes = allocated_bytes = 0
        allocation_estimated = False
        for path in self.audit.current:
            self.protected.add(reference_key(path))
            info = self.audit.safe_file(path).stat()
            size = info.st_size
            disk_bytes, estimated = allocated_size(info)
            allocated_bytes += disk_bytes
            allocation_estimated |= estimated
            current_files += 1; current_bytes += size
            connection.execute('INSERT INTO current VALUES (?,?)', (path, size))
            progress('discovering-references', current_files, path)
        # Release index item-ID lists and path sets before reading photo chunks.
        self.audit.current.clear()
        self.audit.manifest = None
        reference_files = reference_bytes = 0
        duplicate_files = duplicate_bytes = duplicate_allocated = 0
        discovered = current_files
        def inventory(path):
            nonlocal discovered
            discovered += 1
            progress('discovering-references', discovered, str(path))
        for path, info in walk(self.db, skip_media=True, on_path=inventory, with_stat=True):
            if path.suffix.lower() in {'.json', '.jsonl'}:
                connection.execute('INSERT INTO refs VALUES (?,?)', (path.relative_to(self.db).as_posix(), info.st_size))
                reference_files += 1; reference_bytes += info.st_size
                disk_bytes, estimated = allocated_size(info)
                allocated_bytes += disk_bytes
                allocation_estimated |= estimated
                if path.relative_to(self.db).parts[0] == 'duplicates':
                    duplicate_files += 1
                    duplicate_bytes += info.st_size
                    duplicate_allocated += disk_bytes
        connection.commit()
        progress('prep-total-files', current_files + reference_files, str(self.db))
        progress('prep-total-bytes', current_bytes + reference_bytes, str(self.db))
        for phase, value in (('prep-total-allocated', allocated_bytes), ('prep-allocation-estimated', int(allocation_estimated)),
                             ('prep-duplicates-files', duplicate_files), ('prep-duplicates-bytes', duplicate_bytes),
                             ('prep-duplicates-allocated', duplicate_allocated)):
            progress(phase, value, str(self.db))
        completed_files = completed_bytes = 0
        progress('prep-reference-start', 0, str(self.db))
        def reference_read(size):
            nonlocal completed_bytes
            completed_bytes += size
            progress('prep-work', completed_bytes, relative)
        def cache_progress():
            progress('prep-cache-reused', cache.stats['reused'], str(cache.path))
            progress('prep-cache-rechecked', cache.stats['rechecked'], str(cache.path))
        for relative, inventory_size in connection.execute('SELECT path,size FROM refs ORDER BY path'):
            path = self.audit.safe_file(relative)
            if progress: progress('references', len(self.protected), relative)
            info = path.stat()
            before = signature(info)
            progress('prep-file-bytes', before[2], relative)
            sha = cache.hit('reference', relative, info)
            if sha is not None:
                for target, _ in cache.rows('reference', relative): self.protected.add(target)
                completed_bytes += before[2]
                progress('prep-work', completed_bytes, relative)
            else:
                cache.begin('reference', relative, info)
                file_hash = hashlib.sha256()
                if fingerprint_version == 1:
                    fingerprint.update(relative.encode()); fingerprint.update(b'\0' + str(before[2]).encode() + b'\0')
                def protect(target):
                    self.protected.add(target)
                    cache.add('reference', relative, target)
                hasher = HashPair(fingerprint, file_hash) if fingerprint_version == 1 else file_hash
                for value in strings(path, maximum, hasher, reference_read):
                    value = value.replace('\\', '/')
                    position = value.lower().find('media/')
                    if value.lower().endswith('.json') and position >= 0 and (position == 0 or value[position - 1] == '/'):
                        protect(reference_key(self.audit.reference(value[position:])))
                    for match in re.finditer(r'(?:^|/)(media/[^\s"<>]*?\.json)(?=$|[\s"<>])', value, re.I):
                        try: protect(reference_key(self.audit.reference(match.group(1))))
                        except ValueError: raise ValueError(f'안전하게 해석할 수 없는 미디어 참조: {relative}')
                sha = file_hash.hexdigest()
                if signature(path.stat()) != before:
                    raise ValueError('참조 기록이 검사 중 변경되었습니다. 서버·작업을 종료하세요.')
                cache.finish('reference', relative, sha)
            if signature(path.stat()) != before: raise ValueError(f'참조 기록이 검사 중 변경되었습니다: {relative}')
            connection.execute('INSERT INTO observed_references VALUES (?,?,?,?)', ('reference', relative, before[2], sha))
            completed_files += 1
            cache_progress()
            progress('prep-files', completed_files, relative)
        progress('prep-current-start', 0, str(self.db))
        for relative, inventory_size in connection.execute('SELECT path,size FROM current ORDER BY path'):
            path = self.audit.safe_file(relative)
            info = path.stat()
            before = signature(info)
            if info.st_size > maximum: raise ValueError('JSON 읽기 한도를 초과했습니다.')
            progress('prep-file-bytes', info.st_size, relative)
            sha = cache.hit('current', relative, info)
            if sha is None:
                cache.begin('current', relative, info)
                data = self.audit.read_bytes(relative)
                sha = hashlib.sha256(data).hexdigest()
                page = json.loads(data)
                if not isinstance(page.get('items'), list): raise ValueError(f'현재 청크 items 형식 오류: {relative}')
                rows = ((item['media_id'], json.dumps(item, ensure_ascii=True)) for item in page['items'])
            else:
                page = data = None
                rows = cache.rows('current', relative)
            for item_number, (mid, value) in enumerate(rows, 1):
                if mid in self.items: raise ValueError('현재 DB에 중복 media_id가 있어 정리를 중단합니다.')
                connection.execute('INSERT INTO items VALUES (?,?)', (mid, value))
                self.items.count += 1
                if page is not None: cache.add('current', relative, mid, value)
                if len(self.items) % 1000 == 0:
                    progress('current', len(self.items), relative)
                    if page is not None:
                        progress('prep-work', completed_bytes + inventory_size * item_number // len(page['items']), relative)
            if signature(path.stat()) != before: raise ValueError(f'현재 청크가 검사 중 변경되었습니다: {relative}')
            if page is not None: cache.finish('current', relative, sha)
            if fingerprint_version == 1:
                fingerprint.update(relative.encode()); fingerprint.update(bytes.fromhex(sha))
            connection.execute('INSERT INTO observed_references VALUES (?,?,?,?)', ('current', relative, info.st_size, sha))
            completed_bytes += inventory_size
            completed_files += 1
            cache_progress()
            progress('prep-work', completed_bytes, relative)
            progress('prep-files', completed_files, relative)
            page = data = rows = None
            progress('current', len(self.items), relative)
        if fingerprint_version == 2:
            # A versioned file-hash manifest supports reuse; raw SHA state cannot
            # be reconstructed from per-file digests used by legacy plans.
            for row in connection.execute('SELECT role,path,size,sha256 FROM observed_references ORDER BY role,path'):
                fingerprint.update(json.dumps(row, ensure_ascii=True).encode() + b'\n')
        cache.complete()
        self.preflight_cache_stats = dict(cache.stats)
        self.fingerprint = fingerprint.hexdigest()
        connection.commit()
        self.verification_cache = None
        self.last_ids = None
        self.slice_budget = None
        progress('prep-complete', completed_files, str(self.db))

    def physical(self, location, item, role):
        if self.slice_budget: self.slice_budget.check()
        if location.get('protocol') != 'file' or not location.get('path'):
            return False
        path = Path(location['path']).expanduser().absolute()
        if self.progress: self.progress('hash-stat', self.memory.snapshot()['cache_entries'], str(path))
        if path.suffix.lower() not in EXTENSIONS:
            return False
        # No symlinks/junctions, including ancestor directories.
        for parent in [path, *path.parents]:
            info = parent.lstat()
            if link(info): return False
        resolved = path.resolve()
        if resolved.is_relative_to(self.db): return False
        if role == 'managed' and (not resolved.is_relative_to(self.managed) or resolved.is_relative_to(self.managed / '.trash')):
            return False
        before = path.stat()
        if not stat.S_ISREG(before.st_mode) or before.st_size != item['size_bytes']:
            return False
        key = (str(resolved), signature(before), item['sha256'])
        cached = self.memory.get(('physical', key))
        if cached is not None:
            return cached
        cache = self.verification_cache
        if cache and cache.physical_hit(str(resolved), item['sha256'], before):
            self.memory.put(('physical', key), True)
            return True
        if cache: cache.stats['media_rehashed'] += 1
        if self.progress: self.progress('hash', self.memory.snapshot()['cache_entries'], str(path))
        digest = hashlib.sha256()
        read_bytes = 0
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                if self.slice_budget: self.slice_budget.check()
                digest.update(block)
                read_bytes += len(block)
                if self.progress: self.progress('hash-bytes', read_bytes, str(path))
        valid = signature(path.stat()) == signature(before) and digest.hexdigest() == item['sha256'].lower()
        self.memory.put(('physical', key), valid)
        if valid and cache:
            cache.save_physical(str(resolved), item['sha256'], before)
        return valid

    def covered(self, data):
        self.last_ids = None
        sha = hashlib.sha256(data).hexdigest()
        # Cache parsed coverage, but re-stat/reverify physical references on every use.
        cached = self.memory.get(('chunk', sha))
        if cached is not None:
            reason, ids = cached
        else:
            page = json.loads(data)
            if not isinstance(page, dict) or not isinstance(page.get('items'), list) or not page['items']:
                return 'invalid_or_empty_chunk'
            reason, ids = '', []
            for old in page['items']:
                if not isinstance(old, dict):
                    return 'invalid_or_empty_chunk'
                current = self.items.get(old.get('media_id'))
                if not current:
                    reason = 'missing_current_item'; break
                if not re.fullmatch('[0-9a-fA-F]{64}', str(old.get('sha256', ''))):
                    reason = 'invalid_hash'; break
                if not covers(meaningful(old), meaningful(current)):
                    reason = 'historical_metadata_not_covered'; break
                ids.append(current['media_id'])
        self.memory.put(('chunk', sha), (reason, ids))
        if reason: return reason
        reason = self.verify_ids(ids)
        if reason == 'verified': self.last_ids = ids
        return reason

    def verify_ids(self, ids):
        for mid in ids:
            item = self.items.get(mid)
            if item is None: return 'missing_current_item'
            for role in ('source', 'managed'):
                found = False
                for location in item['locations']:
                    if location['role'] != role or (role == 'managed' and location.get('status') != 'available'):
                        continue
                    try:
                        if self.physical(location, item, role):
                            found = True; break
                    except OSError:
                        continue
                if not found: return role + '_not_verified'
        return 'verified'


def connect_plan(path, create=False, readonly=False):
    path = Path(path).expanduser().absolute()
    if path.is_symlink() or (path.exists() and link(path.lstat())):
        raise ValueError('계획 파일은 링크·정션일 수 없습니다.')
    if create:
        # Exclusive creation protects unrelated files from accidental overwrite.
        with path.open('xb'): pass
    elif not path.is_file():
        raise ValueError('계획 파일이 없습니다.')
    connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) if readonly else sqlite3.connect(str(path))
    connection.execute('PRAGMA trusted_schema=OFF')
    connection.execute('PRAGMA synchronous=FULL')
    tune_sqlite(connection)
    if create:
        connection.executescript('CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);'
                                'CREATE TABLE files(path TEXT PRIMARY KEY,sha TEXT,size INTEGER,verdict TEXT,reason TEXT,state TEXT);')
    return connection


@contextmanager
def contextmanager_plan(path):
    connection = connect_plan(path, readonly=True)
    try: yield connection
    finally: connection.close()


def set_meta(connection, key, value):
    connection.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (key, json.dumps(value)))


def metadata(connection):
    result = {key: json.loads(value) for key, value in connection.execute('SELECT key,value FROM meta')}
    if result.get('format') != FORMAT:
        raise ValueError('지원하는 JSON 정리 계획 파일이 아닙니다.')
    return result


def summary(connection, path, progress=None):
    if progress: progress('status-metadata', 0, str(path))
    meta = metadata(connection)
    if progress: progress('status-plan-id', 0, meta['plan_id'])
    samples, kept_samples = None, None
    if progress is None:
        counts = {state: {'files': count, 'bytes': size or 0} for state, count, size in connection.execute(
            'SELECT state,COUNT(*),SUM(size) FROM files GROUP BY state')}
        reasons = dict(connection.execute('SELECT reason,COUNT(*) FROM files GROUP BY reason'))
    else:
        # A bounded single pass gathers counts, reasons and samples together.
        progress('status-counting', 0, str(path))
        total = connection.execute('SELECT COUNT(*) FROM files').fetchone()[0]
        progress('status-total', total, str(path))
        counts, reasons, samples, kept_samples = {}, {}, [], []
        processed = 0
        cursor = connection.execute('SELECT path,size,state,reason,verdict FROM files')
        while True:
            batch = cursor.fetchmany(1000)
            if not batch: break
            for relative, size, state, reason, verdict in batch:
                values = counts.setdefault(state, {'files': 0, 'bytes': 0})
                values['files'] += 1; values['bytes'] += size or 0
                reasons[reason] = reasons.get(reason, 0) + 1
                if verdict == 'eligible' and len(samples) < 20:
                    samples.append({'path': relative, 'size_bytes': size, 'state': state})
                if state in {'kept', 'kept_after_change'} and len(kept_samples) < 20:
                    kept_samples.append({'path': relative, 'reason': reason})
            processed += len(batch)
            progress('status-records', processed, str(path))
        progress('status-complete', processed, str(path))
    from prune_capacity import deletion_summary
    command = [sys.executable, str(Path(__file__).with_name('cli.py')), '--db', meta['db'], 'db-prune-apply',
               '--plan', str(Path(path).resolve()), '--server-stopped', '--confirm', meta['plan_id']]
    return {**meta, 'plan': str(Path(path).resolve()), 'counts': counts, 'reasons': reasons,
            'deletion': deletion_summary(counts),
            'reason_labels': {reason: REASONS.get(reason, reason) for reason in reasons},
            'next_steps': ['현재 DB·소스·managed 파일이 변경되지 않도록 서버 종료 상태를 유지하세요.',
                           'counts.pending와 samples를 확인하세요. 삭제할 파일 수와 논리 용량입니다.',
                           'apply_command_posix 또는 apply_command_powershell로 검증 후 영구 삭제합니다.',
                           '중단 후 같은 실행 명령을 반복하면 미처리 후보부터 이어서 확인합니다.'],
            'apply_command_posix': shlex.join(command),
            'apply_command_powershell': '& ' + ' '.join("'" + value.replace("'", "''") + "'" for value in command),
            'samples': samples if samples is not None else [{'path': row[0], 'size_bytes': row[1], 'state': row[2]} for row in connection.execute(
                "SELECT path,size,state FROM files WHERE verdict='eligible' LIMIT 20")],
            'kept_samples': kept_samples if kept_samples is not None else [{'path': row[0], 'reason': row[1]} for row in connection.execute(
                "SELECT path,reason FROM files WHERE state IN ('kept','kept_after_change') LIMIT 20")],
            'warning': '삭제 대상은 과거 미디어 JSON뿐입니다. 삭제 후 되돌리기는 지원하지 않습니다. 실제 소스·managed 파일과 현재 DB·복구 기록은 삭제하지 않습니다.'}


def validate_plan_path(db, plan):
    plan = Path(plan).expanduser().resolve()
    db = Path(db).expanduser().resolve()
    if plan == db or plan.is_relative_to(db):
        raise ValueError('SQLite 계획 파일은 DB 디렉토리 밖에 저장하세요.')
    return plan


def count_prune_json(db, under='media', plan=None, resume=False, max_files=None, progress=None):
    """Count observed JSON paths only; no parsing, hashing, locks or DB writes."""
    db = Path(db).expanduser().resolve()
    if not db.is_dir(): raise ValueError('DB 디렉토리가 없습니다.')
    under = DBAudit.reference(under)
    if under != 'media' and not under.startswith('media/'):
        raise ValueError('--under는 media 또는 그 하위 디렉토리여야 합니다.')
    folder = db
    for part in under.split('/'):
        folder = folder / part
        if link(folder.lstat()) or not folder.is_dir():
            raise ValueError('안전한 media 하위 디렉토리가 아닙니다.')
    connection = None
    try:
        if resume:
            if not plan: raise ValueError('--resume 개수 조회에는 --plan이 필요합니다.')
            path = validate_plan_path(db, plan)
            if not path.is_file() or link(path.lstat()): raise ValueError('계획 파일이 없거나 안전하지 않습니다.')
            connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
            connection.execute('PRAGMA trusted_schema=OFF')
            tune_sqlite(connection)
            meta = metadata(connection)
            if meta['db'] != str(db) or meta['under'] != under:
                raise ValueError('계획의 DB·대상 범위가 다릅니다. 동일한 --db와 --under를 지정하세요.')
            if meta['status'] not in {'planning', 'partial', 'ready'}:
                raise ValueError('삭제를 시작한 계획은 검사 이어하기 개수를 조회할 수 없습니다. db-prune-status를 사용하세요.')
        total = planned = 0
        for path in walk(folder, on_path=(lambda path: progress('count', total, str(path))) if progress else None):
            if path.suffix.lower() != '.json': continue
            total += 1
            if connection and connection.execute('SELECT 1 FROM files WHERE path=?', (path.relative_to(db).as_posix(),)).fetchone():
                planned += 1
            if progress: progress('count', total, str(path))
        remaining = total - planned
        if progress:
            progress('count-total', total, str(folder))
            progress('count', total, str(folder))
        return {'status': 'counted', 'db': str(db), 'under': under,
                'total_json_files': total, 'already_planned_json_files': planned,
                'remaining_json_files': remaining,
                'invocation_json_files': min(remaining, max_files) if max_files else remaining,
                'resume': resume, 'read_only': True,
                'note': '현재·보호 청크를 포함한 검사 범위의 JSON 파일 수입니다. 삭제 가능한 파일 수가 아닙니다. 실행 중 파일이 변경되면 실제 검사 개수와 달라질 수 있습니다.'}
    finally:
        if connection: connection.close()


def plan_prune(db, plan, stopped=False, resume=False, maximum=64 * 1024 * 1024, max_files=None, under='media', progress=None, stop_timeout=120, memory_budget_mib=None, *, retention=None, full_preflight=False, max_seconds=None, continue_plan=False):
    budget = SliceBudget(max_seconds)
    if continue_plan and not resume:
        raise ValueError('--continue-plan에는 --resume이 필요합니다.')
    db = Path(db).expanduser().resolve()
    if not db.is_dir(): raise ValueError('DB 디렉토리가 없습니다.')
    plan = validate_plan_path(db, plan)
    if not resume and plan.exists():
        raise ValueError('계획 파일이 이미 있습니다. --resume 또는 새 파일명을 사용하세요. DB 변경 시 db-prune-refresh로 갱신하세요.')
    under = DBAudit.reference(under)
    if under != 'media' and not under.startswith('media/'):
        raise ValueError('--under는 media 또는 그 하위 디렉토리여야 합니다.')
    if progress: progress('waiting-server', 0, str(db))
    fingerprint_version = 2
    if resume:
        with contextmanager_plan(plan) as existing:
            fingerprint_version = metadata(existing).get('fingerprint_version', 1)
    with offline(db, stopped, stop_timeout, automatic=retention is not None), working_context(db, maximum, progress, memory_budget_mib, full_preflight=full_preflight, fingerprint_version=fingerprint_version) as context:
        progress = context.progress
        for source in context.config.get('sources', []):
            if source.get('protocol', 'file') == 'file' and plan.is_relative_to(Path(source['root']).expanduser().resolve()):
                raise ValueError('계획 파일은 원본 폴더 밖에 저장하세요.')
        if plan.is_relative_to(context.managed): raise ValueError('계획 파일은 managed 밖에 저장하세요.')
        folder = db / under
        if progress: progress('validating-scope', 0, str(folder))
        if not folder.is_dir() or folder.is_symlink() or not folder.resolve().is_relative_to(db / 'media'):
            raise ValueError('안전한 media 하위 디렉토리가 아닙니다.')
        connection = connect_plan(plan, create=not resume)
        try:
            cache = context.verification_cache = VerificationCache(connection, context.memory)
            if resume:
                meta = metadata(connection)
                if meta['db'] != str(db) or meta['under'] != under:
                    raise ValueError('DB 또는 대상 경로가 변경되었습니다. 원래 경로를 확인하거나 새 계획을 만드세요.')
                if meta['fingerprint'] != context.fingerprint:
                    raise mismatch_error(connection, context, plan, 'DB·참조 기록이 계획 이후 변경되었습니다. 새 계획을 만드세요.')
                if meta['status'] not in {'planning', 'partial', 'ready'}:
                    if not continue_plan or meta['status'] not in {'completed', 'partial_apply', 'applying'}:
                        raise ValueError('삭제를 시작한 계획은 --continue-plan과 --resume으로만 검사 재개할 수 있습니다.')
                    if connection.execute("SELECT 1 FROM files WHERE verdict='eligible' AND state IN ('pending','deleting') LIMIT 1").fetchone():
                        raise ValueError('미처리 삭제 후보가 있습니다. db-prune-apply로 먼저 처리하세요.')
            else:
                for key, value in {'format': FORMAT, 'plan_id': uid(), 'db': str(db), 'under': under,
                                   'fingerprint': context.fingerprint, 'fingerprint_version': 2, 'maximum': maximum, 'status': 'planning'}.items():
                    set_meta(connection, key, value)
                save_snapshot(connection, context.connection)
                connection.commit()
            count, partial, slice_reason = 0, False, None
            context.slice_budget = budget
            try:
                budget.check()
                timed = max_seconds is not None or metadata(connection).get('slice_discovery_started')
                previous = 0
                total = 0
                for path in (() if timed else walk(folder, on_path=(lambda path: progress('counting', total, str(path))) if progress else None)):
                    if path.suffix.lower() != '.json': continue
                    relative = path.relative_to(db).as_posix()
                    total += 1
                    if resume and connection.execute('SELECT 1 FROM files WHERE path=?', (relative,)).fetchone():
                        previous += 1
                if not timed and (not resume or 'initial_json_files' not in meta):
                    set_meta(connection, 'initial_json_files', total)
                    set_meta(connection, 'initial_count_reconstructed', resume)
                if not timed:
                    set_meta(connection, 'current_json_files', total)
                    set_meta(connection, 'previous_json_files', previous)
                else:
                    # Older plans may contain a pre-deletion full count. It is
                    # no longer a current count once time slices start applying.
                    set_meta(connection, 'current_json_files', None)
                    set_meta(connection, 'previous_json_files', None)
                connection.commit()
                baseline = metadata(connection)
                if progress and not timed:
                    phase = 'plan-reconstructed' if baseline['initial_count_reconstructed'] else 'plan-initial'
                    progress(phase, baseline['initial_json_files'], str(folder))
                    progress('plan-previous', previous, str(folder))
                    progress('plan-scope', total, str(folder))
                    remaining = total - previous
                    progress('plan-total', min(remaining, max_files) if max_files else remaining, str(folder))
                paths = slice_files(db, under, connection, budget) if timed else walk(folder, on_path=(lambda path: progress('plan-walk', count, str(path))) if progress else None)
                for path in paths:
                    budget.check()
                    if path.suffix.lower() != '.json': continue
                    relative = path.relative_to(db).as_posix()
                    if connection.execute('SELECT 1 FROM files WHERE path=?', (relative,)).fetchone(): continue
                    if progress: progress('plan-check', count, relative)
                    before = path.stat()
                    size, sha, reason = before.st_size, None, 'protected_reference'
                    file_signature, group = None, None
                    if reference_key(relative) not in context.protected:
                        try:
                            data = context.audit.read_bytes(relative)
                            sha = hashlib.sha256(data).hexdigest()
                            reason = context.covered(data)
                            if reason == 'verified':
                                if signature(path.stat()) != signature(before):
                                    reason = 'json_changed_after_plan'
                                else:
                                    file_signature = cache.encoded_signature(before)
                                    group = cache.group_for(context.last_ids)
                        except (OSError, ValueError, KeyError, TypeError) as exc:
                            reason = 'unreadable_or_invalid_json'
                    eligible = reason == 'verified'
                    connection.execute('INSERT INTO files(path,sha,size,verdict,reason,state,file_signature,dependency_group) VALUES (?,?,?,?,?,?,?,?)',
                                       (relative, sha, size, 'eligible' if eligible else 'kept', reason, 'pending' if eligible else 'kept', file_signature, group))
                    count += 1
                    if count % 100 == 0: connection.commit()
                    if progress: progress('plan', count, relative)
                    if max_files and count >= max_files:
                        partial = True; break
            except SliceExpired:
                partial, slice_reason = True, 'time_limit'
            except KeyboardInterrupt:
                partial = True
                slice_reason = 'KeyboardInterrupt'
            finally:
                if 'paths' in locals() and hasattr(paths, 'close'): paths.close()
            if retention is not None and not partial:
                from retention import filter_plan
                filter_plan(db, connection, retention)
            set_meta(connection, 'status', 'partial' if partial else 'ready')
            if max_seconds is not None or metadata(connection).get('slice_discovery_started'):
                set_meta(connection, 'slice_discovery_complete', not partial)
            set_meta(connection, 'last_plan_slice', dict(budget.snapshot(slice_reason), processed_files=count))
            connection.commit()
            if progress: progress('summary', count, str(plan))
            return summary(connection, plan)
        finally:
            connection.close()


def apply_prune(db, plan, confirm, stopped=False, max_files=None, progress=None, stop_timeout=120, memory_budget_mib=None, reverify_all=False, *, automatic=False, full_preflight=False, max_seconds=None):
    budget = SliceBudget(max_seconds)
    db = Path(db).expanduser().resolve()
    plan = validate_plan_path(db, plan)
    if progress: progress('opening-plan', 0, str(plan))
    connection = connect_plan(plan)
    try:
        meta = metadata(connection)
        if meta['status'] in {'refreshing', 'partial_refresh'}:
            raise ValueError('계획 갱신이 완료되지 않았습니다. db-prune-refresh --resume으로 완료한 후 적용하세요.')
        if meta['db'] != str(db) or confirm != meta['plan_id']:
            raise ValueError('DB 경로와 --confirm 계획 ID를 정확히 지정하세요.')
        if progress: progress('waiting-server', 0, str(db))
        totals = {}
        def prepare_apply():
            if progress: progress('delete-counting', 0, str(plan))
            started = time.monotonic()
            row = connection.execute("SELECT COUNT(*),COALESCE(SUM(CASE WHEN verdict='eligible' AND state IN ('pending','deleting') THEN 1 ELSE 0 END),0),"
                                     "COALESCE(SUM(CASE WHEN verdict='eligible' AND state IN ('pending','deleting') THEN size ELSE 0 END),0),"
                                     "COALESCE(SUM(CASE WHEN verdict='eligible' AND state IN ('deleted','recovered_deleted','already_missing','kept_after_change') THEN 1 ELSE 0 END),0),"
                                     "COALESCE(SUM(CASE WHEN verdict='eligible' AND state='deleting' THEN 1 ELSE 0 END),0) FROM files").fetchone()
            totals.update(rows=row[0], files=row[1], bytes=row[2], previous=row[3], inflight=row[4])
            run_bytes = row[2]
            if max_files and row[1] > max_files:
                run_bytes = connection.execute("SELECT COALESCE(SUM(size),0) FROM (SELECT size FROM files WHERE verdict='eligible' "
                                               "AND state IN ('pending','deleting') LIMIT ?)", (max_files,)).fetchone()[0]
            # Previous measured finalization is preferable; SQL scan x2 is an
            # explicitly marked first-run heuristic, refined during finalization.
            baseline = meta.get('last_apply_summary_seconds')
            if not isinstance(baseline, (float, int)) or baseline < 0:
                baseline = max(.1, (time.monotonic() - started) * 2)
                source = 'apply-finalize-scan'
            else:
                source = 'apply-finalize-history'
            last_run = meta.get('last_apply_run') or {}
            if not isinstance(last_run, dict): last_run = {}
            resuming = row[4] > 0 or meta.get('status') in {'applying', 'partial_apply'} or last_run.get('state') in {'running', 'interrupted', 'failed', 'limited', 'finalizing'}
            if progress:
                progress('apply-previous-total', row[3], str(plan))
                progress('apply-previous-inflight', row[4], str(plan))
                previous_base = last_run.get('previous_processed_files')
                if isinstance(previous_base, int) and 0 <= previous_base <= row[3]:
                    progress('apply-previous-run', row[3] - previous_base, str(plan))
                progress('apply-resuming', int(resuming), str(plan))
                for phase, value in (('apply-scope-total', row[1]), ('apply-scope-bytes', row[2]),
                                     ('apply-run-total', min(row[1], max_files) if max_files else row[1]),
                                     ('apply-run-bytes', run_bytes), (source, round(baseline * 1000))):
                    progress(phase, value, str(plan))
        with offline(db, stopped, stop_timeout, automatic=automatic), working_context(db, meta['maximum'], progress, memory_budget_mib, prepare_apply, full_preflight=full_preflight or reverify_all, fingerprint_version=meta.get('fingerprint_version', 1)) as context:
            progress = context.progress
            if context.fingerprint != meta['fingerprint']:
                raise mismatch_error(connection, context, plan, '현재 DB 또는 복구 참조가 계획 이후 변경되었습니다. 삭제하지 않고 중단합니다.')
            cache = context.verification_cache = VerificationCache(connection, context.memory, force=reverify_all)
            context.slice_budget = budget
            count, partial = 0, False
            current_path = ''
            stop_error = None
            stop_reason = None
            run = {'id': uid(), 'previous_processed_files': totals['previous'], 'inflight_at_start': totals['inflight']}
            def save_run(state):
                run.update(state=state, processed_files=count,
                           cumulative_processed_files=totals['previous'] + count,
                           remaining_files=max(0, totals['files'] - count), last_path=current_path,
                           stop_reason=stop_reason)
                set_meta(connection, 'last_apply_run', run)
            set_meta(connection, 'status', 'applying')
            save_run('running'); connection.commit()
            try:
                total = totals['files']
                if progress: progress('delete-total', min(total, max_files) if max_files else total, str(plan))
                cursor = connection.execute("SELECT path,sha,state,file_signature,dependency_group FROM files WHERE verdict='eligible' AND state IN ('pending','deleting')")
                while True:
                    if count >= total: break
                    budget.check()
                    batch = cursor.fetchmany(min(100, max_files - count) if max_files else 100)
                    if not batch: break
                    for relative, *_ in batch:
                        if not relative.startswith('media/') or not relative.lower().endswith('.json') or reference_key(relative) in context.protected:
                            raise ValueError('계획에 보호 대상 또는 media 밖 경로가 있어 삭제하지 않습니다.')
                    # Durably reserve the batch before any unlink. A crash can be
                    # reconciled from presence + hash without one fsync per file.
                    connection.executemany("UPDATE files SET state='deleting' WHERE path=?", [(row[0],) for row in batch])
                    save_run('running')
                    connection.commit()
                    for relative, expected, state, planned_signature, group in batch:
                        budget.check()
                        current_path = relative
                        if progress: progress('delete-check', count, relative)
                        try:
                            path = context.audit.safe_file(relative)
                        except FileNotFoundError:
                            connection.execute('UPDATE files SET state=? WHERE path=?', ('recovered_deleted' if state == 'deleting' else 'already_missing', relative))
                        else:
                            info = path.stat()
                            before = signature(info)
                            if automatic and planned_signature != cache.encoded_signature(info):
                                connection.execute("UPDATE files SET state='kept_after_change',reason='json_changed_after_plan' WHERE path=?", (relative,))
                                count += 1
                                if progress: progress('delete', count, relative)
                                continue
                            ids = None
                            if not reverify_all and before[1] and planned_signature == cache.encoded_signature(info) and group is not None:
                                ids = cache.ids_for(group)
                            if ids is not None:
                                cache.stats['json_reused'] += 1
                                reason = context.verify_ids(ids)
                            else:
                                cache.stats['json_revalidated'] += 1
                                data = context.audit.read_bytes(relative)
                                reason = 'json_changed_after_plan' if hashlib.sha256(data).hexdigest() != expected else context.covered(data)
                            if reason != 'verified':
                                connection.execute("UPDATE files SET state='kept_after_change',reason=? WHERE path=?", (reason, relative))
                            else:
                                if signature(path.stat()) != before: raise ValueError('삭제 직전 과거 JSON이 변경되었습니다.')
                                path.unlink()
                                connection.execute("UPDATE files SET state='deleted' WHERE path=?", (relative,))
                        count += 1
                        if progress: progress('delete', count, relative)
                    set_meta(connection, 'last_apply_verification', dict(cache.stats))
                    save_run('running')
                    connection.commit()
                    if max_files and count >= max_files:
                        partial = True; break
            except SliceExpired:
                partial = True
                stop_reason = 'time_limit'
            except KeyboardInterrupt:
                partial = True
                stop_reason = 'KeyboardInterrupt'
            except BaseException as exc:
                # Runtime SIGINT/SIGTERM handlers raise SystemExit. Persist the
                # finished rows in the current batch, then preserve the exit code.
                partial = True
                stop_error = exc
                stop_reason = ('signal_' + str(exc.code)) if isinstance(exc, SystemExit) else type(exc).__name__
            set_meta(connection, 'last_apply_verification', dict(cache.stats))
            set_meta(connection, 'status', 'partial_apply' if partial else 'completed')
            run_state = ('interrupted' if stop_reason and (stop_reason == 'KeyboardInterrupt' or stop_reason in {'signal_130', 'signal_143'})
                         else 'limited' if stop_reason == 'time_limit' else 'failed' if stop_reason else 'limited' if partial else 'finalizing')
            set_meta(connection, 'last_apply_slice', dict(budget.snapshot(stop_reason), processed_files=count))
            save_run(run_state); connection.commit()
            if stop_error is not None:
                raise stop_error
            started = time.monotonic()
            if progress: progress('apply-summary-start', 0, str(plan))
            def summary_progress(phase, number, path):
                if phase == 'status-total': progress('apply-summary-total', number, str(plan))
                elif phase == 'status-records': progress('apply-summary-records', number, str(plan))
                elif phase == 'status-complete': progress('apply-summary-complete', number, str(plan))
            result = summary(connection, plan, summary_progress if progress else None)
            duration = time.monotonic() - started
            set_meta(connection, 'last_apply_summary_seconds', duration)
            save_run(run_state if partial else 'completed'); connection.commit()
            result['last_apply_run'] = dict(run)
            result['last_apply_summary_seconds'] = duration
            return result
    finally:
        connection.close()


def prune_status(plan, progress=None):
    connection = connect_plan(plan, readonly=True)
    try:
        connection.execute('BEGIN')  # Count and scan refer to the same read snapshot.
        return summary(connection, plan, progress)
    finally:
        connection.close()
