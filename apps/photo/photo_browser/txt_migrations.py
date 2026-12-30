"""TXT schema contracts. A step always upgrades exactly one version.

Decoders and renderers own the physical layout. Here we work on one header
or one row at a time. See TXT_MIGRATIONS.md before changing a writer.
"""
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
import re
from typing import Callable


class MigrationError(ValueError):
    """A record cannot be converted without losing or guessing information."""


@dataclass(frozen=True)
class Schema:
    required: tuple
    # Defaults are immutable scalars, used ONLY on entry from the preceding version.
    defaults: dict = field(default_factory=dict)
    upgrade: Callable = None
    validate: Callable = None


def blank(value):
    return value is None or (isinstance(value, str) and not value.strip())


def _keep(data, context):
    """Explicitly compatible fields. Never approve a missing migration by default."""


def _scan(data, context):
    if not re.fullmatch(r'[0-9]+', data['기록 건수']):
        raise ValueError('기록 건수 오류')
    if '검사 범위' in data and data['검사 범위'] not in ('소스 간 동일 사진', 'managed 전체'):
        raise ValueError('검사 범위 오류')
    if data.get('목록 지문') and not re.fullmatch('[a-f0-9]{64}', data['목록 지문']):
        raise ValueError('목록 지문 오류')


def _scan_times(data, context):
    # Preserve recorded durations, including zero. A negative clock delta
    # cannot be converted into a duration.
    if data.get('종료') and blank(data.get('소요 시간')):
        start, end = (datetime.strptime(data[k], '%Y-%m-%d %H:%M:%S KST') for k in ('시작', '종료'))
        if end < start:
            raise ValueError('종료 시각이 시작보다 빨라 소요 시간 계산 불가')
        data['소요 시간'] = f'{(end - start).total_seconds():.3f}초'


def _scan_row(data, context):
    for key in ('검사 크기(바이트)', 'DB 크기(바이트)'):
        if data.get(key) not in (None, '', '-', 'None') and not data[key].isdigit():
            raise ValueError(f'{key} 오류')
    for key in ('DB SHA-256', '확인 SHA-256'):
        if data.get(key) not in (None, '', '-', 'None') and not re.fullmatch('[0-9a-fA-F]{64}', data[key]):
            raise ValueError(f'{key} 오류')


def _verified_size(data, context):
    # The original source checker only hashed a copy after a DB size match.
    if (context['scope'] == 'sources' and data.get('검사 크기(바이트)') in (None, '', '-', 'None')
            and data.get('확인 SHA-256') not in (None, '', '-', 'None')):
        data['검사 크기(바이트)'] = data.get('DB 크기(바이트)') or '-'


def _job(data, context):
    data['TXT 보관 경로'] = str(context['target_path'])


def _directory(data, context):
    if not isinstance(data['id'], str) or not isinstance(data['path'], str) or not Path(data['path']).is_absolute():
        raise ValueError('id 또는 절대 path 오류')
    if datetime.fromisoformat(data['recorded_at']).tzinfo is None:
        raise ValueError('recorded_at 시간대 누락')
    if not blank(data.get('recursive')) and type(data['recursive']) is not bool:
        raise ValueError('recursive 형식 오류')


def _server(data, context):
    # Older event-only entries are informational. Never synthesize credentials
    # for a process from an event, another row or the current server.
    if 'event' in data and 'state' not in data:
        return
    for key in ('instance_id', 'db', 'started_at', 'state'):
        if not isinstance(data.get(key), str) or blank(data[key]):
            raise ValueError(f'{key} 누락')
    if type(data.get('pid')) is not int or data['pid'] <= 0:
        raise ValueError('pid 오류')


SCAN = ('작업 ID', '상태', '기록 건수', '시작')
ROW = ('번호', '검사 시각', '처리 결과', '파일 경로')
VISIT = ('id', 'recorded_at', 'path')
# Keep targets independent. A release that changes one format must not cause
# unrelated logs to be rewritten. "managed_row" is the TSV decoder contract.
TARGETS = {'managed': 2, 'managed_row': 2, 'job': 2, 'merge': 2, 'directory': 2, 'server': 2}
SCHEMAS = {
    'managed': {
        0: Schema(SCAN, validate=_scan),
        1: Schema(SCAN + ('검사 범위',), {'검사 범위': '소스 간 동일 사진'}, _keep, _scan),
        2: Schema(SCAN + ('검사 범위',), upgrade=_scan_times, validate=_scan),
    },
    'managed_row': {
        0: Schema(ROW, validate=_scan_row),
        1: Schema(ROW, {'검사 크기(바이트)': '-'}, _keep, _scan_row),
        2: Schema(ROW, {'검사 크기(바이트)': '-', '해시 처리': '-', 'DB 항목 ID': '', '오류': ''},
                  _verified_size, _scan_row),
    },
    'job': {
        1: Schema(('작업 ID', '상태')),
        2: Schema(('작업 ID', '상태', 'TXT 보관 경로'),
                  {'종류': '기록 없음', '시작 시각': '기록 없음', '완료 / 종료 시각': '기록 없음'}, _job),
    },
    'merge': {
        1: Schema(('병합 ID', '실행 상태')),
        2: Schema(('병합 ID', '실행 상태', '시작 시각'), {'시작 시각': '기록 없음'}, _keep),
    },
    'directory': {
        1: Schema(VISIT, validate=_directory),
        2: Schema(VISIT + ('recursive',), {'recursive': False}, _keep, _directory),
    },
    'server': {
        1: Schema((), validate=_server),
        2: Schema((), upgrade=_keep, validate=_server),
    },
}


def migrate(kind, version, values, *, location='', validate_only=False, **context):
    """Validate the input and every intermediate result before returning a copy."""
    target = TARGETS[kind]
    schemas = SCHEMAS[kind]
    label = f'{kind} {location}'.strip()
    if type(version) is not int or version not in schemas or version > target:
        raise MigrationError(f'{label} · 지원하지 않는 TXT 버전 v{version} (현재 v{target})')
    if validate_only:
        target = version
    data = dict(values)
    for dest in range(version, target + 1):
        stage = f'v{dest} 입력' if dest == version else f'v{dest-1} → v{dest}'
        try:
            spec = schemas.get(dest)
            if not spec or (dest != version and not spec.upgrade):
                raise ValueError('규격 또는 변환 단계 미등록')
            if dest != version:
                spec.upgrade(data, context)
                if kind in ('server', 'directory'):
                    data['txt_version'] = dest
                for key, default in spec.defaults.items():
                    if blank(data.get(key)):
                        data[key] = default
            missing = [key for key in spec.required if blank(data.get(key))]
            if missing:
                raise ValueError('필수 필드 누락 · ' + ', '.join(missing))
            if spec.validate:
                spec.validate(data, context)
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            raise MigrationError(f'{label} · {stage} · {exc}') from exc
    return data
