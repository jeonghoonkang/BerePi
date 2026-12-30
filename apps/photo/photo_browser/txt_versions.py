"""Lazy, immutable upgrades for Photo Browser TXT records."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import tempfile

from txt_migrations import MigrationError, TARGETS, migrate

KST = timezone(timedelta(hours=9))
PREFIX = 'Photo Browser TXT · '
LIMIT = 65536
TITLES = {'managed': 'Photo Browser · managed 내부중복 검사 처리 파일 목록',
          'job': 'Photo Browser 작업 보관 기록',
          'merge': 'Photo Browser · 병합 재사용 기록'}


def marker(kind):
    return f'{PREFIX}{kind} v{TARGETS[kind]}'


def safe_file(path):
    if path.is_symlink() or path.resolve() != path.absolute() or (path.exists() and not path.is_file()):
        raise ValueError(f'TXT 보관 경로가 일반 파일이 아닙니다. {path}')
    return path.is_file()


def header(stream, kind):
    if stream.readline(LIMIT).rstrip('\r\n') != TITLES[kind]:
        raise ValueError('인식할 수 없는 TXT 제목입니다.')
    line = stream.readline(LIMIT).rstrip('\r\n')
    if not line.startswith(PREFIX):
        return None, line
    match = re.fullmatch(re.escape(PREFIX + kind) + r' v([0-9]+)', line)
    if not match or not 1 <= int(match[1]) <= TARGETS[kind]:
        name = os.path.basename(getattr(stream, 'name', 'TXT'))
        raise MigrationError(f'{name} · 지원하지 않는 TXT 버전입니다. {line[:80]}')
    return int(match[1]), stream.readline(LIMIT).rstrip('\r\n')


def report_kind(path):
    return 'job' if path.parent.name == 'job-archives' else 'merge'


def revision(source, version=None):
    """Use the preceding revision's filesystem time in KST."""
    if version is None:
        version = TARGETS[report_kind(source)]
    ns = source.stat().st_mtime_ns + 1_000_000_000
    stamp = datetime.fromtimestamp(ns // 1_000_000_000, KST)
    return source.with_name(f'{source.stem}.v{version}.{stamp:%Y%m%d-%H%M%S}.txt')


@contextmanager
def publish(target, source=None, *, verify=None):
    """Flush a complete sibling first. A collision never replaces another snapshot."""
    before = source.stat() if source else None
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=target.parent,
                                     suffix='.tmp', delete=False) as out:
        temp = Path(out.name)
        try:
            yield out
            out.flush()
            os.fsync(out.fileno())
            out.close()
            if verify:
                with temp.open(encoding='utf-8') as written:
                    verify(written)
            if source:
                after = source.stat()
                if (not os.path.samestat(before, after) or before.st_size != after.st_size
                        or before.st_mtime_ns != after.st_mtime_ns):
                    raise ValueError('변환 도중 원본 TXT가 변경되었습니다.')
                ns = before.st_mtime_ns + 1_000_000_000
                os.utime(temp, ns=(ns, ns))
            os.link(temp, target)
        finally:
            out.close()
            temp.unlink(missing_ok=True)


def current_txt(path):
    """Follow existing upgrades, including earlier releases, without writing on GET."""
    kind = report_kind(path)
    if safe_file(path):
        for version in range(2, TARGETS[kind] + 1):
            revised = revision(path, version)
            if not safe_file(revised):
                continue
            with revised.open(encoding='utf-8-sig') as stream:
                number, origin = header(stream, kind)
                if number != version or origin != f'이전 형식 원본: {path.name}':
                    raise MigrationError('기존 TXT 변환본의 출처가 일치하지 않습니다.')
            path = revised
    return path


MERGE_FIELDS = {'기준 TXT': '  ', '기록 경고': ' ', '병합 ID': '   ', '시작 시각': ' ', '실행 상태': ' '}


def report_fields(stream, first, kind):
    """Leave the unbounded operations/JSON section in the stream."""
    fields = {}
    line = first
    for _ in range(32):
        if (kind == 'job' and not line) or (kind == 'merge' and line.startswith('새 복사 ')):
            return fields, line
        if kind == 'job':
            key, sep, value = line.partition(':')
            if not sep:
                raise MigrationError('작업 TXT 헤더 형식 오류')
            value = value.lstrip()
        else:
            key = next((k for k, sep in MERGE_FIELDS.items() if line.startswith(k + sep)), None)
            if not key:
                raise MigrationError('병합 TXT 헤더 형식 오류')
            value = line[len(key + MERGE_FIELDS[key]):]
        if key in fields:
            raise MigrationError(f'중복 TXT 필드 · {key}')
        fields[key] = value
        line = stream.readline(LIMIT).rstrip('\r\n')
    raise MigrationError('TXT 헤더가 너무 깁니다.')


def copy_body(stream, out, kind, summary, label):
    """Validate section boundaries while preserving the original, possibly large, detail."""
    if kind == 'merge':
        match = re.fullmatch(r'새 복사 [0-9,]+개 · 재사용 ([0-9,]+)개 · 오류 [0-9,]+개', summary)
        heading = stream.readline(LIMIT)
        if not match or not heading.startswith('관리 파일명과 경로 순으로'):
            raise MigrationError(f'{label} · 병합 집계 또는 설명 누락')
        out.write(heading)
        count = 0
        for line in stream:
            if line.startswith('['):
                count += 1
                if not line.startswith(f'[{count:06d}] '):
                    raise MigrationError(f'{label} · 병합 상세 순서 오류')
            out.write(line)
        if count != int(match[1].replace(',', '')):
            raise MigrationError(f'{label} · 재사용 건수 불일치')
    else:
        for line in stream:
            out.write(line)
            if line.rstrip() == '전체 작업 기록 (JSON)':
                break
        first = last = ''
        for line in stream:
            if line.strip():
                first = first or line.strip()
                last = line.strip()
            out.write(line)
        if not first.startswith('{') or not last.endswith('}'):
            raise MigrationError(f'{label} · 작업 JSON 구간이 불완전합니다.')


def prepare_report(path, kind, record_id):
    active = current_txt(path)
    if not active.exists():
        return None
    with active.open(encoding='utf-8-sig') as stream:
        version, first = header(stream, kind)
        version = version or 1
        if active != path:
            first = stream.readline(LIMIT).rstrip('\r\n')
        fields, separator = report_fields(stream, first, kind)
        target = revision(active, TARGETS[kind]) if version < TARGETS[kind] else active
        fields = migrate(kind, version, fields, location=active.name, target_path=target)
        key = '작업 ID' if kind == 'job' else '병합 ID'
        if fields[key] != record_id:
            raise MigrationError(f'{active.name} · TXT 기록 ID가 일치하지 않습니다.')
        if active == target:
            return active
        if kind == 'job':
            fields['TXT 보관 경로'] = str(target)
        def verify(written):
            number, origin = header(written, kind)
            if number != TARGETS[kind] or origin != f'이전 형식 원본: {active.name}':
                raise MigrationError(f'{target.name} · 저장한 TXT의 버전 또는 출처 오류')
            saved, _ = report_fields(written, written.readline(LIMIT).rstrip('\r\n'), kind)
            migrate(kind, number, saved, location=target.name)
            if saved != fields:
                raise MigrationError(f'{target.name} · 저장 후 필드 불일치')

        with publish(target, active, verify=verify) as out:
            out.write(f'{TITLES[kind]}\n{marker(kind)}\n이전 형식 원본: {active.name}\n')
            for key, value in fields.items():
                sep = ': ' if kind == 'job' else MERGE_FIELDS[key]
                out.write(f'{key}{sep}{value}\n')
            out.write(separator + '\n')
            # Compact merge summaries cannot reconstruct these rows. Stream verbatim.
            copy_body(stream, out, kind, separator, f'{active.name} · v{version}')
        return target


def prepare_history(path, rows):
    """Upgrade bounded JSON-lines histories only inside their existing writer lock."""
    if not rows:
        return rows
    kind = 'directory' if path.name == 'history.txt' else 'server'
    version = TARGETS[kind]
    converted, versions = [], set()
    for number, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise MigrationError(f'{path.name} · {number}행 형식 오류')
        old = row.get('txt_version', 1)
        item = migrate(kind, old, row, location=f'{path.name} {number}행')
        versions.add(old)
        converted.append(dict(item, txt_version=version))
    if versions == {version}:
        return rows
    if not safe_file(path):
        raise MigrationError('기존 히스토리 파일을 찾을 수 없습니다.')
    stamp = datetime.fromtimestamp(path.stat().st_mtime_ns // 10**9, KST)
    backup = path.with_name(f'{path.stem}.v{min(versions)}.{stamp:%Y%m%d-%H%M%S}.txt')
    # Both writers atomically replace the canonical path. Keep the original inode.
    if safe_file(backup):
        if not backup.samefile(path):
            raise ValueError(f'히스토리 원본 보관 이름이 이미 사용 중입니다. {backup}')
    else:
        os.link(path, backup)
    target = revision(path, version)
    def verify(written):
        for row in converted:
            if json.loads(written.readline()) != row:
                raise MigrationError(f'히스토리 변환본이 일치하지 않습니다. {target}')
        if written.readline():
            raise MigrationError(f'히스토리 변환본 건수가 일치하지 않습니다. {target}')

    if safe_file(target):
        # A retry after a failed canonical write may find a complete conversion.
        with target.open(encoding='utf-8') as stream:
            verify(stream)
    else:
        with publish(target, path, verify=verify) as out:
            for row in converted:
                out.write(json.dumps(row, ensure_ascii=False) + '\n')
    return converted
