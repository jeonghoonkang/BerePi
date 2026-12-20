"""Incremental, size-first visual comparisons, independent of the media JSON."""
import hashlib
import io
import json
import os
import shutil
import sqlite3
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

from flask import abort, jsonify, request, send_file
from PIL import Image, ImageChops, ImageOps, ImageStat

from library import IMAGE_EXTENSIONS, digest, now
from scan_engine import local_media_files


# Keep legacy deletion records and photo features, but never resume a managed comparison.
SOURCE_SCOPE = 'sources-v1:'

SCHEMA = """
CREATE TABLE IF NOT EXISTS photos(
    id TEXT PRIMARY KEY, path TEXT NOT NULL, signature TEXT NOT NULL, size INTEGER NOT NULL,
    sha TEXT, aspect REAL, pixels BLOB, error TEXT, copied INTEGER DEFAULT 0, deleted TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS current_path ON photos(path) WHERE deleted IS NULL;
CREATE TABLE IF NOT EXISTS members(
    scope TEXT, id TEXT REFERENCES photos(id) ON DELETE CASCADE,
    source TEXT, size INTEGER, group_id TEXT, PRIMARY KEY(scope,id)
);
CREATE INDEX IF NOT EXISTS candidates ON members(scope,size,group_id);
CREATE INDEX IF NOT EXISTS groups_by_scope ON members(scope,group_id);
CREATE INDEX IF NOT EXISTS photo_memberships ON members(id);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""


class Stopped(Exception):
    pass


def signature(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f'일반 파일이 아닙니다. {path}')
    return f'{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}', info.st_size


def describe(path):
    with Image.open(path) as image:
        animated = getattr(image, 'is_animated', False)
        width, height = image.size
        if image.getexif().get(274) in (5, 6, 7, 8):
            width, height = height, width
        aspect = width / height
        image.draft('RGB', (128, 128))
        frame = ImageOps.exif_transpose(image)
        if 'A' in frame.getbands() or 'transparency' in frame.info:
            frame = Image.alpha_composite(Image.new('RGBA', frame.size, 'white'), frame.convert('RGBA'))
        pixels = frame.convert('RGB').resize((32, 32), Image.Resampling.LANCZOS).tobytes()
    return digest(path), aspect, None if animated else pixels


def similar(left, right):
    if left['sha'] == right['sha']:
        return True
    if not left['pixels'] or not right['pixels'] or abs(left['aspect'] / right['aspect'] - 1) > .02:
        return False
    a, b = (Image.frombytes('RGB', (32, 32), item['pixels']) for item in (left, right))
    return max(ImageStat.Stat(ImageChops.difference(a, b)).rms) <= 10


class SimilarPhotos:
    def __init__(self, library):
        self.library = library
        self.root = library.db.parent / 'similar_find'
        key = hashlib.sha256(str(library.db).encode()).hexdigest()[:16]
        self.db = self.root / 'similar_db' / (key + '.sqlite')
        self.copies = self.root / 'photos'

    def sources(self):
        return {s['source_id']: s for s in self.library.config()['sources']
                if s.get('protocol', 'file') == 'file'}

    def selection(self, ids):
        sources = self.sources()
        if (not isinstance(ids, list) or not ids or
                any(not isinstance(s, str) or s not in sources for s in ids)):
            raise ValueError('등록된 로컬 소스를 선택하세요.')
        selected = [sources[s] for s in sorted(set(ids))]
        key = [self.library.config()['managed_root'], [(s['source_id'], s['root'], s.get('recursive', True)) for s in selected]]
        return selected, SOURCE_SCOPE + hashlib.sha256(json.dumps(key).encode()).hexdigest()

    @contextmanager
    def connect(self):
        managed = Path(self.library.config()['managed_root']).resolve()
        if any(self.root.is_relative_to(p) or p.is_relative_to(self.root)
               for p in (managed, self.library.db)):
            raise ValueError('similar_find와 관리 폴더·DB 경로가 겹칩니다.')
        for folder in (self.root, self.db.parent, self.copies):
            if folder.is_symlink():
                raise ValueError('similar_find에 심볼릭 링크를 사용할 수 없습니다.')
            folder.mkdir(exist_ok=True, mode=0o700)
        if self.db.is_symlink():
            raise ValueError('잘못된 유사 사진 DB 경로입니다.')
        db = sqlite3.connect(self.db)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript(SCHEMA)
            with db:
                yield db
        finally:
            db.close()

    def copy_path(self, photo):
        suffix = Path(photo['path']).suffix.lower()
        if len(photo['id']) != 32 or not photo['id'].isalnum() or suffix not in IMAGE_EXTENSIONS:
            raise ValueError('잘못된 사진 정보입니다.')
        path = self.copies / (photo['id'] + suffix)
        if path.is_symlink():
            raise ValueError('복사본 링크는 사용할 수 없습니다.')
        return path

    def archive(self, db, photo):
        target = self.copy_path(photo)
        if photo['copied'] and target.is_file():
            return
        path = Path(photo['path'])
        if path.resolve() != path or signature(path)[0] != photo['signature']:
            raise ValueError(f'검사 중 원본 변경. {path}')
        reserve = self.library.config().get('scan_min_free_mb', 512) * 1024 ** 2
        if shutil.disk_usage(self.copies).free < photo['size'] + reserve:
            raise ValueError('복사본을 저장할 공간이 부족합니다. 공간을 확보하고 이어서 검사하세요.')
        with tempfile.NamedTemporaryFile(dir=self.copies, delete=False) as temp:
            staging = Path(temp.name)
        try:
            shutil.copyfile(path, staging)
            if digest(staging) != photo['sha']:
                raise ValueError(f'복사본 검증 실패. {path}')
            os.replace(staging, target)
            db.execute('UPDATE photos SET copied=1 WHERE id=?', (photo['id'],))
        finally:
            staging.unlink(missing_ok=True)

    def feature(self, db, photo):
        if photo['sha'] or photo['error']:
            return photo
        path = Path(photo['path'])
        if path.resolve() != path or signature(path)[0] != photo['signature']:
            raise ValueError(f'검사 중 원본 변경. {path}')
        try:
            sha, aspect, pixels = describe(path)
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
            db.execute('UPDATE photos SET error=? WHERE id=?', (str(exc), photo['id']))
        else:
            if signature(path)[0] != photo['signature']:
                raise ValueError(f'검사 중 원본 변경. {path}')
            db.execute('UPDATE photos SET sha=?,aspect=?,pixels=? WHERE id=?',
                       (sha, aspect, pixels, photo['id']))
        return db.execute('SELECT * FROM photos WHERE id=?', (photo['id'],)).fetchone()

    def register(self, db, entry):
        # Only decode a singleton when a second file of the same byte size arrives.
        photo = db.execute('SELECT * FROM photos WHERE path=? AND deleted IS NULL', (entry['path'],)).fetchone()
        if not photo:
            # A retry after a crash can reuse the same destination instead of accumulating copies.
            identity = json.dumps([str(self.library.db), entry['path'], entry['signature']])
            photo_id = hashlib.sha256(identity.encode()).hexdigest()[:32]
            db.execute('INSERT INTO photos(id,path,signature,size) VALUES(?,?,?,?)',
                       (photo_id, entry['path'], entry['signature'], entry['size']))
            photo = db.execute('SELECT * FROM photos WHERE rowid=last_insert_rowid()').fetchone()
        return photo

    def compare(self, db, scope, entry, check, cross_source):
        photo = self.register(db, entry)
        candidates = db.execute("""SELECT m.group_id,p.* FROM members m JOIN photos p USING(id)
            WHERE m.scope=? AND m.size=? AND p.deleted IS NULL AND p.error IS NULL
              AND (?=0 OR m.source<>?) ORDER BY m.group_id""",
            (scope, entry['size'], cross_source, entry['source']))
        # A new B file may match several previously unpaired A files. Keep every
        # matching path in one group without comparing A files against one another.
        matches = {}
        for candidate in candidates:
            check()
            group_id = candidate['group_id']
            if group_id in matches:
                continue
            photo = self.feature(db, photo)
            if photo['error']:
                break
            other = self.feature(db, candidate)
            if other['error'] or not similar(photo, other):
                continue
            if not cross_source:
                if photo['sha'] == other['sha']:
                    matches = {group_id: other['id']}
                    break
                if matches:
                    continue
            matches[group_id] = other['id']

        group = next(iter(matches), photo['id'])
        if matches:
            self.archive(db, photo)
            for other_id in matches.values():
                check()
                other = db.execute('SELECT * FROM photos WHERE id=?', (other_id,)).fetchone()
                self.archive(db, other)
            for old_group in matches:
                if old_group != group:
                    db.execute('UPDATE members SET group_id=? WHERE scope=? AND group_id=?',
                               (group, scope, old_group))
        db.execute('INSERT INTO members VALUES(?,?,?,?,?)',
                   (scope, photo['id'], entry['source'], entry['size'], group))
        return bool(matches)

    def reconcile(self, db, scope):
        db.execute("""DELETE FROM photos WHERE deleted IS NULL AND path IN
            (SELECT i.path FROM inventory i JOIN photos p ON p.path=i.path
             WHERE p.deleted IS NULL AND p.signature<>i.signature)""")
        db.execute("""DELETE FROM members WHERE scope=? AND id IN
            (SELECT m.id FROM members m JOIN photos p USING(id) LEFT JOIN inventory i ON i.path=p.path
             WHERE m.scope=? AND p.deleted IS NULL AND i.path IS NULL)""", (scope, scope))

    def scan(self, ids, limit, progress, stopped, auto_continue=False):
        state = dict(phase='inventory', source_ids=ids, found=0, processed=0, matched=0)
        def check():
            if stopped():
                raise Stopped

        with self.library.writing(), self.connect() as db:
            selected, scope = self.selection(ids)
            state['scope'] = scope
            db.execute("INSERT OR REPLACE INTO settings VALUES('selection',?)", (json.dumps(ids),))
            db.commit()
            db.execute('CREATE TEMP TABLE inventory(path TEXT PRIMARY KEY,source TEXT,signature TEXT,size INTEGER)')
            progress(dict(state))
            try:
                for source in selected:
                    for _, item in local_media_files(self.library, source, check):
                        path = Path(item['path'])
                        if path.suffix.lower() not in IMAGE_EXTENSIONS:
                            continue
                        sig, size = signature(path)
                        db.execute('INSERT OR IGNORE INTO inventory VALUES(?,?,?,?)',
                                   (str(path), source['source_id'], sig, size))
                        state['found'] += 1
                        if state['found'] % 250 == 0:
                            progress(dict(state, current=str(path)))
                check()
                # Reconcile only after a complete traversal. Never discard other selections.
                self.reconcile(db, scope)
                db.execute("""CREATE TEMP TABLE pending AS SELECT i.* FROM inventory i
                    LEFT JOIN photos p ON p.path=i.path AND p.deleted IS NULL
                    LEFT JOIN members m ON m.id=p.id AND m.scope=? WHERE m.id IS NULL""", (scope,))
                count = db.execute('SELECT count(*) FROM pending').fetchone()[0]
                total = db.execute('SELECT count(*) FROM inventory').fetchone()[0]
                state.update(phase='compare', found=total, unchanged=total-count,
                             total=count if auto_continue else min(count, limit), remaining=count,
                             batch_limit=limit, auto_continue=auto_continue)
                # Keep the checkpoint in the same transaction as the compared photos.
                def checkpoint():
                    db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',
                               ('remaining:' + scope, str(state['remaining'])))
                    db.commit()

                checkpoint()
                progress(dict(state))
                # Automatic batches share one inventory, even when the browser closes.
                for entry in db.execute('SELECT * FROM pending ORDER BY rowid LIMIT ?', (state['total'],)):
                    check()
                    state['current'] = entry['path']
                    progress(dict(state))
                    state['matched'] += self.compare(db, scope, entry, check, len(selected) > 1)
                    state.pop('current')
                    state['processed'] += 1
                    state['remaining'] -= 1
                    if state['processed'] % 100 == 0 or state['processed'] % limit == 0:
                        checkpoint()
                    progress(dict(state))
            except Stopped:
                state['status'] = 'stopped'
            if state['phase'] == 'compare':
                checkpoint()
            if not state.get('status'):
                from run_versions import fingerprint
                rows = db.execute('''SELECT m.id, m.group_id FROM members m JOIN photos p USING(id)
                                     WHERE m.scope=? AND p.deleted IS NULL ORDER BY m.id''', (scope,))
                state.update(history_scope=scope, content_version=fingerprint(tuple(row) for row in rows))
            state['invalid'] = db.execute("""SELECT count(*) FROM members JOIN photos USING(id)
                WHERE scope=? AND error IS NOT NULL""", (scope,)).fetchone()[0]
            progress(dict(state))
            return state

    def page(self, ids, offset, history):
        sources = self.sources()
        result = dict(sources=[dict(source_id=key, root=s['root']) for key, s in sources.items()],
                      managed_root=self.library.config()['managed_root'], root=str(self.root),
                      copies=str(self.copies), database=str(self.db), groups=[], total=0, offset=offset, limit=10)
        with self.connect() as db:
            if not ids:
                last = db.execute("SELECT value FROM settings WHERE key='selection'").fetchone()
                ids = [key for key in json.loads(last[0]) if key in sources] if last else []
            result['selection'] = ids
            if not ids:
                return result
            selected, scope = self.selection(ids)
            result['scope'] = scope
            saved = db.execute('SELECT value FROM settings WHERE key=?', ('remaining:' + scope,)).fetchone()
            result['remaining'] = int(saved[0]) if saved else None
            # Old managed comparisons are read-only history, never deletion candidates.
            if history:
                groups = """SELECT DISTINCT m.scope,m.group_id FROM members m JOIN photos p USING(id)
                    WHERE p.deleted IS NOT NULL AND m.source<>'@managed'
                      AND (m.scope=? OR (m.scope=? AND NOT EXISTS
                        (SELECT 1 FROM members n WHERE n.scope=? AND n.id=m.id)))"""
                params = (scope, scope.removeprefix(SOURCE_SCOPE), scope)
            else:
                groups = """SELECT scope,group_id FROM members JOIN photos USING(id)
                    WHERE scope=? AND deleted IS NULL GROUP BY group_id HAVING """ + (
                    'count(DISTINCT source)>1' if len(selected) > 1 else 'count(*)>1')
                params = (scope,)
            result['total'] = db.execute('SELECT count(*) FROM (' + groups + ')', params).fetchone()[0]
            for row in db.execute(groups + ' ORDER BY scope,group_id LIMIT ? OFFSET ?', (*params, result['limit'], offset)):
                members = db.execute("""SELECT id,source,path,sha,p.size,deleted,copied FROM members m JOIN photos p USING(id)
                    WHERE scope=? AND group_id=? AND source<>'@managed' AND (? OR deleted IS NULL)
                    ORDER BY deleted IS NOT NULL, source, path""",
                    (row['scope'], row['group_id'], history)).fetchall()
                result['groups'].append(dict(size=members[0]['size'],
                    exact=len({m['sha'] for m in members}) == 1,
                    items=[dict(id=m['id'], path=m['path'], source=m['source'], deleted=m['deleted'],
                                managed=False, copy=str(self.copy_path(m)) if m['copied'] else None) for m in members]))
        return result

    def source_path(self, row):
        source = self.sources().get(row['source'])
        path = Path(row['path'])
        managed = Path(self.library.config()['managed_root']).resolve()
        if (not source or self.library.local(path) != path or
                not path.is_relative_to(source['root']) or
                (not source.get('recursive', True) and path.parent != Path(source['root'])) or
                any(path.is_relative_to(p) for p in (self.library.db, managed, self.root)) or
                path.suffix.lower() not in IMAGE_EXTENSIONS):
            raise ValueError('소스 경로 또는 등록 정보가 변경되었습니다.')
        return path

    def verify(self, row, check_hash=True):
        path = self.source_path(row)
        if signature(path)[0] != row['signature'] or (check_hash and digest(path) != row['sha']):
            raise ValueError('원본 경로 또는 내용이 변경되었습니다. 다시 검색하세요.')
        return path

    def remove(self, data):
        with self.library.writing(), self.connect() as db:
            selected, scope = self.selection(data.get('source_ids'))
            return self.remove_one(db, selected, scope, data, exact_only=False)

    def remove_one(self, db, selected, scope, data, exact_only):
        rows = db.execute("""SELECT p.*,m.group_id,m.source FROM members m JOIN photos p USING(id)
            WHERE scope=? AND id IN (?,?) AND deleted IS NULL""",
            (scope, data['id'], data['keep'])).fetchall()
        if len(rows) != 2 or rows[0]['group_id'] != rows[1]['group_id']:
            raise ValueError('같은 그룹에 보존할 다른 원본이 필요합니다.')
        victim, keep = sorted(rows, key=lambda row: row['id'] != data['id'])
        if len(selected) > 1 and victim['source'] == keep['source']:
            raise ValueError('다른 소스에서 보존할 원본을 선택하세요.')
        if data.get('confirm_path') != victim['path'] or not similar(victim, keep):
            raise ValueError('삭제 경로와 보존할 유사 사진을 다시 확인하세요.')
        if exact_only and (not victim['sha'] or victim['sha'] != keep['sha']):
            raise ValueError('일괄 삭제는 내용이 동일한 원본만 가능합니다.')
        survivor = self.verify(keep)
        original = self.verify(victim)
        if not victim['copied']:
            self.archive(db, victim)
        backup = self.copy_path(victim)
        backup_signature = signature(backup)[0]
        if digest(backup) != victim['sha']:
            raise ValueError('보관용 복사본 검증에 실패했습니다. 삭제하지 않습니다.')
        if (signature(survivor)[0] != keep['signature'] or
                signature(original)[0] != victim['signature'] or original.resolve() != original):
            raise ValueError('확인 중 파일이 변경되었습니다.')
        if survivor.resolve() != survivor or signature(backup)[0] != backup_signature:
            raise ValueError('확인 중 보존 경로가 변경되었습니다.')
        db.execute('UPDATE photos SET deleted=? WHERE id=?', (now(), victim['id']))
        # A crash after unlink must still leave a durable restore record.
        db.commit()
        try:
            original.unlink()
        except OSError:
            db.execute('UPDATE photos SET deleted=NULL WHERE id=?', (victim['id'],))
            db.commit()
            raise
        return dict(deleted=str(original), copy=str(backup))

    def restore_one(self, db, scope, data):
        row = db.execute("""SELECT p.*,m.source FROM photos p JOIN members m USING(id)
            WHERE m.scope IN (?,?) AND p.id=? AND p.deleted IS NOT NULL
              AND m.source<>'@managed' AND p.copied=1""",
            (scope, scope.removeprefix(SOURCE_SCOPE), data['id'])).fetchone()
        if not row or data['confirm_path'] != row['path']:
            raise ValueError('이 소스 조합에서 복원할 원본을 찾을 수 없습니다.')
        target = self.source_path(row)
        if target.exists() or target.is_symlink() or db.execute(
                'SELECT 1 FROM photos WHERE path=? AND deleted IS NULL', (str(target),)).fetchone():
            raise ValueError('복원 경로에 이미 파일 또는 활성 기록이 있습니다.')
        source = self.copy_path(row)
        if not source.is_file() or source.resolve() != source:
            raise ValueError('보관용 복사본을 찾을 수 없습니다.')
        if not target.parent.is_dir():
            raise ValueError('원본 폴더 연결과 경로를 확인하세요.')
        # Stage on the destination filesystem. Linking is atomic and never replaces
        # a file created by someone else while the backup was being checked.
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
            staging = Path(out.name)
        try:
            shutil.copyfile(source, staging)
            if digest(staging) != row['sha']:
                raise ValueError('보관용 복사본의 해시가 다릅니다.')
            mtime = int(row['signature'].split(':')[3])
            os.utime(staging, ns=(mtime, mtime))
            if self.source_path(row) != target:
                raise ValueError('복원 중 원본 경로가 변경되었습니다.')
            os.link(staging, target)
        finally:
            staging.unlink(missing_ok=True)
        db.execute('UPDATE photos SET deleted=NULL,signature=? WHERE id=?',
                   (signature(target)[0], row['id']))
        db.commit()

    def suggestions(self, ids, restore):
        sources, scope = self.selection(ids)
        with self.connect() as db:
            if restore:
                rows = db.execute("""SELECT DISTINCT p.id,p.path,p.deleted FROM members m JOIN photos p USING(id)
                    WHERE m.scope IN (?,?) AND m.source<>'@managed' AND p.deleted IS NOT NULL
                    AND p.copied=1 ORDER BY p.deleted DESC,p.id LIMIT 3000""",
                    (scope, scope.removeprefix(SOURCE_SCOPE)))
                return [dict(id=row['id'], confirm_path=row['path']) for row in rows]
            # Stream exact groups from all pages. Retain the first source/path,
            # and never nominate a same-source survivor for a multi-source search.
            rows = db.execute("""WITH eligible AS (
                    SELECT group_id FROM members JOIN photos USING(id)
                    WHERE scope=? AND deleted IS NULL GROUP BY group_id
                    HAVING count(*)>1 AND count(sha)=count(*) AND min(sha)=max(sha))
                SELECT m.group_id,m.source,p.id,p.path FROM eligible JOIN members m USING(group_id)
                    JOIN photos p USING(id) WHERE m.scope=? AND p.deleted IS NULL
                    ORDER BY m.group_id,m.source,p.path""", (scope, scope))
            result, keep = [], None
            for row in rows:
                if keep is None or keep['group_id'] != row['group_id']:
                    keep = row
                elif len(sources) == 1 or keep['source'] != row['source']:
                    result.append(dict(id=row['id'], confirm_path=row['path'],
                                       keep=keep['id'], keep_path=keep['path']))
                    if len(result) == 3000:
                        break
            return result

    def prepare_batch(self, data):
        ids, items, action = data.get('source_ids'), data.get('items'), data.get('action')
        selected, scope = self.selection(ids)
        if action not in ('remove', 'restore') or not isinstance(items, list) or not 1 <= len(items) <= 3000:
            raise ValueError('삭제 또는 복원할 원본을 1~3,000장 선택하세요.')
        keys = ('id', 'confirm_path', 'keep') if action == 'remove' else ('id', 'confirm_path')
        if any(not isinstance(item, dict) or any(not isinstance(item.get(k), str) or not item[k]
                                                 for k in keys) for item in items):
            raise ValueError('원본 선택 정보가 올바르지 않습니다.')
        victims = {item['id'] for item in items}
        if len(victims) != len(items) or (action == 'remove' and any(item['keep'] in victims for item in items)):
            raise ValueError('선택이 중복되었거나 보존할 원본이 삭제 대상에 포함되어 있습니다.')

        def run(progress, stopped):
            state = dict(scope=scope, source_ids=ids, phase=action, processed=0, total=len(items),
                         succeeded=0, failed=0, errors=[])
            with self.library.writing(), self.connect() as db:
                if self.selection(ids)[1] != scope:
                    raise ValueError('소스 설정이 변경되었습니다.')
                for item in items:
                    if stopped():
                        state['status'] = 'stopped'
                        break
                    state['current'] = item['confirm_path']
                    progress(dict(state))
                    try:
                        if action == 'remove':
                            self.remove_one(db, selected, scope, item, exact_only=True)
                        else:
                            self.restore_one(db, scope, item)
                    except (OSError, ValueError) as exc:
                        db.rollback()
                        state['failed'] += 1
                        if len(state['errors']) < 10:
                            state['errors'].append(f"{item['confirm_path']} · {exc}")
                    else:
                        state['succeeded'] += 1
                    state['processed'] += 1
                    progress(dict(state))
            state.pop('current', None)
            if state['failed'] and 'status' not in state:
                state['status'] = 'failed'
            return state
        return run, 'similar_' + action

    def preview(self, photo_id, small):
        with self.connect() as db:
            photo = db.execute('''SELECT p.*,m.source FROM photos p JOIN members m USING(id)
                WHERE id=? AND m.source<>'@managed' AND (p.copied=1 OR p.sha IS NOT NULL) LIMIT 1''', (photo_id,)).fetchone()
            if not photo:
                abort(404)
            path = self.copy_path(photo) if photo['copied'] else self.verify(photo, check_hash=False)
        if not path.is_file():
            abort(404)
        if not small:
            return send_file(path)
        with Image.open(path) as image:
            image.draft('RGB', (400, 300))
            image.thumbnail((400, 300))
            buffer = io.BytesIO()
            ImageOps.exif_transpose(image).convert('RGB').save(buffer, format='JPEG')
            buffer.seek(0)
            return send_file(buffer, mimetype='image/jpeg')


def register_similar(app, library, launch, body):
    store = SimilarPhotos(library)

    @app.get('/api/similar')
    def similar_page():
        offset = max(0, int(request.args.get('offset', 0)))
        return jsonify(store.page(request.args.getlist('source'), offset, request.args.get('history') == '1'))

    @app.post('/api/similar/scan')
    def similar_scan():
        data = body()
        ids, limit = data.get('source_ids'), data.get('limit', 50000)
        store.selection(ids)
        if type(limit) is not int or not 1 <= limit <= 50000:
            raise ValueError('한 번에 1~50,000장을 지정하세요.')
        auto_continue = data.get('auto_continue', False)
        if not isinstance(auto_continue, bool):
            raise ValueError('자동 이어서 검사 설정을 확인하세요.')
        return launch(lambda progress, stopped: store.scan(ids, limit, progress, stopped, auto_continue),
                      'similar_scan')

    @app.get('/api/similar/<photo_id>/file')
    def similar_file(photo_id):
        return store.preview(photo_id, request.args.get('thumb') == '1')

    @app.post('/api/similar/remove')
    def similar_remove():
        return jsonify(store.remove(body()))

    @app.get('/api/similar/selection')
    def similar_selection():
        return jsonify(items=store.suggestions(request.args.getlist('source'), request.args.get('history') == '1'))

    @app.post('/api/similar/batch')
    def similar_batch():
        return launch(*store.prepare_batch(body()))
