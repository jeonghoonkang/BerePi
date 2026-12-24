"""Post-merge review. Only a confirmed selection may enter the managed trash."""
from collections import Counter
from contextlib import closing
from itertools import chain
import json
from pathlib import Path
import sqlite3
import time

from library import EXTENSIONS, now, uid
from managed_duplicates import catalog_copies, checked_copy, inventory_groups, managed_inventory
from run_versions import fingerprint
from scan_engine import local_media_files
from similar_photos import signature


class ReviewStopped(Exception):
    pass


def catalog(library, items, root, tick):
    copies = catalog_copies(library, items, root, tick=tick, media_types=('image', 'video'))
    for source in library.config()['sources']:
        if source.get('protocol', 'file') == 'file':
            folder = library.local(source['root'])
            if folder.is_relative_to(root):
                copies = {path: info for path, info in copies.items() if not Path(path).is_relative_to(folder)}
    return copies


def save(db, state, stage):
    state.update(stage=stage, updated_at=now())
    db.execute('INSERT OR REPLACE INTO review VALUES (1,?)', (json.dumps(state, ensure_ascii=False),))
    db.commit()


def current(db):
    row = db.execute('SELECT data FROM review WHERE id=1').fetchone()
    return json.loads(row[0]) if row else {}


def inspect(path, control):
    stamp, size = signature(path)
    after, sha, _ = checked_copy(str(path), size, control=control)
    if stamp != after or not sha:
        raise OSError('검사 중 파일이 변경되었거나 읽을 수 없습니다.')
    return (size, sha), stamp


def preserved_path(copies, expected):
    # Recheck identity after the (potentially long) source read.
    if not copies:
        return None
    preferred = expected if expected in copies else next(iter(copies))
    for value in chain((preferred,), (v for v in copies if v != preferred)):
        path = Path(value)
        if path.resolve() == path and signature(path)[0] == copies[value]:
            return value
    raise OSError('대조 중 관리 사본이 변경되었습니다.')


class MergeReview:
    """Keep the latest review on disk; never hold a writer lock waiting for the user."""
    def __init__(self, library):
        self.library = library
        self.path = library.db / 'merge-review.sqlite'

    def connect(self, write=False):
        if self.path.resolve() != self.path or self.path.is_symlink():
            raise ValueError('검사 기록 경로에 링크를 사용할 수 없습니다.')
        mode = 'rwc' if write else 'ro'
        return sqlite3.connect(self.path.as_uri() + '?mode=' + mode, uri=True, timeout=5)

    def page(self, view, offset):
        if view not in ('groups', 'verified', 'alternate', 'error', 'missing', 'excluded', 'unscanned', 'ignored') or offset < 0:
            raise ValueError('검사 결과 조회 범위를 확인하세요.')
        if not self.path.exists():
            return {}
        with closing(self.connect()) as db:
            db.execute('BEGIN')
            state = current(db)
            if view == 'groups':
                sql, args = 'FROM groups_log', ()
            elif view in ('excluded', 'unscanned'):
                sql, args = 'FROM results WHERE ' + view + '=1', ()
            else:
                sql, args = 'FROM results WHERE status=?', (view,)
            total = db.execute('SELECT COUNT(*) ' + sql, args).fetchone()[0]
            rows = db.execute('SELECT data ' + sql + ' ORDER BY rowid LIMIT 25 OFFSET ?', (*args, offset))
            records = [json.loads(r[0]) for r in rows]
            if view == 'groups' and state.get('moved'):
                for group in records:
                    for copy in group['copies']:
                        copy['removed'] = bool(db.execute('SELECT 1 FROM moved WHERE path=?', (copy['path'],)).fetchone())
            return dict(review=state, rows=records, view=view, offset=offset, total=total)

    def after_merge(self, result, progress, stopped, *, folders=False):
        if result.get('status') != 'completed' or result.get('preview'):
            return result
        if folders:
            ids = [item['source_id'] for item in result['items'] if item.get('merge', {}).get('status') == 'completed']
            if not ids:
                return result
        else:
            sid = result.get('scope_source_id')
            ids = [sid] if sid else [s['source_id'] for s in result['settings']['sources']]
        errors = [op for op in result.get('operations', []) if op['status'] == 'error']
        try:
            result['post_merge'] = self.start(ids, result.get('merge_id'), errors, progress, stopped)
        except Exception as exc:
            # A review failure must never turn a committed copy into a failed merge.
            result['post_merge'] = dict(stage='failed', error=str(exc), ok=False)
        return result

    def start(self, ids, merge_id, errors, progress, stopped):
        with self.library.writing(), closing(self.connect(True)) as db:
            config = self.library.config()
            root = self.library.local(config['managed_root'])
            state = dict(review_id=uid(), merge_id=merge_id, sources=ids, root=str(root),
                         settings=fingerprint([config['sources']]), started_at=now(), ok=False,
                         merge_errors=len(errors), group_count=0, copy_count=0)
            db.executescript('''
                BEGIN;
                CREATE TABLE IF NOT EXISTS review(id INTEGER PRIMARY KEY, data TEXT);
                CREATE TABLE IF NOT EXISTS groups_log(data TEXT);
                CREATE TABLE IF NOT EXISTS results(status TEXT, excluded INTEGER, unscanned INTEGER, data TEXT);
                CREATE INDEX IF NOT EXISTS by_status ON results(status);
                CREATE TABLE IF NOT EXISTS moved(path TEXT PRIMARY KEY);
                DELETE FROM moved;
                DELETE FROM groups_log;
                DELETE FROM results;
            ''')
            save(db, state, 'scanning')
            for op in errors:
                loc = next(iter(op.get('source_locations', ())), {})
                self.record(db, 'error', source_id=loc.get('source_id'), path=loc.get('path') or loc.get('uri'),
                            reason='병합 오류 · ' + op.get('error', ''))
            db.commit()
            try:
                self.scan(db, state, root, progress, stopped)
                if state['group_count']:
                    save(db, state, 'awaiting_choice')
                else:
                    self.verify(db, state, progress, stopped)
            except Exception as exc:
                self.failed(db, state, exc)
            return state

    @staticmethod
    def failed(db, state, exc):
        db.rollback()
        state.update(ok=False, error='검사를 중지했습니다.' if isinstance(exc, ReviewStopped) else str(exc))
        save(db, state, 'stopped' if isinstance(exc, ReviewStopped) else 'failed')

    @staticmethod
    def record(db, status, **detail):
        # Keep the live progress endpoint readable during multi-hour verification.
        if db.total_changes % 500 == 0:
            db.commit()
        db.execute('INSERT INTO results VALUES (?,?,?,?)',
                   (status, bool(detail.get('excluded')), bool(detail.get('unscanned')),
                    json.dumps(dict(status=status, **detail), ensure_ascii=False)))

    def scan(self, db, state, root, progress, stopped):
        tick = reporter(progress, stopped)
        tick('review_inventory')
        sizes = managed_inventory(root, tick, extensions=EXTENSIONS, skip_metadata=True)
        known = catalog(self.library, self.library.iter_items(), root, tick)
        stamps = {}
        count = 0
        state.update(managed_count=len(sizes), scan_errors=0)

        def check(copy, sha, size, expected_size, unique):
            nonlocal count
            count += 1
            path = copy['path']
            tick('review_duplicates', count, len(sizes), path)
            if unique:
                return None
            try:
                stamp, checksum, _ = checked_copy(path, size, control=tick)
                if not checksum:
                    raise OSError('검사 중 파일이 변경되었거나 사라졌습니다.')
                stamps[path] = stamp
                return checksum
            except (OSError, ValueError) as exc:
                self.record(db, 'error', path=path, reason='중복 검사 · ' + str(exc))
                state['scan_errors'] += 1

        groups = inventory_groups(sizes, known, check)
        tick()
        for group in groups:
            tick()
            eligible = sum(bool(c['ids']) for c in group['copies'])
            for copy in group['copies']:
                copy.update(stamp=stamps[copy['path']], selectable=eligible >= 2 and bool(copy['ids']))
            db.execute('INSERT INTO groups_log VALUES (?)', (json.dumps(group, ensure_ascii=False),))
        state.update(group_count=len(groups), copy_count=sum(len(g['copies']) for g in groups))
        db.commit()

    def check_config(self, state):
        config = self.library.config()
        if (str(self.library.local(config['managed_root'])) != state['root']
                or fingerprint([config['sources']]) != state['settings']):
            raise ValueError('검사 후 저장소 설정이 변경되었습니다. 다시 병합하세요.')
        return config

    def decide(self, token, action, selected, progress, stopped):
        if not self.path.exists() or action not in ('exclude', 'trash') or bool(selected) != (action == 'trash'):
            raise ValueError('검사 기록과 선택 항목을 확인하세요.')
        with closing(self.connect(True)) as db:
            db.execute('BEGIN IMMEDIATE')
            state = current(db)
            if state.get('review_id') != token or state.get('stage') != 'awaiting_choice':
                raise ValueError('이미 처리했거나 이전 병합의 검사입니다. 최신 결과를 확인하세요.')
            self.check_config(state)
            paths = set(selected)
            if action == 'trash':
                entry = self.move(db, state, paths, progress, stopped)
                state.update(trash_id=entry['trash_id'], moved=len(entry['moves']))
                db.executemany('INSERT INTO moved VALUES (?)', ((move['original'],) for move in entry['moves']))
            state.update(excluded_copies=state['copy_count'] - len(paths))
            save(db, state, 'verifying')
            with self.library.writing():
                if current(db)['review_id'] != state['review_id']:
                    raise ValueError('다른 병합 검사가 시작되었습니다.')
                try:
                    self.verify(db, state, progress, stopped)
                except Exception as exc:
                    self.failed(db, state, exc)
            return dict(status=state['stage'], post_merge=state)

    def move(self, db, state, paths, progress, stopped):
        root = Path(state['root'])
        protected = {}
        tick = reporter(progress, stopped)

        def validate(items):
            self.check_config(state)
            available = catalog(self.library, items, root, tick)
            ids = set()
            for data, in db.execute('SELECT data FROM groups_log'):
                group = json.loads(data)
                tick()
                copies = group['copies']
                chosen = [c for c in copies if c['path'] in paths]
                if not chosen:
                    continue
                keep = next((c for c in copies if c['selectable'] and c['path'] not in paths), None)
                if not keep or not all(c['selectable'] for c in chosen):
                    raise ValueError('그룹마다 검증된 DB 등록 사본을 한 개 이상 남겨주세요.')
                for copy in [keep, *chosen]:
                    value = copy['path']
                    path = Path(value)
                    tick('review_recheck', len(protected), len(paths), value)
                    expected, members = available.get(value, (None, []))
                    if (not path.is_relative_to(root) or '.trash' in path.relative_to(root).parts
                            or expected != (group['sha'], group['size']) or sorted(members) != copy['ids']
                            or checked_copy(value, group['size'], control=tick)[:2] != (copy['stamp'], group['sha'])):
                        raise ValueError(f'검사 후 파일 또는 DB가 변경되었습니다. 다시 검사하세요. {value}')
                for copy in chosen:
                    ids.update(copy['ids'])
                    protected[copy['path']] = (copy, keep)
            if set(protected) != paths:
                raise ValueError('현재 중복 검사에 없는 경로입니다.')
            tick()
            return ids

        def before_move(path, target):
            # Runs under the same library write lock as validation and trash journaling.
            for copy in protected[str(path)]:
                file = Path(copy['path'])
                if file.resolve() != file or signature(file)[0] != copy['stamp']:
                    raise ValueError('휴지통 이동 직전에 사본이 바뀌었습니다.')
            if target.resolve() != target or target.exists() or target.is_symlink():
                raise ValueError('휴지통 경로가 변경되었습니다.')

        return self.library.trash([], duplicates_only=True, validated_selection=validate, before_move=before_move,
                                  progress=lambda p: progress(dict(phase='review_trash', **p)))

    def verify(self, db, state, progress, stopped):
        config = self.check_config(state)
        sources = {s['source_id']: s for s in config['sources'] if s['source_id'] in state['sources']}
        if not sources or set(sources) != set(state['sources']):
            raise ValueError('대조할 병합 소스가 없습니다.')
        save(db, state, 'verifying')
        tick = reporter(progress, stopped)
        tick('review_library')
        root = Path(state['root'])
        files = managed_inventory(root, tick, extensions=EXTENSIONS, skip_metadata=True)
        contents = {}
        unreadable_sizes = set()
        counts = Counter(error=state['merge_errors'] + state['scan_errors'])
        for i, value in enumerate(sorted(files), 1):
            tick('review_library', i, len(files), value)
            try:
                key, stamp = inspect(Path(value), tick)
                contents.setdefault(key, {})[value] = stamp
            except (OSError, ValueError) as exc:
                counts['error'] += 1
                unreadable_sizes.add(files[value])
                self.record(db, 'error', path=value, reason='관리 파일 · ' + str(exc))
        state['managed_after'] = len(files)
        del files
        known = {sid: {} for sid in sources}
        for item in self.library.iter_items():
            tick()
            for loc in item['locations']:
                if loc['role'] == 'source' and loc.get('source_id') in sources:
                    known[loc['source_id']][loc['uri']] = (item['lifecycle']['status'],
                                                           str(self.library.merge_target(root, item)))
        for sid, source in sources.items():
            def issue(path, reason):
                counts['error'] += 1
                self.record(db, 'error', path=path, source_id=sid, reason=reason)
            def ignore(path, reason):
                counts['ignored'] += 1
                self.record(db, 'ignored', path=path, source_id=sid, reason=reason)
            try:
                protocol = source.get('protocol', 'file')
                entries = (local_media_files(self.library, source, tick, on_excluded=ignore) if protocol == 'file'
                           else self.library.remote_files(source, tick))
                for uri, info in entries:
                    counts['checked'] += 1
                    path = info['path'] if protocol == 'file' else uri
                    tick('review_sources', counts['checked'], None, path)
                    previous = known[sid].pop(uri, None)
                    inactive = bool(previous and previous[0] != 'active')
                    counts['excluded'] += inactive
                    counts['unscanned'] += previous is None
                    detail = dict(source_id=sid, path=path, excluded=inactive, unscanned=previous is None)
                    if inactive:
                        detail['lifecycle'] = previous[0]
                    try:
                        with self.library.materialize(dict(uri=uri, path=path, source_id=sid, protocol=protocol),
                                                      transfer=lambda *_: tick()) as original:
                            key, _ = inspect(original if protocol == 'file' else original.resolve(), tick)
                        expected = previous[1] if previous else None
                        match = preserved_path(contents.get(key), expected)
                        if not match and key[0] in unreadable_sizes:
                            raise OSError('같은 크기의 관리 파일을 읽지 못해 보존 여부를 확인할 수 없습니다.')
                        status = 'missing' if not match else 'verified' if match == expected else 'alternate'
                        counts[status] += 1
                        self.record(db, status, **detail, destination=match, size=key[0], sha=key[1])
                    except (OSError, ValueError, RuntimeError) as exc:
                        counts['error'] += 1
                        self.record(db, 'error', **detail, reason=str(exc))
            except (OSError, ValueError, RuntimeError) as exc:
                issue(source['root'], '소스 목록 조회 · ' + str(exc))
                continue
            for uri, previous in known[sid].items():
                if previous[0] == 'active':
                    issue(uri, '스캔된 원본이 현재 소스에 없습니다.')
        tick()
        state.update(counts={k: counts[k] for k in ('checked', 'verified', 'alternate', 'excluded', 'unscanned', 'ignored', 'missing', 'error')},
                     ok=not counts['missing'] and not counts['error'])
        save(db, state, 'completed')


def reporter(progress, stopped):
    last = 0
    previous = None

    def tick(phase=None, processed=0, total=None, path=None):
        nonlocal last, previous
        if stopped():
            raise ReviewStopped()
        if phase and (phase != previous or time.monotonic() - last > .3 or processed == total):
            progress(dict(phase=phase, processed=processed, total=total, current_file=path,
                          current_file_role='source' if phase == 'review_sources' else 'managed_directory',
                          percent=round(processed * 100 / total, 1) if total else None))
            last, previous = time.monotonic(), phase
    return tick
