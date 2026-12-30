"""Offline CLI operations; never instantiate the new store on legacy backup/restore."""
import fcntl
import json
import os
import shutil
import sqlite3
import tempfile
import uuid
import zipfile
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import memory_backups as backups, memory_layout as layout, memory_startup
from .memory import ExplicitMemoryStore


@contextmanager
def offline(source):
    source = Path(source).resolve()
    source.parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        # Outside the directory exchanged during an old-format restore.
        guard = stack.enter_context((source.parent.parent / ('.'+source.parent.name+'.legacy-cli.lock')).open('a+b'))
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stack.enter_context(layout.storage_lock(source, exclusive=True))
        lock = stack.enter_context(source.with_name(source.name+'.lock').open('a+b'))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        paths, photos, _ = layout.legacy_paths(source)
        if photos.exists():
            for _ in backups._files(photos):
                pass
            photo_lock = stack.enter_context((photos/'.lock').open('a+b'))
            fcntl.flock(photo_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for path in paths:
            if path.is_symlink() or not path.is_file():
                raise ValueError('구형 DB 경로가 올바르지 않습니다.')
            if path.stat().st_size:
                db = stack.enter_context(closing(sqlite3.connect(path, timeout=0)))
                db.execute('BEGIN IMMEDIATE')
        yield source


def capture(source, folder):
    paths, photos, limits = layout.legacy_paths(source)
    if not paths or source not in paths:
        raise ValueError('구형 원본 DB를 찾을 수 없습니다. --source에 실제 SQLite 파일을 지정하세요.')
    for path in paths:
        memory_startup.inspect_db(path, {'memory_documents','explicit_memories'} if path==source else {'memory_documents'})
        target = folder/path.name
        if path.stat().st_size:
            with closing(sqlite3.connect(path)) as src, closing(sqlite3.connect(target)) as dest:
                src.backup(dest)
        else:
            target.touch()
    if photos.exists():
        if any(p.name.endswith('.active') for p in backups._files(photos)):
            raise ValueError('사진 OCR을 종료한 뒤 다시 시도하세요.')
        shutil.copytree(photos, folder/photos.name, ignore=shutil.ignore_patterns('*.lock','*.tmp'))
    if limits.exists():
        if limits.is_symlink() or not limits.is_file():
            raise ValueError('구형 한도 설정 경로가 올바르지 않습니다.')
        shutil.copy2(limits,folder/limits.name)
    checksum, size = backups._digest(folder)
    (folder/'legacy-backup.json').write_text(json.dumps({
        'version':1,'source_name':source.name,'created':datetime.now(timezone.utc).isoformat(),
        'checksum':checksum,'size':size},ensure_ascii=False),encoding='utf-8')


def write_legacy_zip(source, output):
    output = Path(output).resolve()
    _, photos, _ = layout.legacy_paths(source)
    if output.is_relative_to(photos) or output.is_relative_to(layout.root_for(source)):
        raise ValueError('백업 ZIP은 사진 또는 새 기억 저장소 밖에 저장하세요.')
    if output.exists():
        raise ValueError('출력 ZIP이 이미 있습니다. 다른 파일명을 지정하세요.')
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent,prefix='.legacy-backup-') as temporary:
        temporary = Path(temporary)
        folder = temporary/(layout.root_for(source).name+'.backup-'+uuid.uuid4().hex)
        folder.mkdir(mode=0o700)
        capture(source,folder)
        preview = backups.preview_selected(source,folder)
        archive = temporary/'archive.zip'
        with zipfile.ZipFile(archive,'w',strict_timestamps=False) as dest:
            for entry in folder.rglob('*'):
                dest.write(entry,entry.relative_to(temporary))
        if archive.stat().st_size > backups.MAX_UPLOAD_BYTES:
            raise ValueError('생성된 ZIP이 복원 지원 한도인 2 GiB를 초과합니다.')
        os.chmod(archive,0o600)
        # Same-filesystem hard link publishes without overwriting another backup.
        os.link(archive,output)
    return {'backup':str(output),'legacy_files_only':True,
            'current_layout_exists':layout.root_for(source).exists(),**preview}


def backup_legacy(source, output):
    with offline(source) as source:
        return write_legacy_zip(source,output)


def restore_legacy(archive, source):
    source = Path(source).resolve()
    destination = source.parent
    if destination == destination.parent:
        raise ValueError('루트 디렉터리에는 복원할 수 없습니다.')
    with offline(source):
        if layout.root_for(source).exists():
            raise ValueError('새 규격 저장소가 있습니다. 구형 복원은 별도의 구형 데이터 전용 디렉터리에 실행하세요.')
        paths, photos, limits = layout.legacy_paths(source)
        allowed = {path.name for path in paths} | {photos.name,limits.name,source.name+'.lock',
            source.name+'-wal',source.name+'-shm',layout.root_for(source).name+'.maintenance.lock'}
        if any(path.name not in allowed or path.is_symlink() for path in destination.iterdir()):
            raise ValueError('대상은 구형 DB 전용 디렉터리여야 합니다. 다른 파일은 이동·삭제하지 않습니다.')
        with backups.uploaded_archive(source,archive) as (selected,_):
            if (selected/'snapshot.json').exists():
                raise ValueError('새 규격 백업은 구형 규격 그대로 복원할 수 없습니다.')
            backups.verify_legacy(selected,source)
            preview = backups.preview_selected(source,selected)
            with tempfile.TemporaryDirectory(dir=destination.parent,prefix='.legacy-restore-') as temporary:
                staged = Path(temporary)/'data'
                staged.mkdir(mode=0o700)
                old, saved_photos, saved_limits = layout.legacy_paths(selected/source.name)
                for path in old:
                    shutil.copy2(path,staged/path.name)
                if saved_photos.exists():
                    shutil.copytree(saved_photos,staged/saved_photos.name)
                if saved_limits.exists():
                    shutil.copy2(saved_limits,staged/saved_limits.name)
                auto = None
                if paths:
                    auto = write_legacy_zip(source,destination.parent/(destination.name+'.before-restore-'+uuid.uuid4().hex+'.zip'))
                backups._exchange(destination,staged)
            return {'restored':str(source),'format':'legacy','automatic_backup':auto,**preview}


def migrate_backup(archive, source):
    source = Path(source).resolve()
    # Validate the old archive before creating or migrating anything at destination.
    source.parent.mkdir(parents=True,exist_ok=True)
    with backups.uploaded_archive(source,archive) as (selected,digest):
        if (selected/'snapshot.json').exists():
            raise ValueError('구형 백업 ZIP을 지정하세요. 새 규격 ZIP은 웹 복원을 사용하세요.')
        backups.preview_selected(source,selected)
    # The caller must stop all router/old server writers before this CLI runs.
    with memory_startup.router_lock(source,source.parent/'.legacy-cli.pid'):
        ExplicitMemoryStore(source,startup_check=True)
        automatic = backups.restore_uploaded(source,archive,expected_digest=digest)
    return {'restored':str(layout.root_for(source)),'format':'current','automatic_backup':automatic}
