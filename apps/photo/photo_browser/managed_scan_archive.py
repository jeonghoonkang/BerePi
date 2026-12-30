"""Plain-text snapshots of managed duplicate checks, independent of the scan cache."""
from contextlib import closing
from datetime import datetime, timedelta
import hashlib
import json
import ntpath
import os
import re
import sqlite3
import unicodedata

from job_archive import KST, display_time
from txt_migrations import MigrationError, TARGETS, migrate
from txt_versions import LIMIT, PREFIX, TITLES, header, marker, publish, safe_file


NAME = re.compile(r'[0-9]{8}-[0-9]{6}-(?:names-)?[a-zA-Z0-9_-]{1,80}\.txt')
STATES = {'completed': '완료', 'stopped': '중지', 'failed': '실패', 'interrupted': '중단'}
OUTCOMES = {'matched': 'DB 일치', 'hash_mismatch': '해시 불일치', 'size_mismatch': '크기 불일치',
            'unique_size': '동일 크기 없음', 'unverified': 'DB 연결 미확인',
            'unavailable': '파일 없음 또는 부적합한 경로', 'failed': '검사 오류'}


def archive_directory(library):
    directory = library.db / 'managed-duplicate-history'
    if directory.resolve() != directory:
        raise ValueError('TXT 보관 경로에 링크가 있습니다.')
    return directory


def archive_path(library, name):
    if not NAME.fullmatch(name):
        raise ValueError('검사 기록 파일 이름을 확인하세요.')
    path = archive_directory(library) / name
    if path.resolve() != path or path.is_symlink():
        raise ValueError('TXT 파일 경로에 링크가 있습니다.')
    return path


def list_archives(library):
    directory = archive_directory(library)
    names = []
    if directory.exists():
        names = sorted((p.name for p in directory.iterdir() if NAME.fullmatch(p.name)
                        and not p.is_symlink() and p.is_file()), reverse=True)
    return dict(directory=str(directory), names=names)


def field(value):
    return str(value).replace('\t', r'\t').replace('\r', r'\r').replace('\n', r'\n')


def padded(text, width, *, right=False):
    """Pad labels in display cells, not code points (Hangul takes two cells)."""
    cells = sum(2 if unicodedata.east_asian_width(ch) in 'WF' else 1 for ch in text)
    spaces = ' ' * max(0, width - cells)
    return spaces + text if right else text + spaces


def index_rows(db, rows, expected):
    # Disk-backed scratch space keeps sorting independent of catalog size.
    db.execute('CREATE TABLE files(num INTEGER PRIMARY KEY, name TEXT, folder TEXT, size INTEGER, sha TEXT, data TEXT)')
    common = None
    digest = hashlib.sha256()
    count = 0
    for count, row in enumerate(rows, 1):
        path = row['path']
        paths = ntpath if ntpath.splitdrive(path)[0] else os.path
        folder, name = paths.split(path)
        if common is None:
            common = folder
        elif common:
            try:
                common = paths.commonpath((common, folder))
            except ValueError:  # Different drives or absolute and relative paths.
                common = ''
        # Only the comparison key is normalized. Details retain the original path.
        # Older source-based records only produced a hash after verifying the DB size.
        size = row.get('size')
        if 'size' not in row and row['sha']:
            size = row['expected_size']
        # Do not include volatile clocks or whether a checksum was cached.
        digest.update(json.dumps([path, size, row['ids'], row['sha'] or None],
                                 ensure_ascii=False, separators=(',', ':')).encode())
        db.execute('INSERT INTO files VALUES (?,?,?,?,?,?)',
                   (count, unicodedata.normalize('NFC', name), folder, size, row['sha'] or None,
                    json.dumps(row, ensure_ascii=False)))
    if count != expected:
        raise ValueError('검사 건수와 처리 파일 목록이 일치하지 않아 TXT 저장을 중단했습니다.')
    db.execute('CREATE INDEX by_name ON files(name, folder)')
    return common, digest.hexdigest()


def write_comparison(out, db, common):
    out.write('\n[1] 같은 파일명 비교\n')
    groups = db.execute("""SELECT name, count(*), count(sha), count(DISTINCT sha)
                           FROM files GROUP BY name HAVING count(*) > 1 ORDER BY name""")
    total = 0
    for name, count, checked, distinct in groups:
        if not total:
            out.write('같은 이름의 파일을 폴더별로 비교합니다. 번호로 아래 상세 기록을 찾을 수 있습니다.\n')
            if common:
                out.write(f'공통 경로  {field(common)}\n')
        total += 1
        verdict = '내용 다름' if distinct > 1 else '내용 동일' if checked == count else '내용 확인 불가'
        out.write(f'\n[{total:04d}] {field(name)}  |  {count:,}개  |  {verdict}\n')
        out.write('  ' + padded('번호', 8) + ' | ' + padded('크기(바이트)', 16) +
                  ' | ' + padded('SHA-256 앞 12자', 15) + ' | 폴더\n')
        for number, folder, size, sha in db.execute(
                'SELECT num, folder, size, sha FROM files WHERE name=? ORDER BY folder,num', (name,)):
            relative = folder[len(common):].lstrip('/\\') if common else folder
            amount = f'{size:,}' if size is not None else '-'
            out.write(f'  #{number:07d} | {amount:>16} | {(sha or "-")[:12]:<15} | {field(relative or ".")}\n')
    if total:
        out.write(f'\n같은 파일명 {total:,}개 그룹\n')
    else:
        out.write('같은 파일명이 없습니다.\n')


def write_details(out, db):
    out.write('\n[2] 파일별 상세 기록 · 검사 순서\n')

    def line(label, value):
        out.write(f'  {padded(label, 16)}  {field(value)}\n')

    for number, name, size, data in db.execute('SELECT num,name,size,data FROM files ORDER BY num'):
        row = json.loads(data)
        out.write(f'\n#{number:07d}  {field(name)}\n')
        line('전체 경로', row['path'])
        method = {'hashed': '해시 계산', 'reused': '해시 재사용'}.get(row['method'], '해시 처리 없음')
        line('검사 결과', f"{display_time(row['checked_at'])}  |  {OUTCOMES[row['outcome']]}  |  {method}")
        expected = row['expected_size']
        line('크기(바이트)', f"검사 {size if size is not None else '-'}  |  DB {expected if expected is not None else '-'}")
        for media_id in row['ids'] or ['-']:
            line('DB 항목 ID', media_id)
        if row['sha'] and row['sha'] == row['expected_sha']:
            line('DB·확인 SHA-256', row['sha'])
        else:
            line('DB SHA-256', row['expected_sha'] or '-')
            line('확인 SHA-256', row['sha'] or '-')
        if row.get('error'):
            line('오류', row['error'])


def write_header(out, run):
    def line(label, value):
        out.write(f'{padded(label, 9, right=True)}: {field(value)}\n')

    out.write(TITLES['managed'] + '\n' + marker('managed') + '\n')
    line('검사 범위', 'managed 전체' if run.get('scope') == 'managed' else '소스 간 동일 사진')
    line('작업 ID', run['job_id'])
    line('상태', f"{STATES[run['status']]} ({run['status']})")
    line('기록 건수', run['count'])
    line('시작', display_time(run['started_at']))
    if run.get('list_digest'):
        line('목록 지문', run['list_digest'])
    if run.get('converted_from'):
        line('변환 원본', run['converted_from'])
        line('기록 시각', display_time(run['archive_time']))
    if run.get('previous_archive'):
        line('기준 TXT', run['previous_archive'])
    if run.get('finished_at'):
        line('종료', display_time(run['finished_at']))
        line('소요 시간', f"{run['elapsed_ms'] / 1000:.3f}초")
        line('대상', f"{run['total'] if run['total'] is not None else '미집계'} · 확인 {run['processed']}"
                   f" · 해시 계산 {run['hashed']} · 재사용 {run['reused']}"
                   f" · 제외 {run['excluded']} · 오류 {run['failed']}")
    if run.get('error'):
        line('오류', run['error'])


CLOCK = '%Y%m%d-%H%M%S'
COLUMNS = ('번호', '검사 시각', '처리 결과', '해시 처리', '파일 경로',
           'DB 크기(바이트)', 'DB 항목 ID', 'DB SHA-256', '확인 SHA-256', '오류')
SIZED_COLUMNS = COLUMNS[:5] + ('검사 크기(바이트)',) + COLUMNS[5:]


def archive_clock(name):
    return datetime.strptime(name[:15], CLOCK).replace(tzinfo=KST)


def archive_scan(library, run, rows, *, source=None, manual=False):
    if run['status'] not in STATES:
        raise ValueError('검사 종료 후 TXT로 저장할 수 있습니다.')
    start = datetime.fromisoformat(run['started_at']).astimezone(KST)
    stamp = start
    if source:
        stamp = archive_clock(source.name) + timedelta(seconds=1)
        run.update(converted_from=source.name, archive_time=stamp.isoformat())
    elif run.get('previous_archive'):
        stamp = max(start, archive_clock(run['previous_archive']) + timedelta(seconds=1))
    directory = archive_directory(library)
    path = archive_path(library, f"{stamp:{CLOCK}}-names-{run['job_id']}.txt")
    if manual and directory.exists():
        # A re-export can refer to a converted or clock-adjusted run.
        suffixes = (f"names-{run['job_id']}.txt", f"{run['job_id']}.txt")
        saved = max((n for n in os.listdir(directory) if NAME.fullmatch(n) and n[16:] in suffixes), default=None)
        if saved:
            old = archive_path(library, saved)
            with old.open(encoding='utf-8-sig') as stream:
                # An unrelated file beside a SQLite snapshot must not prevent
                # explicit export to the distinct names- filename.
                if stream.readline(LIMIT).rstrip() == TITLES['managed']:
                    stream.seek(0)
                    record = read_scan_header(stream)
                    if (record['job_id'] != run['job_id'] or record['scope'] != run.get('scope', 'sources')
                            or record['count'] != run['count']):
                        raise ValueError('기존 TXT와 선택한 검사 기록이 다릅니다.')
                    if record['current']:
                        return saved
                    return convert_scan(library, old, stream, record, lambda: None)
    if safe_file(path):
        with path.open(encoding='utf-8-sig') as stream:
            saved = read_scan_header(stream)
        if (saved['current'] and saved['job_id'] == run['job_id'] and
                saved['scope'] == run.get('scope', 'sources') and saved['count'] == run['count']):
            return path.name
        raise ValueError('같은 이름의 다른 검사 기록이 있습니다.')
    directory.mkdir(exist_ok=True)

    def verify(written):
        saved = read_scan_header(written)
        if (not saved['current'] or saved['job_id'] != run['job_id']
                or saved['scope'] != run.get('scope', 'sources') or saved['count'] != run['count']
                or saved['list_digest'] != run.get('list_digest')):
            raise MigrationError(f'{path.name} · 저장 후 검사 정보 불일치')

    with publish(path, source, verify=verify) as out:
        if source and run.get('aligned'):
            # Pre-versioned comparison reports already have both formatted sections.
            write_header(out, run)
            out.write('\n[1] 같은 파일명 비교\n')
            out.writelines(rows)
        else:
            with closing(sqlite3.connect('')) as db:
                common, run['list_digest'] = index_rows(db, rows, run['count'])
                write_header(out, run)
                write_comparison(out, db, common)
                write_details(out, db)
    return path.name


def parse_time(value):
    return datetime.strptime(value, '%Y-%m-%d %H:%M:%S KST').replace(tzinfo=KST).isoformat()


def read_scan_header(stream):
    version, line = header(stream, 'managed')
    location = os.path.basename(getattr(stream, 'name', 'TXT'))
    fields = {}
    for _ in range(24):
        if not line.strip():
            break
        key, sep, value = line.strip().partition(':')
        key = key.strip()
        if not sep or not key or key in fields:
            raise MigrationError(f'{location} · 잘못된 검사 TXT 헤더 · {key}')
        fields[key] = value.strip()
        line = stream.readline(LIMIT)
    section = stream.readline(LIMIT).rstrip('\r\n')
    aligned = section == '[1] 같은 파일명 비교'
    columns = tuple(section.split('\t'))
    if not aligned and ((version or 1) >= 2 or columns not in (COLUMNS, SIZED_COLUMNS)):
        raise MigrationError(f'{location} · 지원하지 않거나 손상된 검사 TXT입니다.')
    # Only the original ten-column format predates managed-wide scans.
    if version is None:
        version = 0 if columns == COLUMNS else 1
    fields = migrate('managed', version, fields, location=location)
    scope = {'managed 전체': 'managed', '소스 간 동일 사진': 'sources'}[fields['검사 범위']]
    status = fields['상태'].split('(')[-1].rstrip(')')
    if status not in STATES:
        raise MigrationError(f'{location} · 종료된 검사 기록이 아닙니다.')
    run = dict(job_id=fields['작업 ID'], scope=scope, started_at=parse_time(fields['시작']),
               count=int(fields['기록 건수']), status=status, current=version == TARGETS['managed'],
               version=version, aligned=aligned, list_digest=fields.get('목록 지문'), sized=columns == SIZED_COLUMNS)
    if not run['current'] and fields.get('종료'):
        numbers = re.findall(r'미집계|\d+', fields.get('대상', ''))
        if len(numbers) != 6:
            raise MigrationError(f'{location} · v{version} · 대상 집계가 불완전합니다.')
        total, processed, hashed, reused, excluded, failed = numbers
        run.update(finished_at=parse_time(fields['종료']), elapsed_ms=round(float(fields['소요 시간'].rstrip('초')) * 1000),
                   total=None if total == '미집계' else int(total), processed=int(processed),
                   hashed=int(hashed), reused=int(reused), excluded=int(excluded), failed=int(failed))
    if fields.get('오류'):
        run['error'] = fields['오류']
    if fields.get('기준 TXT'):
        run['previous_archive'] = fields['기준 TXT']
    return run


def legacy_rows(stream, sized, control, scope):
    outcomes = {label: code for code, label in OUTCOMES.items()}
    methods = {'재사용': 'reused', '계산': 'hashed', '-': None}
    columns, version = (SIZED_COLUMNS, 1) if sized else (COLUMNS, 0)
    name = os.path.basename(getattr(stream, 'name', 'TXT'))

    def optional(value):
        return None if value in ('-', 'None', '') else value

    for number, line in enumerate(stream, 1):
        control()
        location = f'{name} {number}행'
        values = line.rstrip('\r\n').split('\t')
        if len(values) != len(columns):
            raise MigrationError(f'{location} · v{version} 열 개수 오류')
        row = migrate('managed_row', version, dict(zip(columns, values)), location=location, scope=scope)
        try:
            if int(row['번호']) != number:
                raise ValueError('검사 순서 불일치')
            size = optional(row['검사 크기(바이트)'])
            expected = optional(row['DB 크기(바이트)'])
            yield dict(checked_at=parse_time(row['검사 시각']), path=row['파일 경로'],
                       ids=row['DB 항목 ID'].split(',') if row['DB 항목 ID'] else [],
                       outcome=outcomes[row['처리 결과']], method=methods[row['해시 처리']],
                       size=int(size) if size else None, expected_size=int(expected) if expected else None,
                       expected_sha=optional(row['DB SHA-256']), sha=optional(row['확인 SHA-256']), error=row['오류'])
        except (KeyError, ValueError) as exc:
            raise MigrationError(f'{location} · v{version} 검사 항목 오류 · {exc}') from exc


def aligned_body(stream, expected, control):
    details, count = False, 0
    for line in stream:
        if line.rstrip() == '[2] 파일별 상세 기록 · 검사 순서':
            details = True
        elif details and line.startswith('#'):
            control()
            count += 1
            if not line.startswith(f'#{count:07d}  '):
                raise ValueError('검사 TXT의 상세 번호를 확인하세요.')
        yield line
    if not details or count != expected:
        raise ValueError('검사 TXT의 상세 기록이 불완전합니다.')


def convert_scan(library, path, stream, run, control):
    rows = (aligned_body(stream, run['count'], control) if run['aligned']
            else legacy_rows(stream, run['sized'], control, run['scope']))
    return archive_scan(library, run, rows, source=path)


def previous_scan(library, db, scope, control):
    """Called only by an actual scan while holding the managed scan lock."""
    directory = archive_directory(library)
    if not directory.exists():
        return None
    # Filename clocks are sortable. Avoid stat/open for every older archive.
    names = sorted((n for n in os.listdir(directory) if NAME.fullmatch(n)), reverse=True)
    for name in names:
        control()
        job_id = name[16:-4].removeprefix('names-')
        known = db.execute('SELECT scope FROM scan_runs WHERE job_id=?', (job_id,)).fetchone()
        if known and known[0] != scope:
            continue
        path = directory / name
        if path.is_symlink() or not path.is_file():
            continue
        path = archive_path(library, name)
        with path.open(encoding='utf-8-sig') as stream:
            if not known:
                # Pre-scope archives start with 작업 ID and only cover sources.
                stream.readline(LIMIT)
                hint = stream.readline(LIMIT).strip()
                if hint.startswith(PREFIX):
                    hint = stream.readline(LIMIT).strip()
                if ((hint == '검사 범위: managed 전체' and scope != 'managed') or
                        ((hint == '검사 범위: 소스 간 동일 사진' or hint.startswith('작업 ID:')) and scope != 'sources')):
                    continue
                stream.seek(0)
            run = read_scan_header(stream)
            if run['scope'] != scope:
                if known:
                    raise ValueError('기존 TXT와 검사 범위가 다릅니다.')
                continue
            if run['job_id'] != job_id:
                raise ValueError('기존 TXT와 검사 ID가 다릅니다.')
            if not run['current']:
                name = convert_scan(library, path, stream, run, control)
        return dict(name=name, **run)
    return None
