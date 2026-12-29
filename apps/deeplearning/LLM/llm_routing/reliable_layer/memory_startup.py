"""Check the on-disk store before allowing router requests or Telegram polling."""
import fcntl
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from . import memory_layout as layout
from .memory import ExplicitMemoryStore
from . import memory_versions


@contextmanager
def router_lock(source, pid_file):
    root = layout.root_for(source)
    root.parent.mkdir(parents=True, exist_ok=True)
    with root.with_name(root.name+'.router.lock').open('a+b') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('같은 기억 저장소를 사용하는 라우터가 실행 중입니다.') from None
        if pid_file.is_file():
            pid = pid_file.read_text().strip()
            if pid.isdecimal() and int(pid) > 0 and int(pid) != os.getpid():
                try:
                    os.kill(int(pid), 0)
                except ProcessLookupError:
                    pass
                else:
                    raise RuntimeError(f'기존 라우터 PID {pid}를 먼저 정상 종료하세요.')
        yield


def inspect_db(path, expected):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'기억 DB 경로가 올바르지 않습니다: {path}')
    if not path.stat().st_size and 'memory_documents' in expected:
        return
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=2)) as db:
        if db.execute('PRAGMA quick_check').fetchone() != ('ok',):
            raise ValueError(f'SQLite 무결성 검사 실패: {path}')
        tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table, required in {
            'categories': {'category','directory'},
            'explicit_memories': {'id','user_id','content','metadata_json','created_at','updated_at'},
            'memory_documents': {'id','user_id','kind','part','parts','payload'},
        }.items():
            if table in tables and not required.issubset({row[1] for row in db.execute(f'PRAGMA table_info({table})')}):
                raise ValueError(f'기억 DB의 필수 열이 누락되었습니다: {path}')
        if not tables.intersection(expected):
            raise ValueError(f'지원하지 않는 DB 구조입니다: {path}')


def check_parts(paths):
    """Detect missing chunks before a restart, except recoverable delete intents."""
    groups = {}
    for path in paths:
        if not path.stat().st_size:
            continue
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=2)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_documents'").fetchone():
                continue
            for kind, owner, key, part, parts in db.execute('SELECT kind,user_id,id,part,parts FROM memory_documents'):
                if kind == 'deletion':
                    return  # The store replays its journal before the final strict check.
                expected, seen = groups.setdefault((kind, owner, key), (parts, set()))
                if expected != parts or part in seen or not 0 <= part < parts:
                    raise ValueError(f'기억 DB 분할 정보가 손상되었습니다: {path}')
                seen.add(part)
    if any(len(seen) != expected for expected, seen in groups.values()):
        raise ValueError('기억 DB 분할 파일 누락: 모든 part 파일을 확인하세요.')


def check(source):
    source = Path(source).resolve()
    root = layout.root_for(source)
    if root.is_symlink():
        raise ValueError('기억 저장소로 심볼릭 링크를 사용할 수 없습니다.')
    if not root.exists():
        paths, photos, limits = layout.legacy_paths(source)
        for path in paths:
            inspect_db(path, {'memory_documents', 'explicit_memories'} if path == source else {'memory_documents'})
        check_parts(paths)
        required = layout.check_capacity(source, paths, photos, limits)
        mode = '구형 DB 이전 필요' if paths or photos.exists() or limits.exists() else '신규 생성'
        return f'{mode} · 기존 DB {len(paths)}개 · 예상 필요 여유 공간 {required:,} B · {root}'
    inspect_db(root/'index.sqlite3', {'categories'})
    settings = json.loads((root/'settings.json').read_text())
    if not isinstance(settings.get('categories'), dict):
        raise ValueError('분류 설정이 손상되었습니다.')
    names = layout.category_names(root)
    if '' not in names:
        raise ValueError('기본 분류 인덱스가 없습니다.')
    for folder in layout.folders(root):
        if not folder.is_dir():
            raise ValueError(f'분류 폴더 누락: {folder}')
        base = folder/'memory.sqlite3'
        parts = sorted(folder.glob('memory.part-*.sqlite3'))
        if folder == root/'default' or base.exists() or parts:
            for path in [base, *parts]:
                inspect_db(path, {'memory_documents'})
            check_parts([base, *parts])
    marker = root/'migration.json'
    if marker.exists():
        info = json.loads(marker.read_text())
        if info['version'] != memory_versions.LAYOUT_VERSION:
            raise ValueError('지원하지 않는 기억 저장소 버전입니다.')
        previous = info['legacy']
        current = layout.source_snapshot(source)
        if any(previous.get(key) != value for key, value in current.items()):
            raise ValueError('이전 후 구형 데이터가 변경되었습니다. 두 저장소를 보존하고 구형 서버의 쓰기 내역을 확인하세요.')
    return f'현재 구조 · 분류 {len(names)}개 · {root}'


def print_history(source):
    print(json.dumps(memory_versions.history(layout.root_for(source)), ensure_ascii=False, indent=2))


def startup(source, *, check_only=False):
    print('[기억 DB] '+check(source), flush=True)
    if check_only:
        return
    memory_versions.code_version()
    store = ExplicitMemoryStore(source, startup_check=True)
    with store._guard():
        count = len(store._documents('memory', strict=True))
        store._documents('request', strict=True)
        marker = store.root/'migration.json'
        backup = json.loads(marker.read_text()).get('backup') if marker.exists() else None
        version = memory_versions.record(store.root, 'validated', backup)
    print('[기억 DB] 코드 커밋 ' + (version['commit_hash'] or '확인 불가'), flush=True)
    print(f'[기억 DB] 준비 완료 · 기억 {count}건 · {store.root}', flush=True)
