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
        return selected, hashlib.sha256(json.dumps(key).encode()).hexdigest()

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

    def compare(self, db, scope, entry, check, managed):
        photo = self.register(db, entry)
        group = photo['id']
        candidates = db.execute("""SELECT m.group_id,p.* FROM members m JOIN photos p USING(id)
            WHERE m.scope=? AND m.size=? AND p.deleted IS NULL AND p.error IS NULL
              AND (?=0 OR m.source='@managed') ORDER BY m.group_id""",
            (scope, entry['size'], managed))
        last = match = None
        for candidate in candidates:
            check()
            if last == candidate['group_id']:
                continue
            photo = self.feature(db, photo)
            if photo['error']:
                break
            candidate_photo = self.feature(db, candidate)
            if candidate_photo['error']:
                continue
            last = candidate['group_id']
            if photo['sha'] == candidate_photo['sha']:
                group, match = last, candidate_photo
                break
            if match is None and similar(photo, candidate_photo):
                group, match = last, candidate_photo
        if match:
            if not managed:
                self.archive(db, match)
            if not managed or photo['sha'] != match['sha']:
                self.archive(db, photo)
        db.execute('INSERT INTO members VALUES(?,?,?,?,?)',
                   (scope, photo['id'], entry['source'], entry['size'], group))
        return group != photo['id']

    def inventory_managed(self, db, state, progress, check):
        from photo_capacity import PhotoSizes, save_profile
        root = self.library.local(self.library.config()['managed_root'])
        sizes = PhotoSizes()
        def failed(exc):
            raise exc
        state['managed'] = 0
        if not root.is_dir():
            raise ValueError('관리 폴더에 접근할 수 없습니다.')
        for base, folders, names in os.walk(root, onerror=failed):
            check()
            folders[:] = [d for d in folders if not d.startswith('.') and not (Path(base) / d).is_symlink()]
            for name in names:
                check()
                path = Path(base) / name
                if name.startswith('.') or path.suffix.lower() not in IMAGE_EXTENSIONS or path.is_symlink():
                    continue
                sig, size = signature(path)
                db.execute("INSERT INTO inventory VALUES(?,'@managed',?,?)", (str(path), sig, size))
                sizes.add(path, size)
                state['managed'] += 1
                if state['managed'] % 250 == 0:
                    progress(dict(state, current=str(path)))
        save_profile(self.library.db, sizes.profile('managed'))

    def reconcile(self, db, scope, managed):
        # A baseline change invalidates only source comparisons in the affected size buckets.
        db.execute("""CREATE TEMP TABLE changed_sizes(size INTEGER PRIMARY KEY)""")
        db.execute("""INSERT OR IGNORE INTO changed_sizes
            SELECT m.size FROM members m JOIN photos p USING(id) LEFT JOIN inventory i ON i.path=p.path
            WHERE m.scope=? AND m.source='@managed' AND (i.path IS NULL OR p.signature<>i.signature)""", (scope,))
        db.execute("""DELETE FROM photos WHERE deleted IS NULL AND path IN
            (SELECT i.path FROM inventory i JOIN photos p ON p.path=i.path
             WHERE p.deleted IS NULL AND p.signature<>i.signature)""")
        db.execute("""DELETE FROM members WHERE scope=? AND id IN
            (SELECT m.id FROM members m JOIN photos p USING(id) LEFT JOIN inventory i ON i.path=p.path
             WHERE m.scope=? AND p.deleted IS NULL AND i.path IS NULL)""", (scope, scope))
        db.execute("""CREATE TEMP TABLE fresh AS SELECT i.* FROM inventory i
            LEFT JOIN photos p ON p.path=i.path AND p.deleted IS NULL
            LEFT JOIN members m ON m.id=p.id AND m.scope=? WHERE i.source='@managed' AND m.id IS NULL""", (scope,))
        db.execute('INSERT OR IGNORE INTO changed_sizes SELECT size FROM fresh')
        mode = 'managed' if managed else 'source'
        previous = db.execute('SELECT value FROM settings WHERE key=?', (scope,)).fetchone()
        if previous and previous[0] != mode:
            db.execute("INSERT OR IGNORE INTO changed_sizes SELECT size FROM inventory WHERE source<>'@managed'")
        if not previous or previous[0] != mode:
            db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', (scope, mode))
        db.execute("""DELETE FROM members WHERE scope=? AND source<>'@managed'
            AND size IN (SELECT size FROM changed_sizes) AND id NOT IN (SELECT id FROM photos WHERE deleted IS NOT NULL)""", (scope,))
        for entry in db.execute('SELECT * FROM fresh'):
            photo = self.register(db, entry)
            db.execute("INSERT INTO members VALUES(?,?,'@managed',?,?)", (scope, photo['id'], photo['size'], photo['id']))

    def scan(self, ids, limit, progress, stopped):
        state = dict(phase='inventory', source_ids=ids, found=0, processed=0, matched=0)
        def check():
            if stopped():
                raise Stopped

        with self.library.writing(), self.connect() as db:
            selected, scope = self.selection(ids)
            db.execute("INSERT OR REPLACE INTO settings VALUES('selection',?)", (json.dumps(ids),))
            db.commit()
            db.execute('CREATE TEMP TABLE inventory(path TEXT PRIMARY KEY,source TEXT,signature TEXT,size INTEGER)')
            progress(dict(state))
            try:
                self.inventory_managed(db, state, progress, check)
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
                self.reconcile(db, scope, state['managed'])
                db.execute("""CREATE TEMP TABLE pending AS SELECT i.* FROM inventory i
                    LEFT JOIN photos p ON p.path=i.path AND p.deleted IS NULL
                    LEFT JOIN members m ON m.id=p.id AND m.scope=? WHERE i.source<>'@managed' AND m.id IS NULL""", (scope,))
                count = db.execute('SELECT count(*) FROM pending').fetchone()[0]
                total = db.execute('SELECT count(*) FROM inventory').fetchone()[0] - state['managed']
                state.update(phase='compare', found=total, unchanged=total-count,
                             total=min(count, limit), remaining=count)
                db.commit()
                progress(dict(state))
                for entry in db.execute('SELECT * FROM pending ORDER BY rowid LIMIT ?', (limit,)):
                    check()
                    state['current'] = entry['path']
                    state['matched'] += self.compare(db, scope, entry, check, state['managed'])
                    state['processed'] += 1
                    state['remaining'] -= 1
                    if state['processed'] % 100 == 0:
                        db.commit()
                    progress(dict(state))
            except Stopped:
                state['status'] = 'stopped'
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
                      managed_root=self.library.config()['managed_root'], root=str(self.root), database=str(self.db), groups=[], total=0, offset=offset, limit=10)
        with self.connect() as db:
            if not ids:
                last = db.execute("SELECT value FROM settings WHERE key='selection'").fetchone()
                ids = [key for key in json.loads(last[0]) if key in sources] if last else []
            result['selection'] = ids
            if not ids:
                return result
            _, scope = self.selection(ids)
            # Limit by group, so the user sees every path in a matching set.
            groups = """SELECT group_id FROM members JOIN photos USING(id)
                WHERE scope=? GROUP BY group_id HAVING """ + (
                'count(deleted)>0' if history else 'sum(deleted IS NULL)>1')
            result['total'] = db.execute('SELECT count(*) FROM (' + groups + ')', (scope,)).fetchone()[0]
            for row in db.execute(groups + ' ORDER BY group_id LIMIT ? OFFSET ?', (scope, result['limit'], offset)):
                members = db.execute("""SELECT id,source,path,sha,p.size,deleted,copied FROM members m JOIN photos p USING(id)
                    WHERE scope=? AND group_id=? ORDER BY source='@managed' DESC, deleted IS NOT NULL, path""",
                    (scope, row['group_id'])).fetchall()
                result['groups'].append(dict(size=members[0]['size'],
                    exact=len({m['sha'] for m in members}) == 1,
                    items=[dict(id=m['id'], path=m['path'], source=m['source'], deleted=m['deleted'],
                                managed=m['source']=='@managed', copy=str(self.copy_path(m)) if m['copied'] else None) for m in members]))
        return result

    def verify(self, row, check_hash=True):
        source = self.sources().get(row['source'])
        path = Path(row['path'])
        managed = Path(self.library.config()['managed_root']).resolve()
        baseline = row['source'] == '@managed'
        if baseline:
            source = {'root': str(managed)}
        if (not source or self.library.local(path) != path or
                not path.is_relative_to(source['root']) or
                (not source.get('recursive', True) and path.parent != Path(source['root'])) or
                any(path.is_relative_to(p) for p in (self.library.db, managed / '.trash', self.root)) or
                (not baseline and path.is_relative_to(managed)) or
                path.suffix.lower() not in IMAGE_EXTENSIONS or
                signature(path)[0] != row['signature'] or (check_hash and digest(path) != row['sha'])):
            raise ValueError('원본 경로 또는 내용이 변경되었습니다. 다시 검색하세요.')
        return path

    def remove(self, data):
        with self.library.writing(), self.connect() as db:
            _, scope = self.selection(data.get('source_ids'))
            rows = db.execute("""SELECT p.*,m.group_id,m.source FROM members m JOIN photos p USING(id)
                WHERE scope=? AND id IN (?,?) AND deleted IS NULL""",
                (scope, data['id'], data['keep'])).fetchall()
            if len(rows) != 2 or rows[0]['group_id'] != rows[1]['group_id']:
                raise ValueError('같은 그룹에 보존할 다른 원본이 필요합니다.')
            victim, keep = sorted(rows, key=lambda row: row['id'] != data['id'])
            if victim['source'] == '@managed':
                raise ValueError('관리 파일은 삭제할 수 없습니다.')
            if data.get('confirm_path') != victim['path'] or not similar(victim, keep):
                raise ValueError('삭제 경로와 보존할 유사 사진을 다시 확인하세요.')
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
            original.unlink()
            return dict(deleted=str(original), copy=str(backup))

    def preview(self, photo_id, small):
        with self.connect() as db:
            photo = db.execute('''SELECT p.*,m.source FROM photos p JOIN members m USING(id)
                WHERE id=? AND (p.copied=1 OR p.sha IS NOT NULL) LIMIT 1''', (photo_id,)).fetchone()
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
        return launch(lambda progress, stopped: store.scan(ids, limit, progress, stopped), 'similar_scan')

    @app.get('/api/similar/<photo_id>/file')
    def similar_file(photo_id):
        return store.preview(photo_id, request.args.get('thumb') == '1')

    @app.post('/api/similar/remove')
    def similar_remove():
        return jsonify(store.remove(body()))
