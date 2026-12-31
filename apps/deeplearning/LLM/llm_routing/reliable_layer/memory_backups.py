"""Verified, whole-store snapshots and same-filesystem atomic restore."""
import ctypes
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
import uuid
import zipfile
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from . import memory_layout as layout, memory_startup, memory_versions
from .memory import ExplicitMemoryStore

MAX_UPLOAD_BYTES = 2 * 1024**3
MAX_EXPANDED_BYTES = 20 * 1024**3
MAX_ARCHIVE_ENTRIES = 100000


def _exchange(current, staged):
    """Keep a valid live directory even if the process dies at cutover."""
    libc = ctypes.CDLL(None, use_errno=True)
    a, b = os.fsencode(current), os.fsencode(staged)
    if sys.platform.startswith('linux') and hasattr(libc, 'renameat2'):
        status = libc.renameat2(-100, a, -100, b, 2)  # AT_FDCWD, RENAME_EXCHANGE
    elif sys.platform == 'darwin' and hasattr(libc, 'renamex_np'):
        status = libc.renamex_np(a, b, 2)  # RENAME_SWAP
    else:
        raise ValueError('이 시스템은 안전한 디렉터리 교체를 지원하지 않습니다.')
    if status:
        raise OSError(ctypes.get_errno(), '저장소 교체 실패. 현재 기억을 유지합니다.')


def _files(folder):
    for path in folder.rglob('*'):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError('백업에 허용되지 않는 파일이 있습니다.')
        if path.is_file():
            yield path


def _digest(folder, exclude=()):
    digest = hashlib.sha256()
    size = 0
    for path in sorted(_files(folder)):
        if path.relative_to(folder).as_posix() in exclude:
            continue
        file_hash = hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1024*1024), b''):
                file_hash.update(block)
                size += len(block)
        digest.update(os.fsencode(path.relative_to(folder))+b'\0'+file_hash.digest())
    return digest.hexdigest(), size


def _info(path, root):
    if not path.is_dir() or path.is_symlink() or not re.fullmatch(re.escape(root.name)+r'\.backup-[0-9a-f]{32}',path.name):
        raise ValueError('잘못된 백업 경로입니다.')
    manifest = path/'snapshot.json'
    if manifest.is_symlink():
        raise ValueError('잘못된 백업 정보입니다.')
    if manifest.exists():
        info = json.loads(manifest.read_text())
        if info['kind'] not in ('manual','automatic') or info['version'] != 1:
            raise ValueError('지원하지 않는 백업 형식입니다.')
        return dict(id=path.name, path=str(path), kind=info['kind'], created=info['created'],
                    size=info['size'], commit=info['commit'], checksum=info['checksum'],
                    routing_files=info.get('routing_files',{}),
                    server_list_included=bool(info.get('routing_files')),
                    server_count=info.get('server_count',0))
    return dict(id=path.name, path=str(path), kind='migration', size=None, commit=None,
                created=datetime.fromtimestamp(path.stat().st_mtime,timezone.utc).isoformat())


def listing(source):
    root = layout.root_for(source)
    rows = []
    for path in root.parent.glob(root.name+'.backup-*'):
        try:
            row = _info(path,root)
            if row['kind']=='migration':
                if not layout.legacy_paths(path/Path(source).name)[0]:
                    continue
                sidecar = path/'migration-code.json'
                if sidecar.is_file() and not sidecar.is_symlink():
                    code = json.loads(sidecar.read_text())
                    row.update(created=code['recorded_at'],commit=code['commit_hash'])
            rows.append(row)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(rows, key=lambda r:r['created'], reverse=True)


def _validate(source):
    root = layout.root_for(source)
    if not (root/'index.sqlite3').is_file():
        raise ValueError('백업에 인덱스가 없습니다.')
    memory_startup.check(source)
    for folder in layout.folders(root):
        for name in ('images','ocr','metadata'):
            if not (folder/name).is_dir():
                raise ValueError('백업에 분류별 저장 폴더가 없습니다.')


def _save_routing_files(folder, config_path):
    if config_path is None:
        return {}, 0
    config = Path(config_path)
    if not config.exists():
        raise ValueError('LLM 서버 목록 설정 파일이 없어 함께 백업할 수 없습니다.')
    records = {}
    count = 0
    for path, name in ((config,'llm_targets.json'),(config.with_suffix('.priorities.json'),'llm_targets.priorities.json')):
        if not path.exists():
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError('LLM 서버 설정 파일 경로를 확인하세요.')
        content = path.read_bytes()
        value = json.loads(content)
        if not isinstance(value,dict) or (name=='llm_targets.json' and
                (not isinstance(value.get('targets'),list) or not all(isinstance(row,dict) for row in value['targets']))):
            raise ValueError('LLM 서버 목록 설정 형식이 올바르지 않습니다.')
        directory = folder/'routing'
        directory.mkdir(exist_ok=True,mode=0o700)
        target = directory/name
        target.write_bytes(content)
        os.chmod(target,0o600)
        records[name] = {'size':len(content),'checksum':hashlib.sha256(content).hexdigest()}
        if name=='llm_targets.json':
            count = len(value['targets'])
    return records, count


def _routing_summary(folder, info):
    records = info.get('routing_files') or {}
    if not records:
        return {'server_list_included':False,'server_count':0}
    if not isinstance(records,dict) or 'llm_targets.json' not in records or set(records)-{'llm_targets.json','llm_targets.priorities.json'}:
        raise ValueError('백업 서버 목록 정보가 올바르지 않습니다.')
    if (folder/'routing').is_symlink():
        raise ValueError('백업 서버 설정 폴더 경로를 확인하세요.')
    count = 0
    for name, metadata in records.items():
        if not isinstance(metadata,dict) or not {'size','checksum'} <= metadata.keys():
            raise ValueError('백업 서버 설정 무결성 정보가 올바르지 않습니다.')
        path = folder/'routing'/name
        if path.is_symlink() or not path.is_file():
            raise ValueError('백업에 LLM 서버 설정 파일이 없습니다.')
        content = path.read_bytes()
        if len(content)!=metadata['size'] or hashlib.sha256(content).hexdigest()!=metadata['checksum']:
            raise ValueError('백업의 LLM 서버 설정 파일 무결성 검사에 실패했습니다.')
        value = json.loads(content)
        if not isinstance(value,dict):
            raise ValueError('백업의 LLM 서버 설정 형식이 올바르지 않습니다.')
        if name=='llm_targets.json':
            if not isinstance(value.get('targets'),list) or not all(isinstance(row,dict) for row in value['targets']):
                raise ValueError('백업의 LLM 서버 목록 형식이 올바르지 않습니다.')
            count = len(value['targets'])
    return {'server_list_included':True,'server_count':count,
            'priorities_included':'llm_targets.priorities.json' in records}


def restore_uploaded_settings(source, archive_path, *, config_path, expected_digest, servers=False, priorities=False):
    """Restore selected routing files only, retaining a whole-store rollback snapshot."""
    if type(servers) is not bool or type(priorities) is not bool or not (servers or priorities):
        raise ValueError('복원할 서버 목록 또는 모델 우선순위를 선택하세요.')
    config = Path(config_path)
    with uploaded_archive(source,archive_path,expected_digest=expected_digest) as (selected, _):
        summary = _routing_summary(selected,_info(selected,layout.root_for(source)))
        if not summary['server_list_included'] or (priorities and not summary.get('priorities_included')):
            raise ValueError('선택한 설정이 백업 ZIP에 없습니다.')
        chosen = []
        if servers:
            chosen.append((config,selected/'routing/llm_targets.json'))
        if priorities:
            chosen.append((config.with_suffix('.priorities.json'),selected/'routing/llm_targets.priorities.json'))
        with layout.storage_lock(source,exclusive=True):
            for target, _ in chosen:
                if target.is_symlink() or (target.exists() and not target.is_file()):
                    raise ValueError('현재 서버 설정 파일 경로를 확인하세요.')
            automatic = _snapshot(Path(source),'automatic',config)
            original = {target:target.read_bytes() if target.exists() else None for target,_ in chosen}
            def replace(target, content):
                with tempfile.NamedTemporaryFile(dir=target.parent,prefix='.routing-restore-',delete=False) as staged:
                    path = Path(staged.name)
                    try:
                        os.chmod(path,0o600)
                        staged.write(content)
                        staged.flush()
                        os.fsync(staged.fileno())
                    except BaseException:
                        path.unlink(missing_ok=True)
                        raise
                try:
                    os.replace(path,target)
                finally:
                    path.unlink(missing_ok=True)
            changed = []
            try:
                for target, saved in chosen:
                    replace(target,saved.read_bytes())
                    changed.append(target)
            except Exception:
                for target in reversed(changed):
                    if original[target] is None:
                        target.unlink(missing_ok=True)
                    else:
                        replace(target,original[target])
                raise
            return automatic | {'restored_servers':servers,'restored_priorities':priorities}


def _snapshot(source, kind, config_path=None):
    root = layout.root_for(source)
    target = root.with_name(root.name+'.backup-'+uuid.uuid4().hex)
    with tempfile.TemporaryDirectory(dir=root.parent,prefix='.snapshot-') as tmp:
        tmp = Path(tmp)
        dest = tmp/'snapshot'
        dest.mkdir(mode=0o700)
        data = dest/root.name
        # All router writers are excluded, including OCR and quota cleanup.
        for path in _files(root):
            if path.name.endswith('.active') and time.time()-path.stat().st_mtime < 3600:
                raise ValueError('사진 OCR 작업이 끝난 뒤 다시 시도하세요.')
        shutil.copytree(root, data, ignore=shutil.ignore_patterns('*.lock','*.tmp','*.active','*-shm'))
        _validate(dest/source.name)
        checksum,size = _digest(data)
        routing_files, server_count = _save_routing_files(dest,config_path)
        info = dict(version=1,kind=kind,created=datetime.now(timezone.utc).isoformat(),
                    commit=memory_versions.code_version()['commit_hash'],size=size,checksum=checksum,
                    routing_files=routing_files,server_count=server_count)
        (dest/'snapshot.json').write_text(json.dumps(info))
        dest.rename(target)
    return _info(target,root)


def create(source, *, config_path=None):
    source = Path(source).resolve()
    ExplicitMemoryStore(source)
    with layout.storage_lock(source, exclusive=True):
        return _snapshot(source,'manual',config_path)


def _selected_path(source, identifier):
    source = Path(source).resolve()
    root = layout.root_for(source)
    if not isinstance(identifier,str) or not re.fullmatch(re.escape(root.name)+r'\.backup-[0-9a-f]{32}',identifier):
        raise ValueError('목록에서 백업을 선택하세요.')
    return root.parent/identifier


@contextmanager
def download(source, identifier):
    with layout.storage_lock(source):
        folder = _selected_path(source, identifier)
        if not any(row['id'] == identifier for row in listing(source)):
            raise ValueError('백업을 찾을 수 없습니다.')
        entries = list(_files(folder))
        entries.extend(path for path in folder.rglob('*') if path.is_dir())
        # Stream ZIP64 directly to the client, including empty category directories.
        def send(stream):
            with zipfile.ZipFile(stream, 'w', strict_timestamps=False) as archive:
                for path in entries:
                    archive.write(path, path.relative_to(folder.parent))
        yield send


def delete(source, identifier):
    with layout.storage_lock(source, exclusive=True):
        folder = _selected_path(source, identifier)
        row = next((item for item in listing(source) if item['id'] == identifier), None)
        if not row:
            raise ValueError('백업을 찾을 수 없습니다.')
        shutil.rmtree(folder)
        return row


@contextmanager
def uploaded_archive(source, archive_path, *, expected_digest=None):
    """Validate a downloaded ZIP in isolation, then use the normal restore path."""
    source = Path(source).resolve()
    root = layout.root_for(source)
    if Path(archive_path).stat().st_size > MAX_UPLOAD_BYTES:
        raise ValueError('업로드 ZIP은 최대 2 GiB까지 지원합니다.')
    digest = hashlib.sha256()
    with Path(archive_path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024**2), b''):
            digest.update(block)
    archive_digest = digest.hexdigest()
    if expected_digest is not None and archive_digest != expected_digest:
        raise ValueError('미리보기한 ZIP과 파일이 다릅니다. 다시 미리보기를 실행하세요.')
    with tempfile.TemporaryDirectory(dir=root.parent, prefix='.upload-restore-') as tmp:
        tmp = Path(tmp)
        try:
            with zipfile.ZipFile(archive_path) as archive:
                entries = archive.infolist()
                if not entries or len(entries) > MAX_ARCHIVE_ENTRIES:
                    raise ValueError('ZIP 항목 수가 비어 있거나 허용 한도를 초과합니다.')
                seen, top, expanded = set(), set(), 0
                for entry in entries:
                    name = entry.filename.rstrip('/')
                    parts = PurePosixPath(name).parts
                    if (not name or entry.filename.startswith('/') or '\\' in name or ':' in name
                            or any(part in ('', '.', '..') for part in name.split('/'))
                            or name in seen or entry.flag_bits & 1):
                        raise ValueError('ZIP에 중복·암호화 또는 안전하지 않은 경로가 있습니다.')
                    mode = stat.S_IFMT(entry.external_attr >> 16)
                    if mode not in (0, stat.S_IFREG, stat.S_IFDIR) or (mode == stat.S_IFDIR and not entry.is_dir()):
                        raise ValueError('ZIP의 링크·특수 파일은 복원할 수 없습니다.')
                    seen.add(name)
                    top.add(parts[0])
                    expanded += entry.file_size
                    if expanded > MAX_EXPANDED_BYTES:
                        raise ValueError('ZIP 압축 해제 크기가 최대 20 GiB를 초과합니다.')
                if len(top) != 1 or not re.fullmatch(re.escape(root.name)+r'\.backup-[0-9a-f]{32}', next(iter(top))):
                    raise ValueError('기억 관리에서 다운로드한 백업 ZIP을 선택하세요.')
                if expanded * 2 + 64 * 1024**2 > shutil.disk_usage(root.parent).free:
                    raise ValueError('ZIP 검증·복원을 위한 여유 공간이 부족합니다.')
                actual = 0
                for entry in entries:
                    dest = tmp.joinpath(*PurePosixPath(entry.filename).parts)
                    if entry.is_dir():
                        dest.mkdir(parents=True, exist_ok=True, mode=0o700)
                        continue
                    dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    with archive.open(entry) as src, dest.open('xb') as out:
                        os.chmod(dest, 0o600)
                        written = 0
                        for block in iter(lambda: src.read(1024**2), b''):
                            written += len(block)
                            actual += len(block)
                            if written > entry.file_size or actual > MAX_EXPANDED_BYTES:
                                raise ValueError('ZIP 압축 해제 크기가 올바르지 않습니다.')
                            out.write(block)
                selected = tmp / next(iter(top))
                yield selected, archive_digest
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError) as exc:
            raise ValueError('ZIP 파일이 손상되었거나 지원하지 않는 형식입니다.') from exc


def restore_uploaded(source, archive_path, *, preview=False, expected_digest=None, config_path=None):
    with uploaded_archive(source, archive_path, expected_digest=expected_digest) as (selected, digest):
        if preview:
            return preview_selected(source, selected) | {'archive_digest': digest}
        return _restore_from(source, selected, 'uploaded:'+selected.name,config_path=config_path)


def restore(source, identifier, *, config_path=None):
    return _restore_from(source, _selected_path(source, identifier), identifier,config_path=config_path)


def verify_legacy(selected, source):
    manifest = selected/'legacy-backup.json'
    if manifest.exists():
        info = json.loads(manifest.read_text(encoding='utf-8'))
        if (info.get('version') != 1 or info.get('source_name') != source.name
                or _digest(selected, ('legacy-backup.json',)) != (info.get('checksum'), info.get('size'))):
            raise ValueError('구형 백업 무결성 또는 DB 파일명이 일치하지 않습니다.')


def _stage_backup(source, selected, tmp):
    root = layout.root_for(source)
    staged = tmp/root.name
    info = _info(selected,root)
    _routing_summary(selected,info)
    if info['kind']=='migration':
        verify_legacy(selected, source)
        if not layout.legacy_paths(selected/source.name)[0]:
            raise ValueError('구형 백업의 DB 파일이 없습니다.')
        for _ in _files(selected):
            pass
        shutil.copytree(selected,tmp,dirs_exist_ok=True)
        if staged.exists():
            raise ValueError('구형 백업 구조가 올바르지 않습니다.')
        memory_startup.check(tmp/source.name)
        ExplicitMemoryStore(tmp/source.name)
    else:
        data = selected/root.name
        if data.is_symlink() or not data.is_dir():
            raise ValueError('백업 데이터 폴더가 없습니다.')
        for _ in _files(data):
            pass
        shutil.copytree(data,staged)
        if _digest(staged) != (info['checksum'],info['size']):
            raise ValueError('백업 무결성 검사 실패. 현재 기억을 유지합니다.')
    _validate(tmp/source.name)
    return info


def preview_selected(source, selected):
    source = Path(source).resolve()
    root = layout.root_for(source)
    with tempfile.TemporaryDirectory(dir=root.parent, prefix='.backup-preview-') as tmp:
        tmp = Path(tmp)
        info = _stage_backup(source, selected, tmp)
        store = ExplicitMemoryStore(tmp/source.name)
        rows = store.admin_snapshot()['items']
        created = info['created'] if info['kind'] != 'migration' else None
        for name, field in (('legacy-backup.json', 'created'), ('migration-code.json', 'recorded_at')):
            if info['kind'] == 'migration' and (selected/name).is_file():
                created = json.loads((selected/name).read_text(encoding='utf-8')).get(field)
                if created:
                    break
        return {'created': created, 'kind': info['kind'], 'memory_count': len(rows),
                **_routing_summary(selected,info),
                'owner_count': len({row['user_id'] for row in rows}),
                'photo_count': sum(row['metadata'].get('kind') == 'photo_ocr' for row in rows)}


def _restore_from(source, selected, identifier, *, config_path=None):
    source = Path(source).resolve()
    root = layout.root_for(source)
    with layout.storage_lock(source,exclusive=True), tempfile.TemporaryDirectory(
            dir=root.parent,prefix='.restore-',ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        _stage_backup(source, selected, tmp)
        staged = tmp/root.name
        # Preserve the live migration baseline and history across time travel.
        marker = root/'migration.json'
        if marker.exists():
            shutil.copy2(marker,staged/'migration.json')
        else:
            (staged/'migration.json').unlink(missing_ok=True)
        automatic = _snapshot(source,'automatic',config_path)
        history = memory_versions.history(root)
        memory_versions.record(staged,'restore',identifier)
        if history:
            with closing(sqlite3.connect(staged/'index.sqlite3')) as db, db:
                db.execute('DELETE FROM db_code_history')
                db.executemany('''INSERT INTO db_code_history
                    (id,recorded_at,event,layout_version,commit_hash,committed_at,git_url,dirty,backup)
                    VALUES (:id,:recorded_at,:event,:layout_version,:commit_hash,:committed_at,:git_url,:dirty,:backup)''',
                    history)
            memory_versions.record(staged,'restore',identifier)
        _exchange(root,staged)
        return automatic
