"""Physical category catalog and one-time conversion of the flat memory store."""
import fcntl
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import unicodedata
import uuid
from contextlib import closing, contextmanager, ExitStack
from pathlib import Path

from . import memory_versions

# Python 3.8 exposes numeric backup statuses without their symbolic constants.
BACKUP_LOCKED = (getattr(sqlite3, 'SQLITE_BUSY', 5), getattr(sqlite3, 'SQLITE_LOCKED', 6))

RESERVED = {'default', 'settings.json', 'index.sqlite3', 'images', 'ocr', 'metadata',
            'memory.sqlite3', 'limits.json', 'deletions.json'}


def root_for(source):
    source = Path(source).resolve()
    return source.parent / ('memory' if source.name in ('explicit_memory.sqlite3', 'memory.sqlite3')
                            else source.name + '.memory')


@contextmanager
def storage_lock(source, *, exclusive=False):
    # The lock must live outside the directory swapped during restore.
    root = root_for(source)
    with root.with_name(root.name+'.maintenance.lock').open('a+b') as lock:
        try:
            fcntl.flock(lock, (fcntl.LOCK_EX | fcntl.LOCK_NB) if exclusive else fcntl.LOCK_SH)
        except BlockingIOError:
            raise ValueError('기억 저장소가 사용 중입니다. 잠시 후 다시 시도하세요.') from None
        yield


def owner_dir(owner):
    return hashlib.sha256(owner.encode()).hexdigest()


def directory(root, parts):
    if not parts:
        if (root/'default').is_symlink():
            raise ValueError('잘못된 기본 분류 경로입니다.')
        return root / 'default'
    if not isinstance(parts, list) or len(parts) > 2:
        raise ValueError('분류는 두 단계까지 지원합니다.')
    target = root
    for part in parts:
        if not isinstance(part, str) or not part or len(part)>64 or re.search(r'[\s/\\\x00-\x1f]', part) or part in ('.','..'):
            raise ValueError('잘못된 분류 이름입니다.')
        name = unicodedata.normalize('NFC', part)
        if name.casefold() in RESERVED or name.startswith(('.', '~')) or name.casefold().startswith(('memory.', 'index.sqlite3-')):
            name = '~' + hashlib.sha256(part.encode()).hexdigest()
        target /= name
        if target.is_symlink():
            raise ValueError('분류 경로에 심볼릭 링크를 사용할 수 없습니다.')
    return target


def register(root, parts):
    folder = directory(root, parts)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if (folder/'memory.sqlite3').is_symlink():
        raise ValueError('잘못된 기억 DB 경로입니다.')
    for kind in ('images', 'ocr', 'metadata'):
        path = folder / kind
        if path.is_symlink():
            raise ValueError('잘못된 기억 저장 경로입니다.')
        path.mkdir(exist_ok=True, mode=0o700)
    with closing(sqlite3.connect(root/'index.sqlite3')) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS categories (category TEXT PRIMARY KEY, directory TEXT UNIQUE NOT NULL)')
        label = '/'.join(parts or [])
        relative = folder.relative_to(root).as_posix()
        # Case-insensitive filesystems may resolve differently spelled labels
        # to one database. Reject aliases rather than reading a shard twice.
        for other, name in db.execute('SELECT category,directory FROM categories'):
            if other != label and name.casefold() == relative.casefold() and folder.samefile(root/name):
                raise ValueError('동일한 분류 디렉터리가 이미 있습니다.')
        db.execute('INSERT OR IGNORE INTO categories VALUES (?,?)', (label, relative))
        if db.execute('SELECT category FROM categories WHERE directory=?', (relative,)).fetchone() != (label,):
            raise ValueError('동일한 분류 디렉터리가 이미 있습니다.')
    return folder


def category_names(root):
    with closing(sqlite3.connect(root/'index.sqlite3')) as db:
        rows = db.execute('SELECT category FROM categories ORDER BY category').fetchall()
    return [label for label, in rows]


def folders(root):
    return [directory(root, label.split('/') if label else []) for label in category_names(root)]


def asset(image, kind):
    return image.parents[2] / kind / image.parent.name / image.name


def copy_photos(store, photos):
    if not photos.exists():
        return
    targets = {}
    for owner, _, doc in store._documents('memory'):
        meta = doc['metadata']
        if meta.get('kind') == 'photo_ocr':
            targets[owner_dir(owner),meta['image_id']] = directory(store.root, meta.get('category_path'))
    for path in photos.glob('*/*'):
        if not path.is_file() or not re.fullmatch('[a-f0-9]{64}', path.parent.name):
            continue
        ident = '.'.join(path.name.split('.')[:2])
        folder = targets.get((path.parent.name,ident), store.root/'default')
        kind = 'ocr' if path.suffix == '.txt' else 'metadata' if path.name.endswith('.meta.json') else 'images'
        target = folder / kind / path.parent.name / path.name
        target.parent.mkdir(exist_ok=True, mode=0o700)
        shutil.copy2(path, target)
    for name in ('limits.json','deletions.json'):
        if (photos/name).exists():
            shutil.copy2(photos/name,store.root/name)


def legacy_paths(source):
    pattern = re.compile(re.escape(source.stem) + r'(?:\.category-[a-f0-9]{64})?(?:\.part-\d{6,})?' + re.escape(source.suffix))
    old = sorted(p for p in source.parent.iterdir() if pattern.fullmatch(p.name)) if source.parent.exists() else []
    photos = source.with_name(source.stem+'_photos')
    limits = source.with_name(source.name+'.limits.json')
    return old, photos, limits


def source_snapshot(source):
    paths, photos, limits = legacy_paths(source)
    result = {}
    for path in paths:
        # Hash logical rows so a WAL checkpoint or a touch is not a new write.
        digest = hashlib.sha256()
        if path.stat().st_size:
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=2)) as db:
                db.execute('BEGIN')
                tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                for table in ('explicit_memories', 'memory_deletion_requests', 'memory_documents', 'business_cards'):
                    if table in tables:
                        digest.update(table.encode())
                        for row in db.execute(f'SELECT * FROM {table} ORDER BY rowid'):
                            for value in row:
                                data = value if isinstance(value, bytes) else repr(value).encode()
                                digest.update(len(data).to_bytes(8,'big'))
                                digest.update(data)
        result[path.name] = digest.hexdigest()
    files = [limits]
    if photos.is_dir():
        files.extend(p for p in photos.rglob('*') if p.name != '.lock')
    for path in files:
        if path.is_file():
            stat = path.stat()
            result[str(path.relative_to(source.parent))] = [stat.st_size, stat.st_mtime_ns]
    return result


def check_capacity(source, old, photos, limits):
    total = sum(p.stat().st_size for p in old)
    for path in old:
        wal = path.with_name(path.name+'-wal')
        if wal.exists():
            total += wal.stat().st_size
    if photos.exists():
        total += sum(p.stat().st_size for p in photos.rglob('*') if p.is_file())
    if limits.exists():
        total += limits.stat().st_size
    required = 2 * total + 16 * 1024**2
    parent = source.parent
    while not parent.exists():
        parent = parent.parent
    free = shutil.disk_usage(parent).free
    if free < required:
        raise ValueError(f'기억 DB 이전 공간 부족: 필요 {required:,} B, 여유 {free:,} B')
    return required


def _file_digest(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024**2), b''):
            digest.update(block)
    return digest.digest()


def progress(message):
    print('[기억 DB] '+message, flush=True)


def backup_before_migration(root, old, photos, limits):
    try:
        return _backup_before_migration(root, old, photos, limits)
    except Exception as exc:
        progress(f'구형 백업 실패 · 이전 시작 안 함 · {exc}')
        raise


def _backup_before_migration(root, old, photos, limits):
    originals = old + [path for path in (photos, limits) if path.exists()]
    originals += [path.with_name(path.name+ext) for path in old for ext in ('-wal','-shm','-journal')
                  if path.with_name(path.name+ext).exists()]
    if not originals:
        progress('구형 백업 대상 없음 · 신규 저장소 생성')
        return None, None
    backup = root.with_name(root.name+'.backup-'+uuid.uuid4().hex)
    progress(f'구형 백업 시작 · 경로={backup} · 대상 {len(originals)}개')
    entry = memory_versions.entry_data('migration', backup.name)
    # Publish only a complete, checked backup. No migration stage exists yet.
    with tempfile.TemporaryDirectory(dir=root.parent, prefix='.pre-migration-backup-') as temporary:
        staged = Path(temporary)/'backup'
        staged.mkdir(mode=0o700)
        for index, path in enumerate(originals, 1):
            progress(f'백업 복사·대조 [{index}/{len(originals)}] · {path}')
            files = [path] if not path.is_dir() else [path, *path.rglob('*')]
            if any(p.is_symlink() or not (p.is_file() or p.is_dir()) for p in files):
                raise ValueError('구형 백업에 링크 또는 특수 파일을 포함할 수 없습니다.')
            if path.is_dir():
                shutil.copytree(path,staged/path.name)
            else:
                shutil.copy2(path,staged/path.name)
            for original in files:
                if original.is_file():
                    relative = original.relative_to(path.parent)
                    if _file_digest(original) != _file_digest(staged/relative):
                        raise ValueError('구형 DB 백업 사본 검증에 실패했습니다. 이전을 시작하지 않습니다.')
        memory_versions.write_backup_info(staged, entry)
        progress(f'백업 파일 대조 완료 · 디스크 반영 중 · {backup}')
        for path in staged.rglob('*'):
            if os.name == 'posix' and path.is_file():
                with path.open('rb') as stream:
                    os.fsync(stream.fileno())
        if os.name == 'posix':
            directories = sorted((path for path in staged.rglob('*') if path.is_dir()),
                                 key=lambda path: len(path.parts), reverse=True)
            for directory_path in [*directories, staged]:
                descriptor = os.open(directory_path, os.O_RDONLY)
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
        staged.rename(backup)
        if os.name == 'posix':
            for directory_path in (backup, root.parent):
                descriptor = os.open(directory_path, os.O_RDONLY)
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
    progress(f'구형 백업 완료 · 경로={backup}')
    return backup, entry


@contextmanager
def prepare(store, source):
    root = root_for(source)
    source.parent.mkdir(parents=True, exist_ok=True)
    if root.is_symlink():
        raise ValueError('잘못된 기억 저장 위치입니다.')
    with ExitStack() as guards, source.with_name(source.name+'.lock').open('a+b') as lock:
        if getattr(store, 'startup_check', False):
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('기존 기억 저장소 사용 중입니다. 구형 서버 종료 후 다시 실행하세요.') from None
        else:
            fcntl.flock(lock, fcntl.LOCK_EX)
        store.root = root
        store.path = root/'default/memory.sqlite3'
        if root.exists():
            if (not (root/'index.sqlite3').is_file() or not store.path.is_file()
                    or not (root/'settings.json').is_file() or (root/'default').is_symlink()):
                raise ValueError(f'기억 저장소 구조를 확인하세요: {root}')
            yield
            return
        old, photos, limits = legacy_paths(source)
        check_capacity(source, old, photos, limits)
        if photos.exists():
            photo_lock = guards.enter_context((photos/'.lock').open('a+b'))
            try:
                fcntl.flock(photo_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('기존 사진 저장소 사용 중입니다. 구형 서버 종료 후 다시 실행하세요.') from None
        # Legacy SQL writers may not know about the router's file lock.
        for path in old:
            if path.stat().st_size:
                writer = guards.enter_context(closing(sqlite3.connect(path, timeout=0)))
                try:
                    writer.execute('BEGIN IMMEDIATE')
                except sqlite3.OperationalError as exc:
                    raise ValueError(f'기존 DB 쓰기 잠금 확보 실패: {path} ({exc})') from exc
        snapshot = source_snapshot(source)
        backup, backup_entry = backup_before_migration(root, old, photos, limits)
        if snapshot != source_snapshot(source):
            raise ValueError('백업 도중 구형 데이터가 변경되어 이전을 시작하지 않습니다.')
        stage = Path(tempfile.mkdtemp(dir=root.parent, prefix='.'+root.name+'-'))
        progress(f'임시 DB 이전 시작 · 경로={stage} · 원본 DB {len(old)}개')
        try:
            store.root = stage
            store.path = register(stage, [])/'memory.sqlite3'
            (stage/'settings.json').write_text('{"categories": {}}')
            if limits.exists():
                shutil.copy2(limits,store.path.with_name('memory.sqlite3.limits.json'))
            # Preserve shard numbers and business_cards tables for already
            # categorized files. Resolve their old hash from the stored payload.
            groups = {}
            for index, path in enumerate(old, 1):
                progress(f'구형 DB 사본 이전 [{index}/{len(old)}] · {path.name}')
                suffix = path.stem[len(source.stem):] + '.sqlite3'
                group = re.match(r'\.category-[a-f0-9]{64}',suffix)
                if group:
                    tempdir = stage/group[0]
                    tempdir.mkdir(exist_ok=True)
                    dest = tempdir/('memory'+suffix[group.end():])
                    groups.setdefault(group[0], []).append(dest)
                else:
                    dest = store.path.with_name('memory'+suffix)
                if path.stat().st_size:
                    with closing(sqlite3.connect(path)) as src, closing(sqlite3.connect(dest)) as db:
                        def sqlite_progress(status, remaining, total):
                            if status in BACKUP_LOCKED:
                                raise ValueError(f'기존 DB를 사용 중입니다: {path}')
                        src.backup(db, progress=sqlite_progress)
                        if db.execute('PRAGMA integrity_check').fetchone() != ('ok',):
                            raise ValueError(f'기억 DB 무결성 검사 실패: {path}')
                        db.execute('PRAGMA user_version=0')
                else:
                    dest.touch()
            for group, paths in groups.items():
                docs = store._documents('memory', paths=paths, strict=True)
                if not docs:
                    # Empty categories have no recoverable label. Keep the
                    # original placeholders in the backup.
                    if any(p.stat().st_size for p in paths):
                        raise ValueError('분류가 없는 기존 기억 DB입니다.')
                    shutil.rmtree(stage/group)
                    continue
                parts = docs[0][2]['metadata'].get('category_path')
                if not parts or any(doc['metadata'].get('category_path') != parts for _,_,doc in docs):
                    raise ValueError('기존 분류 DB의 분류 정보가 일치하지 않습니다.')
                folder = register(stage,parts)
                for path in paths:
                    if (folder/path.name).exists():
                        raise ValueError('기존 분류 DB의 파일 이름이 중복됩니다.')
                    path.rename(folder/path.name)
                (stage/group).rmdir()
            progress('기억 문서·분류 구조 변환 중')
            yield
            progress('이전 문서 무결성 검사 중')
            store._documents('memory', strict=True)
            store._documents('request', strict=True)
            progress('사진·OCR·메타데이터 이전 중')
            copy_photos(store, photos)
            progress('이전 DB SQLite 무결성 검사 중')
            for path in store.files():
                if path.stat().st_size:
                    with closing(sqlite3.connect(path)) as db:
                        if db.execute('PRAGMA integrity_check').fetchone() != ('ok',):
                            raise ValueError('이전한 기억 DB 무결성 검사 실패')
            if snapshot != source_snapshot(source):
                raise ValueError('이전 도중 구형 데이터가 변경되어 전환을 중단했습니다.')
            version = memory_versions.record(stage, 'migration' if backup else 'create',
                                             backup.name if backup else None, entry=backup_entry)
            (stage/'migration.json').write_text(json.dumps({
                'version': memory_versions.LAYOUT_VERSION, 'legacy': snapshot, 'backup': backup.name if backup else None,
            }, ensure_ascii=False))
            progress(f'이전 검증 완료 · 새 저장소 확정 중 · {root}')
            stage.rename(root)
            store.root = root
            store.path = root/'default/memory.sqlite3'
            progress(f'DB 이전 완료 · 저장소={root} · 원본 백업={backup or "대상 없음"}')
        except Exception as exc:
            progress(f'DB 이전 실패 · 원본 유지 · 완료된 백업={backup or "대상 없음"} · {exc}')
            raise
        finally:
            if stage.exists():
                shutil.rmtree(stage)
