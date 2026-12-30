"""Incremental, size-first visual comparisons, independent of the media JSON."""
import errno
import hashlib
import io
import json
import os
import shutil
import sqlite3
import stat
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from flask import abort, jsonify, request, send_file
from PIL import Image, ImageChops, ImageOps, ImageStat

from library import IMAGE_EXTENSIONS, digest, now
from scan_engine import local_media_files
import similar_runs


# Keep legacy deletion records and photo features, but never resume a managed comparison.
SOURCE_SCOPE = 'sources-v1:'

# Preserve old copied=1 records. A photo may have both a legacy copy and a trash entry.
LEGACY = 1
TRASH = 2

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
CREATE TABLE IF NOT EXISTS legacy_cleanup(name TEXT PRIMARY KEY, signature TEXT NOT NULL);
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
    def __init__(self, library, version=None, job_id=None):
        self.version = version
        self.job_id = job_id
        self.library = library
        self.root = library.db.parent / 'similar_find'
        key = hashlib.sha256(str(library.db).encode()).hexdigest()[:16]
        self.db = self.root / 'similar_db' / (key + '.sqlite')
        self.copies = self.root / 'photos'
        self.trash = self.root / 'trash'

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
        for folder in (self.root, self.db.parent):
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
            db.executescript(SCHEMA + similar_runs.SCHEMA)
            with db:
                yield db
        finally:
            db.close()

    def copy_path(self, photo, *, trash=False):
        suffix = Path(photo['path']).suffix.lower()
        if len(photo['id']) != 32 or not photo['id'].isalnum() or suffix not in IMAGE_EXTENSIONS:
            raise ValueError('잘못된 사진 정보입니다.')
        folder = self.trash if trash else self.copies
        if folder.is_symlink() or folder.resolve() != folder:
            raise ValueError('보관 폴더 링크는 사용할 수 없습니다.')
        path = folder / (photo['id'] + suffix)
        if path.is_symlink():
            raise ValueError('복사본 링크는 사용할 수 없습니다.')
        return path

    def stored_path(self, photo):
        if not photo['deleted'] or not photo['copied']:
            raise ValueError('삭제한 원본의 보관 기록이 없습니다.')
        return self.copy_path(photo, trash=bool(photo['copied'] & TRASH))

    def stage_move(self, source, target, row, *, legacy=False):
        """Publish without overwriting. The caller removes the source only after verification."""
        before, size = signature(source)
        if (size != row['size'] or source.resolve() != source or target.parent.resolve() != target.parent
                or (not row['deleted'] and before != row['signature'])):
            raise ValueError('이동 경로 또는 파일 크기가 변경되었습니다.')
        linked = False
        if not legacy and source.stat().st_nlink == 1:
            try:
                os.link(source, target, follow_symlinks=False)
                linked = True
            except OSError as exc:
                if exc.errno not in (errno.EXDEV, errno.EOPNOTSUPP, errno.EPERM):
                    raise
        if not linked:
            reserve = self.library.config().get('scan_min_free_mb', 512) * 1024 ** 2
            if shutil.disk_usage(target.parent).free < size + reserve:
                raise ValueError('이동할 공간이 부족합니다.')
            with source.open('rb') as src:
                dst = target.open('xb')
                try:
                    with dst:
                        shutil.copyfileobj(src, dst)
                        dst.flush()
                        os.fsync(dst.fileno())
                    shutil.copystat(source, target)
                    if legacy:
                        mtime = int(row['signature'].split(':')[3])
                        os.utime(target, ns=(mtime, mtime))
                except BaseException:
                    target.unlink(missing_ok=True)
                    raise
        try:
            after, published = signature(source)[0], signature(target)[0]
            # Creating a hard link changes ctime, but must preserve inode, size and mtime.
            if ((linked and (not source.samefile(target) or before.rsplit(':', 1)[0] != after.rsplit(':', 1)[0]))
                    or (not linked and before != after) or digest(target) != row['sha']
                    or signature(source)[0] != after or signature(target)[0] != published):
                raise ValueError('이동 중 원본이 변경되었거나 해시가 다릅니다.')
            return after, published
        except BaseException:
            if source.is_file() and target.resolve() == target and source.resolve() == source:
                target.unlink(missing_ok=True)
            raise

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
                    matches = {group_id: None}
                    break
                if matches:
                    continue
            matches[group_id] = None

        group = next(iter(matches), photo['id'])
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

    @contextmanager
    def scan_session(self, state, limit, auto_continue, expected_scope):
        with self.library.writing(), self.connect() as db:
            selected, scope = self.selection(state['source_ids'])
            if expected_scope is not None and scope != expected_scope:
                raise ValueError('기존 유사 사진 검사와 소스 경로 또는 검사 범위가 달라졌습니다.')
            state['scope'] = scope
            run = similar_runs.ScanRun(db, state, selected, limit, auto_continue, self.version, self.job_id,
                                       self.library.config()['managed_root'])
            try:
                yield db, selected, scope, run
                run.save(state, state.get('status', 'completed'))
            except Exception as exc:
                db.rollback()
                run.save(state, 'failed', str(exc)[:1000])
                raise

    def scan(self, ids, limit, progress, stopped, auto_continue=False, *, expected_scope=None):
        state = dict(phase='inventory', source_ids=ids, found=0, processed=0, matched=0)
        def check():
            if stopped():
                raise Stopped

        with self.scan_session(state, limit, auto_continue, expected_scope) as (db, selected, scope, run):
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
                    run.save(state)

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
                query, params = self.active_groups(scope, len(selected))
                state['groups'] = db.execute('SELECT count(*) FROM (' + query + ')', params).fetchone()[0]
            state['invalid'] = db.execute("""SELECT count(*) FROM members JOIN photos USING(id)
                WHERE scope=? AND error IS NOT NULL""", (scope,)).fetchone()[0]
            progress(dict(state))
            return state

    @staticmethod
    def active_groups(scope, source_count, kind='all'):
        eligible = 'count(DISTINCT source)>1' if source_count > 1 else 'count(*)>1'
        exact = "count(sha)=count(*) AND min(sha)=max(sha) AND min(sha)<>''"
        group_filter = {'all': '', 'exact': f' AND ({exact})', 'near': f' AND NOT ({exact})'}[kind]
        return ("""SELECT scope,group_id FROM members JOIN photos USING(id)
                   WHERE scope=? AND deleted IS NULL GROUP BY group_id HAVING """
                + eligible + group_filter, (scope,))

    def page(self, ids, offset, history, kind='all'):
        sources = self.sources()
        result = dict(sources=[dict(source_id=key, root=s['root']) for key, s in sources.items()],
                      managed_root=self.library.config()['managed_root'], root=str(self.root),
                      copies=str(self.copies), trash=str(self.trash), database=str(self.db), groups=[], total=0, offset=offset, limit=10)
        with self.connect() as db:
            db.execute('BEGIN')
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
                groups, params = self.active_groups(scope, len(selected), kind)
            result['total'] = db.execute('SELECT count(*) FROM (' + groups + ')', params).fetchone()[0]
            for row in db.execute(groups + ' ORDER BY scope,group_id LIMIT ? OFFSET ?', (*params, result['limit'], offset)):
                members = db.execute("""SELECT id,source,path,sha,p.size,deleted,copied FROM members m JOIN photos p USING(id)
                    WHERE scope=? AND group_id=? AND source<>'@managed' AND (? OR deleted IS NULL)
                    ORDER BY deleted IS NOT NULL, source, path""",
                    (row['scope'], row['group_id'], history)).fetchall()
                result['groups'].append(dict(size=members[0]['size'],
                    exact=bool(members[0]['sha']) and all(m['sha'] == members[0]['sha'] for m in members),
                    items=[dict(id=m['id'], path=m['path'], source=m['source'], deleted=m['deleted'],
                                managed=False, copy=str(self.stored_path(m))
                                if m['deleted'] and m['copied'] else None) for m in members]))
        return result

    def duplicate_paths(self, ids):
        sources, scope = self.selection(ids)
        if self.db.resolve() != self.db:
            raise ValueError('잘못된 유사 사진 DB 경로입니다.')
        if not self.db.is_file():
            return []

        # Match stored content hashes within the selected scan scope, including
        # exact matches in groups that also contain visually similar photos.
        with closing(sqlite3.connect(self.db.as_uri() + '?mode=ro', uri=True)) as db:
            rows = db.execute("""WITH active AS (
                    SELECT m.source, p.path, p.size, p.sha
                    FROM members m JOIN photos p USING(id)
                    WHERE m.scope=? AND m.source<>'@managed' AND p.deleted IS NULL
                      AND p.error IS NULL AND p.sha<>''
                ), exact AS (
                    SELECT size, sha FROM active GROUP BY size, sha
                    HAVING count(*)>1 AND count(DISTINCT source)>=?
                )
                SELECT path FROM active JOIN exact USING(size, sha) ORDER BY path""",
                (scope, min(len(sources), 2)))
            return [path for (path,) in rows]

    def source_path(self, row, *, sources=None, managed=None):
        source = (self.sources() if sources is None else sources).get(row['source'])
        path = Path(row['path'])
        if managed is None:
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
        backup = self.copy_path(victim, trash=True)
        self.trash.mkdir(exist_ok=True, mode=0o700)
        if backup.exists():
            raise ValueError('휴지통에 같은 이름의 파일이 있어 이동하지 않습니다.')
        src_sig, dst_sig = self.stage_move(original, backup, victim)
        try:
            # A crash after unlink must still leave a durable restore record.
            db.execute('UPDATE photos SET deleted=?, copied=copied|? WHERE id=?',
                       (now(), TRASH, victim['id']))
            db.commit()
            if (survivor.resolve() != survivor or signature(survivor)[0] != keep['signature']
                    or original.resolve() != original or signature(original)[0] != src_sig
                    or backup.resolve() != backup or signature(backup)[0] != dst_sig):
                raise ValueError('확인 중 파일이 변경되었습니다.')
            original.unlink()
        except Exception:
            db.rollback()
            # Keep the recovery file if the original vanished or changed.
            if original.is_file() and original.resolve() == original and signature(original)[0] == src_sig:
                if backup.resolve() == backup and signature(backup)[0] == dst_sig:
                    os.unlink(backup)
                db.execute('UPDATE photos SET deleted=NULL,copied=?,signature=? WHERE id=?',
                           (victim['copied'], signature(original)[0], victim['id']))
                db.commit()
            raise
        return dict(deleted=str(original), copy=str(backup))

    def restore_one(self, db, scope, data):
        row = db.execute("""SELECT p.*,m.source FROM photos p JOIN members m USING(id)
            WHERE m.scope IN (?,?) AND p.id=? AND p.deleted IS NOT NULL
              AND m.source<>'@managed' AND p.copied<>0""",
            (scope, scope.removeprefix(SOURCE_SCOPE), data['id'])).fetchone()
        if not row or data['confirm_path'] != row['path']:
            raise ValueError('이 소스 조합에서 복원할 원본을 찾을 수 없습니다.')
        target = self.source_path(row)
        if target.exists() or target.is_symlink() or db.execute(
                'SELECT 1 FROM photos WHERE path=? AND deleted IS NULL', (str(target),)).fetchone():
            raise ValueError('복원 경로에 이미 파일 또는 활성 기록이 있습니다.')
        source = self.stored_path(row)
        if not target.parent.is_dir():
            raise ValueError('원본 폴더 연결과 경로를 확인하세요.')
        legacy = not row['copied'] & TRASH
        src_sig, dst_sig = self.stage_move(source, target, row, legacy=legacy)
        if (self.source_path(row) != target or signature(target)[0] != dst_sig
                or source.resolve() != source or signature(source)[0] != src_sig):
            raise ValueError('복원 중 파일이 변경되었습니다. 두 경로를 확인하세요.')
        # Publish the restored path in SQLite before dropping the recovery file.
        db.execute('UPDATE photos SET deleted=NULL,signature=?,copied=copied&? WHERE id=?',
                   (dst_sig, LEGACY, row['id']))
        db.commit()
        if not legacy:
            if (source.resolve() != source or signature(source)[0] != src_sig
                    or target.resolve() != target or signature(target)[0] != dst_sig):
                raise ValueError('복원 파일이 변경되어 휴지통에도 보관합니다.')
            try:
                source.unlink()
            except OSError:
                # Both paths still exist. Return to a retryable deleted state.
                if (target.resolve() == target and signature(target)[0] == dst_sig
                        and source.resolve() == source and signature(source)[0] == src_sig):
                    os.unlink(target)
                    db.execute('UPDATE photos SET deleted=?,signature=?,copied=? WHERE id=?',
                               (row['deleted'], row['signature'], row['copied'], row['id']))
                    db.commit()
                raise
            # Unlinking a hard link changes ctime on the remaining path.
            db.execute('UPDATE photos SET signature=? WHERE id=?', (signature(target)[0], row['id']))
            db.commit()

    def suggestions(self, ids, restore):
        sources, scope = self.selection(ids)
        with self.connect() as db:
            if restore:
                rows = db.execute("""SELECT DISTINCT p.id,p.path,p.deleted FROM members m JOIN photos p USING(id)
                    WHERE m.scope IN (?,?) AND m.source<>'@managed' AND p.deleted IS NOT NULL
                    AND p.copied<>0 ORDER BY p.deleted DESC,p.id LIMIT 3000""",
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

    def check_legacy(self, db, path, expected=None):
        row = db.execute("""SELECT p.*,m.source FROM photos p JOIN members m USING(id)
            WHERE p.id=? AND p.deleted IS NULL AND p.copied=? AND p.sha IS NOT NULL
            ORDER BY m.source='@managed' LIMIT 1""", (path.stem, LEGACY)).fetchone()
        if not row or self.copy_path(row) != path or path.lstat().st_nlink != 1:
            raise ValueError('미등록 파일 또는 복원에 필요한 파일입니다.')
        sig, size = signature(path)
        if size != row['size'] or (expected is not None and expected != sig):
            raise ValueError('기존 복사본이 변경되었습니다.')
        if row['source'] == '@managed':
            original = Path(row['path'])
            managed = Path(self.library.config()['managed_root']).resolve()
            if not original.is_relative_to(managed) or original.resolve() != original:
                raise ValueError('관리 경로가 변경되었습니다.')
        else:
            original = self.source_path(row)
        if (original.samefile(path) or signature(original)[0] != row['signature']
                or digest(original) != row['sha'] or digest(path) != row['sha']
                or original.resolve() != original or signature(original)[0] != row['signature']
                or path.resolve() != path or signature(path)[0] != sig):
            raise ValueError('원본 또는 복사본 검증 실패')
        return sig, size

    def cleanup(self, plan_id, progress, stopped):
        preview = plan_id is None
        state = dict(phase='cleanup', preview=preview, processed=0, total=0,
                     verified=0, skipped=0, bytes=0, examples=[])
        with self.library.writing(), self.connect() as db:
            if self.copies.is_symlink() or self.copies.resolve() != self.copies:
                raise ValueError('기존 복사본 폴더 링크는 사용할 수 없습니다.')
            if preview:
                db.execute('DELETE FROM legacy_cleanup')
            else:
                token = db.execute("SELECT value FROM settings WHERE key='cleanup_plan'").fetchone()
                if not token or token[0] != plan_id:
                    raise ValueError('기존 복사본 정리 미리보기를 다시 실행하세요.')
            db.execute("DELETE FROM settings WHERE key='cleanup_plan'")
            db.commit()
            progress(dict(state))
            if preview:
                if not self.copies.exists():
                    return state
                with os.scandir(self.copies) as entries:
                    for _ in entries:
                        if stopped():
                            return dict(state, status='stopped')
                        state['total'] += 1
                paths = ((path, None) for path in self.copies.iterdir())
            else:
                state['total'] = db.execute('SELECT count(*) FROM legacy_cleanup').fetchone()[0]
                paths = ((self.copies / row['name'], row['signature'])
                         for row in db.execute('SELECT name,signature FROM legacy_cleanup'))
            for path, expected in paths:
                if stopped():
                    state['status'] = 'stopped'
                    break
                progress(dict(state, current=str(path)))
                try:
                    sig, size = self.check_legacy(db, path, expected)
                    if preview:
                        db.execute('INSERT INTO legacy_cleanup VALUES(?,?)', (path.name, sig))
                    else:
                        path.unlink()
                        db.execute('UPDATE photos SET copied=0 WHERE id=?', (path.stem,))
                except (OSError, ValueError) as exc:
                    state['skipped'] += 1
                    if len(state['examples']) < 5:
                        state['examples'].append(f'{path.name} · {exc}')
                else:
                    state['verified'] += 1
                    state['bytes'] += size
                state['processed'] += 1
                if state['processed'] % 100 == 0:
                    db.commit()
            if preview and state['verified'] and not state.get('status'):
                state['plan_id'] = uuid.uuid4().hex
                db.execute("INSERT INTO settings VALUES('cleanup_plan',?)", (state['plan_id'],))
            else:
                db.execute('DELETE FROM legacy_cleanup')
            return state

    def preview(self, photo_id, small):
        with self.connect() as db:
            photo = db.execute('''SELECT p.*,m.source FROM photos p JOIN members m USING(id)
                WHERE id=? AND m.source<>'@managed' AND (p.copied<>0 OR p.sha IS NOT NULL) LIMIT 1''', (photo_id,)).fetchone()
            if not photo:
                abort(404)
            path = self.stored_path(photo) if photo['deleted'] else self.verify(photo, check_hash=False)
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

    if store.db.is_file():
        try:
            with library.writing(), store.connect() as db:
                similar_runs.interrupt_unfinished(db)
        except (ValueError, OSError, sqlite3.Error) as exc:
            app.logger.warning('유사 사진 검색 기록 복구 보류 · %s', exc)

    def start_scan(ids, limit, auto_continue, scope, job_id=None):
        job_id = job_id or uuid.uuid4().hex
        options = dict(source_ids=ids, limit=limit, scope=scope) if auto_continue else None
        scan_options = {'expected_scope': scope} if auto_continue else {}
        scanner = SimilarPhotos(library, app.config.get('PHOTO_BROWSER_VERSION'), job_id)
        return launch(lambda progress, stopped: scanner.scan(ids, limit, progress, stopped, auto_continue,
                                                              **scan_options),
                      'similar_scan', job_id=job_id, similar_resume=options, archive_scope=scope)

    def recover_scan(job, legacy_running):
        options = job.get('similar_resume')
        prior = None
        if store.db.is_file():
            with store.connect() as db:
                prior = db.execute('SELECT status,scope,settings FROM scan_runs WHERE job_id=? '
                                   'ORDER BY run_id DESC LIMIT 1', (job['job_id'],)).fetchone()
        # A crash can happen after SQLite commits the terminal result but before
        # the worker saves its job JSON. Respect the committed result.
        if prior and prior['status'] in {'completed', 'failed'}:
            return
        if options is None and legacy_running and prior and prior['status'] == 'interrupted':
            settings = json.loads(prior['settings'])
            if settings.get('auto_continue') is True:
                options = dict(source_ids=[source['source_id'] for source in settings['sources']],
                               limit=settings['limit'], scope=prior['scope'])
        if options is None:
            return
        ids, limit, scope = options['source_ids'], options['limit'], options['scope']
        if type(limit) is not int or not 1 <= limit <= 50000 or store.selection(ids)[1] != scope:
            raise ValueError('기존 유사 사진 검사와 소스 경로 또는 검사 범위가 달라졌습니다.')
        with app.app_context():
            start_scan(ids, limit, True, scope, job_id=job['job_id'])

    @app.get('/api/similar/runs')
    def similar_history():
        ids = request.args.getlist('source')
        scope = store.selection(ids)[1] if ids else None
        before = int(request.args['before']) if 'before' in request.args else None
        after = int(request.args['after']) if 'after' in request.args else None
        with store.connect() as db:
            db.execute('BEGIN')
            return jsonify(similar_runs.history(db, scope, before, after, int(request.args.get('limit', 10))))

    @app.get('/api/similar')
    def similar_page():
        offset = max(0, int(request.args.get('offset', 0)))
        kind = request.args.get('kind', 'all')
        if kind not in {'all', 'exact', 'near'}:
            raise ValueError('비교 결과 유형이 올바르지 않습니다.')
        return jsonify(store.page(request.args.getlist('source'), offset, request.args.get('history') == '1', kind))

    @app.get('/api/similar/duplicate-paths.txt')
    def similar_duplicate_paths():
        try:
            paths = store.duplicate_paths(request.args.getlist('source'))
        except sqlite3.Error as exc:
            app.logger.warning('중복 경로 내보내기 실패 · %s', exc)
            abort(503, description='유사 사진 DB를 읽을 수 없습니다.')
        if not paths:
            abort(404, description='선택한 소스 조합에 저장된 동일 사진 경로가 없습니다.')
        if any('\n' in path or '\r' in path for path in paths):
            raise ValueError('줄바꿈 문자가 포함된 경로는 한 줄에 한 경로 형식으로 내보낼 수 없습니다.')
        response = send_file(io.BytesIO(('\n'.join(paths) + '\n').encode('utf-8')),
                             mimetype='text/plain', as_attachment=True, download_name='duplicate-paths.txt')
        response.cache_control.no_store = True
        return response

    @app.post('/api/similar/scan')
    def similar_scan():
        data = body()
        ids, limit = data.get('source_ids'), data.get('limit', 50000)
        selected, scope = store.selection(ids)
        if type(limit) is not int or not 1 <= limit <= 50000:
            raise ValueError('한 번에 1~50,000장을 지정하세요.')
        auto_continue = data.get('auto_continue', False)
        if not isinstance(auto_continue, bool):
            raise ValueError('자동 이어서 검사 설정을 확인하세요.')
        return start_scan([source['source_id'] for source in selected], limit, auto_continue, scope)

    @app.get('/api/similar/<photo_id>/file')
    def similar_file(photo_id):
        return store.preview(photo_id, request.args.get('thumb') == '1')

    @app.post('/api/similar/remove')
    def similar_remove():
        return jsonify(store.remove(body()))

    @app.get('/api/similar/selection')
    def similar_selection():
        return jsonify(items=store.suggestions(request.args.getlist('source'), request.args.get('history') == '1'))

    @app.post('/api/similar/cleanup')
    def similar_cleanup():
        data = body()
        action, plan_id = data.get('action'), data.get('plan_id')
        if action == 'preview':
            plan_id = None
        elif action != 'apply' or not isinstance(plan_id, str) or not plan_id:
            raise ValueError('기존 복사본 정리 미리보기를 먼저 실행하세요.')
        return launch(lambda progress, stopped: store.cleanup(plan_id, progress, stopped), 'similar_cleanup')

    @app.post('/api/similar/batch')
    def similar_batch():
        return launch(*store.prepare_batch(body()))

    return recover_scan
