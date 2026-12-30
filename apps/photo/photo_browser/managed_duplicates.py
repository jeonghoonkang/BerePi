"""Check exact duplicates across sources or directly in the managed photo tree."""
from collections import Counter, defaultdict
from contextlib import closing
import hashlib
from itertools import combinations
import json
import os
from pathlib import Path
import sqlite3
import stat
import time
import zlib

from flask import abort, jsonify, request, send_file
from db_locks import LockBusyError, exclusive_file_lock
from library import IMAGE_EXTENSIONS, digest, now, uid
from managed_scan_archive import archive_path, archive_scan, list_archives, previous_scan
from similar_photos import SimilarPhotos, SOURCE_SCOPE, Stopped, signature


FILES_PER_PAGE = 100


def exact_rows(library, *, include_sources=False):
    db = SimilarPhotos(library).db
    if db.resolve() != db:
        raise ValueError('유사 사진 DB 경로에 링크가 있습니다.')
    if not db.is_file():
        return []
    try:
        with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as connection:
            eligible = """WITH candidates AS (
                SELECT m.scope, m.group_id, p.sha, p.size, m.source, p.path, p.id
                FROM members m JOIN photos p USING(id)
                WHERE m.scope GLOB ? AND p.deleted IS NULL AND p.error IS NULL
                  AND p.sha IS NOT NULL AND m.source <> '@managed'
            ), exact AS (
                SELECT scope, group_id, sha, size FROM candidates
                GROUP BY scope, group_id, sha, size HAVING count(DISTINCT source) > 1
            ) """
            if include_sources:
                query = """SELECT DISTINCT sha, size, source, path, id FROM exact
                           JOIN candidates USING(scope, group_id, sha, size)
                           ORDER BY sha, size, source, path"""
            else:
                query = 'SELECT DISTINCT sha, size FROM exact'
            return connection.execute(eligible + query, (SOURCE_SCOPE + '*',)).fetchall()
    except sqlite3.Error as exc:
        raise ValueError('유사 사진 검색 DB를 읽을 수 없습니다.') from exc


def scan_scope(data):
    scope = data.get('scope', 'sources')
    if scope not in ('sources', 'managed'):
        raise ValueError('관리 사본 검사 범위를 확인하세요.')
    return scope


def catalog_copies(library, items, root, keys=None, only_sha=None, tick=None, *, media_types=('image',)):
    """Only paths safe for the existing whole-record trash transaction."""
    copies = {}
    blocked = set()
    for item in items:
        if tick:
            tick()
        key = item.get('sha256'), item.get('size_bytes')
        locations = item['locations']
        paths = {loc['path'] for loc in locations if loc['role'] == 'managed'}
        for loc in locations:
            if loc['role'] == 'source' and loc.get('protocol') == 'file' and loc.get('path'):
                blocked.add(loc['path'])
        if not paths:
            continue
        # The trash transaction acts on whole records. Only offer a path if
        # every reference can be moved together without affecting other copies.
        if (len(paths) != 1 or (keys is not None and key not in keys)
                or (only_sha is not None and key[0] != only_sha) or item['media_type'] not in media_types
                or not key[0] or key[1] is None
                or item['lifecycle']['status'] != 'active'):
            blocked.update(paths)
            continue
        loc = library.managed_location(item, root)
        if loc is None:
            blocked.update(paths)
            continue
        path = loc['path']
        existing, ids = copies.setdefault(path, (key, []))
        if existing != key:
            blocked.add(path)
        ids.append(item['media_id'])
    for value in blocked:
        copies.pop(value, None)
    return copies


def candidates(library, items, root, only_sha=None, scope='sources'):
    keys = None
    if scope == 'sources':
        keys = set(exact_rows(library))
        if not keys:
            return []
    copies = defaultdict(list)
    for value, (key, ids) in catalog_copies(library, items, root, keys, only_sha).items():
        if scope == 'managed' and not photo_path(root, Path(value)):
            continue
        copies[key].append(dict(path=value, ids=sorted(ids)))
    return [dict(sha=sha, size=size, copies=sorted(paths, key=lambda copy: copy['path']))
            for (sha, size), paths in sorted(copies.items()) if len(paths) > 1]


def photo_path(root, path):
    return (path.is_relative_to(root) and '.trash' not in path.relative_to(root).parts
            and path.suffix.lower() in IMAGE_EXTENSIONS)


def managed_inventory(root, tick, *, extensions=IMAGE_EXTENSIONS, skip_metadata=False):
    """Walk the actual directory, including media absent from the catalog."""
    sizes = {}
    pending = [root]
    while pending:
        directory = pending.pop()
        if directory.resolve() != directory:
            raise ValueError(f'검사 중 관리 폴더 경로가 변경되었습니다. {directory}')
        with os.scandir(directory) as entries:
            for entry in entries:
                tick()
                if entry.is_dir(follow_symlinks=False):
                    if entry.name != '.trash':
                        pending.append(Path(entry.path))
                elif (entry.is_file(follow_symlinks=False) and Path(entry.name).suffix.lower() in extensions
                      and (not skip_metadata or not entry.name.startswith('._'))):
                    sizes[entry.path] = entry.stat(follow_symlinks=False).st_size
    return sizes


def inventory_groups(sizes, catalog, verify):
    """Group actual bytes, attaching trash IDs only after verifying the catalog."""
    counts = Counter(sizes.values())
    by_content = defaultdict(list)
    for value in sorted(sizes):
        size = sizes[value]
        (sha, expected_size), ids = catalog.get(value, ((None, None), []))
        copy = dict(path=value, ids=sorted(ids))
        checksum = verify(copy, sha, size, expected_size, unique=counts[size] == 1)
        if checksum and counts[size] > 1:
            if (checksum, size) != (sha, expected_size):
                copy = dict(path=value, ids=[])
            by_content[checksum, size].append(copy)
    return [dict(sha=sha, size=size, copies=copies)
            for (sha, size), copies in by_content.items() if len(copies) > 1]


def checked_copy(value, size, cached=None, control=None):
    path = Path(value)
    try:
        if path.resolve() != path:
            return None, None, False
        try:
            stamp, actual_size = signature(path)
        except ValueError:  # A directory or link is not an eligible copy.
            return None, None, False
        if actual_size != size:
            return stamp, None, False
        reused = cached is not None and cached[0] == stamp and stamp.split(':', 2)[1] != '0'
        checksum = cached[1] if reused else digest(path, control=control)
        if signature(path)[0] != stamp or path.resolve() != path:
            raise OSError(f'검사 중 관리 사본이 변경되었습니다: {path}')
        return stamp, checksum, reused
    except FileNotFoundError:
        return None, None, False


def confirmed_groups(groups, verify):
    result = []
    for group in groups:
        matches = [copy for copy in group['copies'] if verify(copy, group['sha'], group['size'])]
        if len(matches) > 1:
            result.append(dict(group, copies=matches))
    return result


def groups(library, items, only_sha=None, scope='sources'):
    root = library.local(library.config()['managed_root'])
    return confirmed_groups(candidates(library, items, root, only_sha, scope),
                            lambda copy, sha, size: checked_copy(copy['path'], size)[1] == sha)


def folder_matches(root, duplicate_groups):
    """Group identical copies by the different prefixes of otherwise similar paths."""
    matches = defaultdict(dict)
    for group in duplicate_groups:
        eligible = (copy for copy in group['copies'] if copy['ids'])
        for left, right in combinations(eligible, 2):
            a, b = (Path(copy['path']).relative_to(root) for copy in (left, right))
            if a.parent == b.parent:
                continue
            a_parts, b_parts = a.parts[:-1], b.parts[:-1]
            while a_parts and b_parts and a_parts[-1] == b_parts[-1]:
                a_parts, b_parts = a_parts[:-1], b_parts[:-1]
            if not a_parts or not b_parts:
                continue
            if a_parts == a.parts[:-1] and a.name != b.name:
                continue  # Neither the directory suffix nor the filename matches.
            left_root, right_root = root.joinpath(*a_parts), root.joinpath(*b_parts)
            if left_root.is_relative_to(right_root) or right_root.is_relative_to(left_root):
                continue
            for remove_root, keep_root, remove, keep in ((left_root, right_root, left, right),
                                                         (right_root, left_root, right, left)):
                matches[str(remove_root), str(keep_root)].setdefault(
                    remove['path'], dict(remove=remove, keep=keep, sha=group['sha'], size=group['size']))
    return matches


def folder_summary(pair, matches):
    return dict(remove_folder=pair[0], keep_folder=pair[1], files=len(matches),
                groups=len({row['sha'] for row in matches.values()}),
                bytes=sum(row['size'] for row in matches.values()),
                db_items=sum(len(row['remove']['ids']) for row in matches.values()))


def search_result(root, duplicate_groups):
    pairs = folder_matches(root, duplicate_groups)
    folders = sorted((folder_summary(pair, matches) for pair, matches in pairs.items()),
                     key=lambda item: (-item['files'], item['remove_folder'], item['keep_folder']))
    return dict(groups=duplicate_groups, folders=folders, managed_root=str(root))


def scan_path(library):
    path = library.db / 'managed-duplicate-scan.sqlite'
    if path.resolve() != path:
        raise ValueError('관리 사본 검사 기록 경로에 링크가 있습니다.')
    return path


def load_state(db, key):
    row = db.execute('SELECT value FROM scan_state WHERE key=?', (key,)).fetchone()
    return json.loads(row[0]) if row else None


def save_state(db, key, value):
    db.execute('INSERT OR REPLACE INTO scan_state VALUES (?,?)', (key, json.dumps(value, ensure_ascii=False)))


def scan_status(library, result_id=None, *, include_runs=False):
    path = scan_path(library)
    empty = dict(latest=None, last_complete=None)
    if include_runs:
        empty['runs'] = []
    if not path.is_file():
        return empty
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        def snapshot(active):
            db.execute('BEGIN')
            try:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if 'scan_state' not in tables:
                    return empty
                complete = load_state(db, 'complete')
                latest = load_state(db, 'latest')
                if latest and latest['status'] == 'running' and not active:
                    latest['status'] = 'interrupted'
                response = dict(latest=latest, last_complete=complete)
                if include_runs:
                    runs = response['runs'] = []
                    if 'scan_runs' in tables:
                        column = 'scope' if has_scope(db) else "'sources'"
                        for job_id, started_at, status, count, scope in db.execute(
                                f'SELECT job_id,started_at,status,count,{column} FROM scan_runs ORDER BY rowid DESC'):
                            if status == 'running':
                                status = latest['status'] if latest and latest['job_id'] == job_id else 'interrupted'
                            runs.append(dict(job_id=job_id, started_at=started_at, status=status, count=count, scope=scope))
                if result_id is not None:
                    if not complete or complete['job_id'] != result_id:
                        raise ValueError('완료된 검사 결과가 바뀌었습니다. 최신 상태를 확인하세요.')
                    response['result'] = load_state(db, 'result')
                return response
            finally:
                db.rollback()

        try:
            with exclusive_file_lock(path.with_suffix('.lock')):
                return snapshot(False)
        except LockBusyError:
            return snapshot(True)


def scan_files(library, job_id, page):
    path = scan_path(library)
    if page is None or not 1 <= page <= 2**31:
        raise ValueError('파일 목록 페이지를 확인하세요.')
    if path.is_file():
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='scan_files'").fetchone():
                row = db.execute('''SELECT r.count, f.data FROM scan_runs r LEFT JOIN scan_files f
                                    ON f.job_id=r.job_id AND f.page=? WHERE r.job_id=?''', (page, job_id)).fetchone()
                if row and (row[1] is not None or (page == 1 and row[0] == 0)):
                    files = json.loads(zlib.decompress(row[1])) if row[1] is not None else []
                    return dict(job_id=job_id, count=row[0], page=page, page_size=FILES_PER_PAGE, files=files)
    raise ValueError('해당 검사의 처리 파일 목록을 찾을 수 없습니다.')


def save_file_list(library, run, *, manual=False):
    def rows(db):
        # Finished pages are immutable. Release each read before formatting it
        # so exporting an older run never holds a lock for the whole report.
        for offset in range(0, run['count'], FILES_PER_PAGE):
            page = offset // FILES_PER_PAGE + 1
            entry = db.execute('SELECT data FROM scan_files WHERE job_id=? AND page=?',
                               (run['job_id'], page)).fetchone()
            if not entry:
                raise ValueError('검사 목록에 누락된 페이지가 있습니다.')
            yield from json.loads(zlib.decompress(entry[0]))

    try:
        with closing(sqlite3.connect(scan_path(library).as_uri() + '?mode=ro', uri=True)) as db:
            return archive_scan(library, run, rows(db), manual=manual)
    except (sqlite3.Error, zlib.error, KeyError, OverflowError) as exc:
        raise ValueError('저장된 검사 목록을 읽을 수 없습니다.') from exc


def has_scope(db):
    return any(row[1] == 'scope' for row in db.execute('PRAGMA table_info(scan_runs)'))


def scan_managed(library, job_id, force, progress, stopped, scope='sources'):
    path = scan_path(library)
    with exclusive_file_lock(path.with_suffix('.lock')), closing(sqlite3.connect(path)) as db:
        db.executescript('CREATE TABLE IF NOT EXISTS scan_state(key TEXT PRIMARY KEY,value TEXT NOT NULL);'
                         'CREATE TABLE IF NOT EXISTS checks(path TEXT PRIMARY KEY, signature TEXT NOT NULL,'
                         ' sha TEXT NOT NULL, job_id TEXT NOT NULL);'
                         'CREATE TABLE IF NOT EXISTS scan_runs(job_id TEXT PRIMARY KEY, started_at TEXT NOT NULL,'
                         ' status TEXT NOT NULL, count INTEGER NOT NULL);'
                         'CREATE TABLE IF NOT EXISTS scan_files(job_id TEXT NOT NULL, page INTEGER NOT NULL,'
                         ' data BLOB NOT NULL, PRIMARY KEY(job_id,page)) WITHOUT ROWID;')
        if not has_scope(db):
            db.execute("ALTER TABLE scan_runs ADD COLUMN scope TEXT NOT NULL DEFAULT 'sources'")
        start = time.monotonic()
        last_save = start
        inspected = 0
        file_page = []
        state = dict(job_id=job_id, scope=scope, status='running', started_at=now(), total=None,
                     processed=0, hashed=0, reused=0, excluded=0, failed=0, change=None)

        db.execute('INSERT INTO scan_runs(job_id,started_at,status,count,scope) VALUES (?,?,?,0,?)',
                   (job_id, state['started_at'], state['status'], scope))

        def check_stop():
            if stopped():
                raise Stopped

        def checkpoint():
            nonlocal last_save
            last_save = time.monotonic()
            state['elapsed_ms'] = round((last_save - start) * 1000)
            state['updated_at'] = now()
            # Commit the list and its counters together. Only the last page can change.
            if file_page:
                page = (inspected - 1) // FILES_PER_PAGE + 1
                data = zlib.compress(json.dumps(file_page, ensure_ascii=False).encode(), level=1)
                db.execute('INSERT OR REPLACE INTO scan_files VALUES (?,?,?)', (job_id, page, data))
            db.execute('UPDATE scan_runs SET status=?,count=? WHERE job_id=?', (state['status'], inspected, job_id))
            save_state(db, 'latest', state)
            if state['status'] == 'completed':
                save_state(db, 'complete', state)
                save_state(db, 'complete_' + scope, state)
            db.commit()
            if len(file_page) == FILES_PER_PAGE:
                file_page.clear()
            progress(dict(state))

        checkpoint()
        try:
            baseline = None
            try:
                baseline = previous_scan(library, db, scope, check_stop)
                if baseline:
                    state['previous_archive'] = baseline['name']
                    state['archive_upgraded'] = bool(baseline.get('converted_from'))
            except (OSError, ValueError, KeyError, TypeError, OverflowError, sqlite3.Error) as exc:
                state['archive_warning'] = f'기존 TXT 변환 보류 · {exc}'
            previous = load_state(db, 'complete')
            if previous and previous.get('scope', 'sources') != scope:
                previous = load_state(db, 'complete_' + scope)

            def tick():
                check_stop()
                if time.monotonic() - last_save >= 1:
                    checkpoint()

            with library.writing():
                check_stop()
                root = library.local(library.config()['managed_root'])
                if scope == 'managed':
                    sizes = managed_inventory(root, tick)
                    catalog = catalog_copies(library, library.iter_items(), root, tick=tick)
                    state.update(total=len(sizes), unique_size=0)
                else:
                    pending = candidates(library, library.iter_items(), root)
                    state['total'] = sum(len(group['copies']) for group in pending)
                checkpoint()
                fingerprint = hashlib.sha256(json.dumps(str(root)).encode())

                def verify(copy, sha, size, expected_size=None, unique=False):
                    nonlocal inspected
                    check_stop()
                    value = copy['path']
                    record = dict(path=value, ids=copy['ids'], expected_sha=sha,
                                  expected_size=size if scope == 'sources' else expected_size,
                                  sha=None, method=None)
                    if scope == 'managed':
                        record['size'] = size
                    checksum = None
                    try:
                        if unique and not force:
                            stamp, actual_size = signature(Path(value))
                            if actual_size != size:
                                raise OSError(f'검사 중 파일 크기가 변경되었습니다. {value}')
                        else:
                            cached = None if force else db.execute(
                                'SELECT signature,sha FROM checks WHERE path=?', (value,)).fetchone()
                            stamp, checksum, reused = checked_copy(value, size, cached, check_stop)
                    except (OSError, ValueError) as exc:
                        record.update(outcome='failed', error=str(exc))
                        state['failed'] += 1
                        state.setdefault('error', str(exc))
                    else:
                        state['processed'] += 1
                        if unique and not force:
                            record['outcome'] = 'unique_size'
                            state['unique_size'] += 1
                        elif checksum is not None:
                            method = 'reused' if reused else 'hashed'
                            outcome = 'matched' if checksum == sha else 'hash_mismatch'
                            if scope == 'managed':
                                if not sha:
                                    outcome = 'unverified'
                                elif size != expected_size:
                                    outcome = 'size_mismatch'
                            elif checksum != sha:
                                state['excluded'] += 1
                            record.update(outcome=outcome, sha=checksum, method=method)
                            state[method] += 1
                            db.execute('INSERT OR REPLACE INTO checks VALUES (?,?,?,?)', (value, stamp, checksum, job_id))
                        else:
                            state['excluded'] += 1
                            record['outcome'] = 'size_mismatch' if stamp else 'unavailable'
                        # For a unique size, forcing a hash does not change the duplicate set.
                        identity = [value, copy['ids'], sha, size, stamp, None if unique else checksum]
                        fingerprint.update(json.dumps(identity).encode())
                    file_page.append(dict(record, checked_at=now()))
                    inspected += 1
                    if len(file_page) == FILES_PER_PAGE or time.monotonic() - last_save >= 1:
                        checkpoint()
                    return checksum

                if scope == 'managed':
                    verified = inventory_groups(sizes, catalog, verify)
                else:
                    verified = confirmed_groups(pending, lambda copy, sha, size: verify(copy, sha, size) == sha)
                check_stop()
                if state['failed']:
                    state['status'] = 'failed'
                else:
                    state['status'] = 'completed'
                    state['fingerprint'] = fingerprint.hexdigest()
                    state['change'] = ('first' if previous is None else
                                       'unchanged' if previous['fingerprint'] == state['fingerprint'] else 'changed')
                    state['groups'] = len(verified)
                    save_state(db, 'result', dict(search_result(root, verified), scope=scope))
                    if scope == 'managed' or not load_state(db, 'complete_managed'):
                        db.execute('DELETE FROM checks WHERE job_id<>?', (job_id,))
        except Stopped:
            state['status'] = 'stopped'
        except Exception as exc:
            db.rollback()
            state.update(status='failed', error=str(exc))
        state['finished_at'] = now()
        checkpoint()
        # Publish the TXT only after every page is committed. Export errors must
        # leave the scan and its SQLite history available for a later retry.
        try:
            report = dict(state, count=inspected)
            state['archive_name'] = save_file_list(library, report)
            if (state['status'] == 'completed' and baseline and baseline['status'] == 'completed'
                    and baseline.get('list_digest') and report.get('list_digest')):
                # TXT has no reliable file signatures. Compare its recorded contents
                # separately, never use it for hash reuse or trash authorization.
                state['archive_change'] = ('unchanged' if baseline['list_digest'] == report['list_digest'] else 'changed')
                if previous is None:
                    state['change'] = state['archive_change']
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
            state['archive_error'] = str(exc)
        save_state(db, 'latest', state)
        if state['status'] == 'completed':
            save_state(db, 'complete', state)
            save_state(db, 'complete_' + scope, state)
        db.commit()
        return state


def folder_plan(library, items, pair, scope='sources'):
    root = library.local(library.config()['managed_root'])
    matches = folder_matches(root, groups(library, items, scope=scope)).get(pair)
    if not matches:
        raise ValueError('이 경로 조합에서 확인된 중복 사본이 없습니다. 다시 검색하세요.')
    rows = [matches[path] for path in sorted(matches)]
    data = dict(folder_summary(pair, matches), matches=rows, scope=scope)
    token = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return dict(data, plan_id=token)


def missing_groups(library):
    sources = defaultdict(list)
    for sha, size, source, path, photo_id in exact_rows(library, include_sources=True):
        sources[sha, size].append(dict(source=source, path=path, id=photo_id))
    paths = defaultdict(set)
    if sources:
        root = library.local(library.config()['managed_root'])
        for item in library.items():
            key = item.get('sha256'), item.get('size_bytes')
            if key not in sources or item['lifecycle']['status'] != 'active' or item['media_type'] != 'image':
                continue
            for loc in item['locations']:
                if (loc['role'] == 'managed' and loc.get('protocol') == 'file'
                        and loc.get('status') == 'available' and loc.get('path')):
                    path = Path(loc['path'])
                    if path.is_relative_to(root) and not path.is_relative_to(root / '.trash'):
                        paths[key].add(path)
    missing = []
    for (sha, size), originals in sources.items():
        candidates = paths[sha, size]
        reason = '사본 파일 없음' if candidates else '활성 관리 경로 미등록'
        errors = []
        for path in sorted(candidates):
            try:
                if path.resolve() != path:
                    errors.append(str(path))
                    continue
                info = path.stat()
                if stat.S_ISREG(info.st_mode) and info.st_size == size and digest(path) == sha:
                    break
                reason = '등록된 사본의 내용이 다름'
            except (FileNotFoundError, NotADirectoryError):
                continue
            except (OSError, RuntimeError):
                errors.append(str(path))
        else:
            missing.append(dict(sha=sha, size=size, sources=originals,
                                reason='관리 경로 확인 불가' if errors else reason,
                                unchecked=errors))
    return dict(compared=len(sources), groups=missing)


def register_managed_duplicates(app, library, body, launch):
    @app.get('/api/managed-duplicates')
    def managed_duplicate_list():
        root = library.local(library.config()['managed_root'])
        return jsonify(search_result(root, groups(library, library.items())))

    @app.get('/api/managed-duplicates/scan-status')
    def managed_scan_status():
        return jsonify(scan_status(library, request.args.get('result')))

    @app.get('/api/managed-duplicates/scan-files')
    def managed_scan_files():
        if 'job_id' not in request.args:
            return jsonify(runs=scan_status(library, include_runs=True)['runs'])
        page = request.args.get('page', type=int) if 'page' in request.args else 1
        return jsonify(scan_files(library, request.args['job_id'], page))

    @app.get('/api/managed-duplicates/scan-archives')
    def managed_archives():
        return jsonify(list_archives(library))

    @app.post('/api/managed-duplicates/scan-archives')
    def managed_archive_save():
        job_id = body().get('job_id')
        history = scan_status(library, include_runs=True)
        run = next((item for item in history['runs'] if item['job_id'] == job_id), None)
        if not run:
            raise ValueError('저장할 검사 기록을 찾을 수 없습니다.')
        for state in (history['latest'], history['last_complete']):
            if state and state['job_id'] == job_id:
                run.update(state)
                break
        return jsonify(name=save_file_list(library, run, manual=True))

    @app.get('/api/managed-duplicates/scan-archives/<name>')
    def managed_archive_read(name):
        path = archive_path(library, name)
        if not path.is_file():
            abort(404, description='저장한 검사 기록을 찾을 수 없습니다.')
        response = send_file(path, mimetype='text/plain', as_attachment=request.args.get('download') == '1')
        response.cache_control.no_store = True
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    @app.post('/api/managed-duplicates/scan')
    def managed_scan_start():
        job_id = uid()
        data = body()
        scope = scan_scope(data)
        force = data.get('force', False)
        if type(force) is not bool:
            raise ValueError('전체 재검사 설정을 확인하세요.')
        return launch(lambda progress, stopped: scan_managed(library, job_id, force, progress, stopped, scope),
                      'managed_duplicate_scan', job_id=job_id, archive_scope=scope)

    def requested_pair(data):
        pair = data.get('remove_folder'), data.get('keep_folder')
        if any(not isinstance(value, str) or not value for value in pair):
            raise ValueError('휴지통으로 보낼 경로와 보관할 경로를 선택하세요.')
        return pair

    @app.post('/api/managed-duplicates/folder-preview')
    def managed_folder_preview():
        data = body()
        return jsonify(folder_plan(library, library.iter_items(), requested_pair(data), scan_scope(data)))

    @app.post('/api/managed-duplicates/folder-trash')
    def managed_folder_trash():
        data = body()
        scope = scan_scope(data)
        pair, token = requested_pair(data), data.get('plan_id')
        if not isinstance(token, str) or len(token) != 64:
            raise ValueError('경로별 중복 삭제 미리보기를 먼저 확인하세요.')

        def checked_ids(items):
            plan = folder_plan(library, items, pair, scope)
            if plan['plan_id'] != token:
                raise ValueError('미리보기 이후 파일 또는 DB 항목이 변경되었습니다. 다시 확인하세요.')
            return {mid for row in plan['matches'] for mid in row['remove']['ids']}

        def move(progress, stopped):
            entry = library.trash([], duplicates_only=True, progress=progress, validated_selection=checked_ids)
            return dict(trash_id=entry['trash_id'], moved=len(entry['moves']))

        return launch(move, 'duplicate_trash')

    @app.get('/api/managed-duplicates/missing')
    def missing_managed_list():
        return jsonify(missing_groups(library))

    @app.post('/api/managed-duplicates/trash')
    def managed_duplicate_trash():
        data = body()
        scope = scan_scope(data)
        selected = data.get('copies')
        sha = data.get('sha')
        if (not isinstance(sha, str) or len(sha) != 64 or not isinstance(selected, list)
                or not selected or any(not isinstance(copy, dict) for copy in selected)):
            raise ValueError('삭제할 managed 사본을 선택하세요.')

        def checked_ids(items):
            current = groups(library, items, only_sha=sha, scope=scope)
            if len(current) != 1 or any(copy not in current[0]['copies'] for copy in selected):
                raise ValueError('파일 또는 검색 결과가 변경되었습니다. 다시 검색하세요.')
            if all(copy in selected for copy in current[0]['copies']):
                raise ValueError('같은 내용의 managed 사본을 한 장 이상 남겨주세요.')
            return {mid for copy in selected for mid in copy['ids']}

        entry = library.trash([], duplicates_only=True, validated_selection=checked_ids)
        return jsonify(trash_id=entry['trash_id'], moved=len(entry['moves']))
