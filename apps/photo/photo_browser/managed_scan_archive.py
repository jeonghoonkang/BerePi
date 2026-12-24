"""Plain-text snapshots of managed duplicate checks, independent of the scan cache."""
from datetime import datetime
import os
import re

from job_archive import KST, display_time
from library import uid


NAME = re.compile(r'[0-9]{8}-[0-9]{6}-[a-zA-Z0-9_-]{1,80}\.txt')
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


def archive_scan(library, run, rows):
    if run['status'] not in STATES:
        raise ValueError('검사 종료 후 TXT로 저장할 수 있습니다.')
    start = datetime.fromisoformat(run['started_at']).astimezone(KST)
    path = archive_path(library, f"{start:%Y%m%d-%H%M%S}-{run['job_id']}.txt")
    if path.is_file():
        return path.name
    path.parent.mkdir(exist_ok=True)
    temporary = path.with_suffix(f'.{uid()}.tmp')
    try:
        with temporary.open('x', encoding='utf-8') as out:
            out.write('Photo Browser · managed 내부중복 검사 처리 파일 목록\n')
            scope = 'managed 전체' if run.get('scope') == 'managed' else '소스 간 동일 사진'
            out.write(f"검사 범위: {scope}\n")
            out.write(f"작업 ID: {run['job_id']}\n시작: {display_time(run['started_at'])}\n")
            out.write(f"상태: {STATES[run['status']]} ({run['status']})\n기록 건수: {run['count']}\n")
            if run.get('finished_at'):
                out.write(f"종료: {display_time(run.get('finished_at'))}\n소요 시간: {run['elapsed_ms'] / 1000:.3f}초\n")
                out.write(f"대상: {run['total'] if run['total'] is not None else '미집계'} · 확인: {run['processed']}"
                          f" · 해시 계산: {run['hashed']} · 재사용: {run['reused']}"
                          f" · 제외: {run['excluded']} · 오류: {run['failed']}\n")
            if run.get('error'):
                out.write(f"오류: {field(run['error'])}\n")
            out.write('\n번호\t검사 시각\t처리 결과\t해시 처리\t파일 경로\t검사 크기(바이트)\tDB 크기(바이트)\tDB 항목 ID\tDB SHA-256\t확인 SHA-256\t오류\n')
            count = 0
            for count, row in enumerate(rows, 1):
                values = (count, display_time(row['checked_at']), OUTCOMES[row['outcome']],
                          {'hashed': '계산', 'reused': '재사용'}.get(row['method'], '-'), row['path'],
                          row.get('size', '-'), row['expected_size'] if row['expected_size'] is not None else '-',
                          ','.join(row['ids']), row['expected_sha'] or '-', row['sha'] or '-',
                          row.get('error', ''))
                out.write('\t'.join(map(field, values)) + '\n')
            if count != run['count']:
                raise ValueError('검사 건수와 처리 파일 목록이 일치하지 않아 TXT 저장을 중단했습니다.')
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path.name
