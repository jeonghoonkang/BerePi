"""Persistent JSON and standalone HTML reports for each merge invocation."""
import html
import os
import shutil
import time
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from library import LOCATION_FILE, PAIR_HISTORY, atomic_json, component, now, read_json, uid, unchanged_slot
from txt_migrations import TARGETS
from txt_versions import TITLES, marker, prepare_report, safe_file


def directory_snapshot(root, progress=None):
    """Logical file bytes, not allocated blocks; exclude trash, links and staging."""
    started = now()
    files, directories, errors, links = {}, {'.': {'direct_files': 0, 'direct_bytes': 0}}, [], []
    if root.exists():
        def failed(exc):
            errors.append(str(exc))
        for base, children, names in os.walk(root, followlinks=False, onerror=failed):
            folder = Path(base)
            kept = []
            for name in sorted(children):
                child = folder / name
                if name == '.trash' or (folder == root and name == PAIR_HISTORY):
                    continue
                if child.is_symlink():
                    links.append(child.relative_to(root).as_posix())
                    continue
                kept.append(name)
                directories[child.relative_to(root).as_posix()] = {'direct_files': 0, 'direct_bytes': 0}
            children[:] = kept
            key = folder.relative_to(root).as_posix()
            for name in sorted(names):
                path = folder / name
                relative = path.relative_to(root).as_posix()
                if folder == root and name == LOCATION_FILE:
                    continue
                if path.is_symlink():
                    links.append(relative)
                    continue
                if name.startswith('.') and name.endswith('.part'):
                    continue
                try:
                    if not path.is_file():
                        continue
                    stat = path.stat()
                    files[relative] = {'size_bytes': stat.st_size, 'mtime_ns': stat.st_mtime_ns}
                    directories[key]['direct_files'] += 1
                    directories[key]['direct_bytes'] += stat.st_size
                except OSError as exc:
                    errors.append(f'{relative}: {exc}')
            if progress:
                progress({'phase': 'report_inventory', 'inventory_complete': False, 'processed': 0,
                          'report_files': len(files), 'current_file': str(folder),
                          'current_file_role': 'managed_directory', 'current_action': 'report_inventory'})
    for entry in directories.values():
        entry.update(file_count=entry['direct_files'], total_bytes=entry['direct_bytes'])
    for key in sorted(directories, key=lambda value: len(Path(value).parts), reverse=True):
        if key != '.':
            parent = Path(key).parent.as_posix()
            directories[parent]['file_count'] += directories[key]['file_count']
            directories[parent]['total_bytes'] += directories[key]['total_bytes']
    existing = root
    while not existing.exists():
        existing = existing.parent
    try:
        disk = shutil.disk_usage(existing)
        volume = {'total_bytes': getattr(disk, 'total', None), 'used_bytes': getattr(disk, 'used', None), 'free_bytes': disk.free}
    except OSError as exc:
        volume = None
        errors.append(str(exc))
    return {'root': str(root), 'exists': root.exists(), 'started_at': started, 'finished_at': now(),
            'file_count': len(files), 'directory_count': len(directories) - 1,
            'total_bytes': sum(value['size_bytes'] for value in files.values()),
            'directories': [{'path': key, **value} for key, value in sorted(directories.items())],
            'files': files, 'volume': volume, 'complete': not errors, 'errors': errors, 'excluded_symlinks': links,
            'exclusions': ['.trash directories', 'symlinks', 'hidden *.part staging files', LOCATION_FILE, PAIR_HISTORY]}


def atomic_text(path, text):
    temporary = path.with_name(path.name + '.' + uid() + '.tmp')
    try:
        with temporary.open('w', encoding='utf-8') as stream:
            if isinstance(text, str):
                stream.write(text)
            else:
                stream.writelines(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def table(headers, rows):
    escape = lambda value: html.escape(str(value), quote=True)
    return '<table><thead><tr>' + ''.join('<th>' + escape(h) + '</th>' for h in headers) + '</tr></thead><tbody>' + ''.join('<tr>' + ''.join('<td>' + escape(v) + '</td>' for v in row) + '</tr>' for row in rows) + '</tbody></table>'


def comparison_order(op):
    target = Path(op.get('destination', ''))
    return (unicodedata.normalize('NFC', target.name).casefold(), str(target),
            unicodedata.normalize('NFC', op['name']).casefold(), op['media_id'])


def reuse_log(report):
    """Keep the variable-length path last so it never shifts another column."""
    def field(value):
        return str(value).replace('\t', r'\t').replace('\r', r'\r').replace('\n', r'\n')

    summary = report['summary']
    yield TITLES['merge'] + '\n' + marker('merge') + '\n'
    if report.get('previous_archive'):
        yield f"기준 TXT  {report['previous_archive']}\n"
    if report.get('archive_warning'):
        yield f"기록 경고 {field(report['archive_warning'])}\n"
    yield f"병합 ID   {report['merge_id']}\n시작 시각 {report['started_at']}\n"
    yield f"실행 상태 {report['status']}\n새 복사 {summary['copied_count']:,}개 · 재사용 {summary['reused_count']:,}개 · 오류 {summary['error_count']:,}개\n"
    yield '관리 파일명과 경로 순으로 정렬했습니다. 빠른 건너뛰기는 이전 검증 결과를 사용합니다.\n'
    reused = (op for op in report['operations'] if op['status'] == 'reused')
    for number, op in enumerate(sorted(reused, key=comparison_order), 1):
        method = '빠른 건너뛰기' if op.get('fast_skipped') else 'SHA-256 일치'
        yield f"\n[{number:06d}] {field(op['name'])}  ·  {method}  ·  {op['size_bytes']:,} 바이트\n"
        for loc in op['source_locations']:
            if report.get('scope_source_id') and loc.get('source_id') != report['scope_source_id']:
                continue
            yield f"  소스 ID   | {field(loc.get('source_id', ''))}\n"
            yield f"  원본 경로 | {field(loc.get('path') or loc.get('uri', ''))}\n"
        yield f"  예정 경로 | {field(op.get('original_destination', ''))}\n"
        yield f"  보관 경로 | {field(op['destination'])}\n"
        yield f"  보관 이름 | {field(Path(op['destination']).name)}\n"
        yield f"  SHA-256   | {field(op['sha256'])}\n"


def render_html(report):
    escape = lambda value: html.escape(str(value), quote=True)
    def local_time(value):
        return datetime.fromisoformat(value).astimezone(timezone(timedelta(hours=9))).strftime('%Y-%m-%d %H:%M:%S KST') if value else '진행 중'
    summary, before, after = report['summary'], report['before'], report.get('after')
    parts = ['<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BerePi 병합 보고서</title><style>body{font:15px system-ui;max-width:1400px;margin:32px auto;padding:0 20px;color:#172333}table{border-collapse:collapse;width:100%;margin:16px 0;font-size:13px}td,th{border:1px solid #ccd4dd;padding:8px;text-align:left;overflow-wrap:anywhere}th{background:#edf3f8}p{overflow-wrap:anywhere}.scroll{overflow:auto}h2{margin-top:32px}</style><body><h1>BerePi 병합 실행 보고서</h1>']
    parts.append(table(['항목', '값'], [
        ('보고서 ID', report['report_id']), ('병합 ID', report['merge_id']), ('상태', report['status']),
        ('시작 시간', local_time(report['started_at'])), ('종료 시간', local_time(report.get('finished_at'))),
        ('소요 시간(초)', report.get('duration_seconds', '진행 중')), ('이어하기 실행', report['resumed']),
        ('병합 범위', '소스 ' + report['scope_source_id'] if report.get('scope_source_id') else '전체 소스'),
        ('관리 디렉토리', report['managed_root']), ('DB 디렉토리', report['db']),
        ('이번 실행 처리 / 실행 대상', f"{summary['processed_count']} / {summary['target_count']}"),
        ('새 복사 / 동일 내용 재사용', f"{summary['copied_count']} / {summary['reused_count']}"),
        ('크기·수정 시각 일치로 빠른 건너뛰기', summary.get('fast_skipped_count', 0)),
        ('유사 사진 검색 결과', (report.get('similar_db') or {}).get('message', '기록 없음')),
        ('이번 대상 내 동일 SHA-256 중복 항목', summary['identical_content_duplicate_count']),
        ('이름 충돌로 새 이름에 복사', summary['renamed_copied_count']),
        ('이름 구분 경로 재사용', summary['renamed_reused_count']),
        ('오류 / 건너뜀', f"{summary['error_count']} / {summary['skipped_count']}"),
        ('이전 실행까지 처리한 항목', summary['previous_processed_count'])]))
    parts.append('<h2>소스 · 분류 · 소유자 · 원본 위치</h2>')
    parts.append(table(['소스 ID', '카테고리', '소유자 ID', '프로토콜 / 호스트', '원본 루트', '대상 수', '새 복사', '재사용', '이름 변경 복사', '오류'],
        [(s['source_id'], s['category_id'], s['owner_id'], s['protocol'] + ' / ' + str(s['host'] or ''), s['root'], s['target_count'], s['copied_count'], s['reused_count'], s['renamed_copied_count'], s['error_count']) for s in report['sources']]))
    parts.append('<h2>관리 디렉토리 전후 비교</h2><p>용량은 파일 논리 크기 합계(바이트)입니다. 휴지통·심볼릭 링크·복사 임시 파일은 제외합니다. 외부 프로그램의 변경도 전후 차이에 포함될 수 있습니다.</p>')
    parts.append(table(['구분', '파일 수', '하위 디렉토리 수', '파일 용량(bytes)', '볼륨 여유(bytes)', '조회 완전성'],
        [(name, snapshot['file_count'], snapshot['directory_count'], snapshot['total_bytes'], (snapshot.get('volume') or {}).get('free_bytes', ''), snapshot['complete']) for name, snapshot in [('병합 전', before), ('병합 후', after)] if snapshot]))
    if report.get('delta'):
        delta = report['delta']
        parts.append(table(['추가 파일', '제거 파일', '크기·수정시각 변경 파일', '파일 수 증감', '용량 증감(bytes)'], [(delta['added_count'], delta['removed_count'], delta['modified_count'], delta['file_count_change'], delta['total_bytes_change'])]))
    for name, snapshot in [('병합 전 디렉토리 구성', before), ('병합 후 디렉토리 구성', after)]:
        if not snapshot:
            continue
        parts.append('<h2>' + name + '</h2>')
        parts.append(table(['상대 경로', '직접 파일 수', '직접 용량(bytes)', '하위 포함 파일 수', '하위 포함 용량(bytes)'], [(d['path'], d['direct_files'], d['direct_bytes'], d['file_count'], d['total_bytes']) for d in snapshot['directories']]))
        if snapshot['errors']:
            parts.append('<p>조회 오류: ' + escape(' / '.join(snapshot['errors'])) + '</p>')
    parts.append('<h2>이름만 중복되어 새 이름으로 복사한 파일</h2>')
    parts.append(table(['미디어 ID', '원본 위치', '변경 전 예정 경로', '새 저장 경로', '용량(bytes)'], [(o['media_id'], ' / '.join(l.get('path') or l.get('uri', '') for l in o['source_locations']), o.get('original_destination', ''), o.get('destination', ''), o['size_bytes']) for o in report['renamed_files']]))
    if report.get('compact'):
        parts.append('<p>전체 파일을 빠르게 건너뛰었습니다. 파일별 경로는 재사용 기록 TXT에서 확인하세요.</p>')
    parts.append('<h2>이번 실행 처리 내역 (오류·재사용 포함)</h2>')
    parts.append(table(['보관 파일명', '원본 파일명', '소스 ID', '원본 경로', '보관 경로', '처리 결과', '오류'], (
        (Path(o.get('destination', '')).name, o['name'],
         ', '.join(l.get('source_id', '') for l in o['source_locations']),
         ' / '.join(l.get('path') or l.get('uri', '') for l in o['source_locations']),
         o.get('destination', ''), '빠른 건너뛰기' if o.get('fast_skipped') else
         {'reused': '동일 파일 재사용', 'copied': '새 복사', 'error': '오류'}.get(o['status'], o['status']),
         o.get('error', '')) for o in sorted(report['operations'], key=comparison_order))))
    parts.append('<h2>실제로 추가된 파일</h2>')
    parts.append(table(['관리 디렉토리 상대 경로', '용량(bytes)'], [(f['path'], f['size_bytes']) for f in report.get('delta', {}).get('added_files', [])]))
    if report.get('warning'):
        parts.append('<p>' + escape(report['warning']) + '</p>')
    parts.append('</body></html>')
    return ''.join(parts)


class MergeHistory:
    def __init__(self, library, root, resume, progress):
        self.library, self.root, self.progress = library, root, progress
        self.clock = time.monotonic()
        self.report_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ_') + uid()
        self.merge_id = component(resume) if resume else uid()
        self.directory = library.db / 'reports' / 'merges'
        self.operations, self.items, self.previous_count, self.wanted = [], {}, 0, set()
        self.data = {'schema_version': 1, 'report_id': self.report_id, 'merge_id': self.merge_id,
                     'started_at': now(), 'finished_at': None, 'duration_seconds': None, 'status': 'running',
                     'resumed': bool(resume), 'managed_root': str(root), 'db': str(library.db),
                     'source_settings': library.config()['sources'], 'sources': [], 'operations': [], 'renamed_files': []}
        self.data['before'] = directory_snapshot(root, progress)

    def bind(self, state, items):
        self.operations = state['operations']
        self.previous_count = len(self.operations)
        self.items = {i['media_id']: i for i in items}
        self.wanted = set(state['ids']) - {o['media_id'] for o in self.operations}
        self.data['merge_started_at'] = state.get('merge_started_at', self.data['started_at'])
        self.data['scope'] = state.get('scope', 'all')
        self.data['scope_source_id'] = state.get('scope_source_id')
        try:
            prior = self.previous_report()
            if prior:
                path = self.directory / (component(prior['report_id']) + '.txt')
                active = prepare_report(path, 'merge', component(prior['merge_id']))
                if active:
                    self.data.update(previous_archive=active.name, archive_upgraded=active != path)
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
            self.data['archive_warning'] = f'이전 병합 TXT 변환 보류 · {exc}'
        self.save()

    def latest_pointer(self):
        return self.directory / ('.last-txt-' + unchanged_slot(self.data.get('scope_source_id')))

    def previous_report(self):
        # After the first legacy lookup only the current scope's pointer is read.
        pointer = self.latest_pointer()
        source = self.data['scope_source_id']
        if safe_file(pointer):
            info = read_json(pointer)
            if (isinstance(info, dict) and info.get('scope_source_id') == source and
                    safe_file(self.directory / (component(info['report_id']) + '.txt'))):
                return info
        return next((r for r in list_reports(self.library)
                     if r.get('scope_source_id') == source and r.get('status') != 'running'
                     and isinstance(r.get('files'), dict) and r['files'].get('txt')
                     and safe_file(self.directory / (component(r['report_id']) + '.txt'))), None)

    def summarize(self):
        operations = []
        for op in self.operations[self.previous_count:]:
            item = self.items.get(op['media_id'], {})
            operations.append({**op, 'sha256': item.get('sha256', ''), 'name': item.get('name', ''), 'size_bytes': item.get('size_bytes', 0),
                               'source_locations': op.get('source_locations', [dict(l) for l in item.get('locations', []) if l['role'] == 'source'])})
        counts = Counter(op['status'] for op in operations)
        selected = [i for mid, i in self.items.items() if mid in self.wanted]
        summary = {'target_count': len(self.wanted), 'session_target_count': len(self.wanted) + self.previous_count,
                   'previous_processed_count': self.previous_count, 'processed_count': len(operations),
                   'copied_count': counts['copied'], 'reused_count': counts['reused'],
                   'fast_skipped_count': sum(bool(op.get('fast_skipped')) for op in operations),
                   'error_count': counts['error'], 'skipped_count': counts['skipped'],
                   'renamed_copied_count': sum(o.get('renamed', False) and o['status'] == 'copied' for o in operations),
                   'renamed_reused_count': sum(o.get('renamed', False) and o['status'] == 'reused' for o in operations),
                   'copied_bytes': sum(o['size_bytes'] for o in operations if o['status'] == 'copied'),
                   'identical_content_duplicate_count': sum(count - 1 for count in Counter(i['sha256'] for i in selected).values())}
        groups = {}
        source_settings = {s['source_id']: s for s in self.data['source_settings']}
        by_media = {o['media_id']: o for o in operations}
        for item in selected:
            c = item['classification']
            for location in (l for l in item['locations'] if l['role'] == 'source'):
                sid = location.get('source_id', '')
                if self.data.get('scope_source_id') is not None and sid != self.data['scope_source_id']:
                    continue
                key = sid, c['category_id'], c['owner_id']
                if key not in groups:
                    groups[key] = {'source_id': sid, 'category_id': c['category_id'], 'owner_id': c['owner_id'],
                                   'protocol': location['protocol'], 'host': location.get('host'),
                                   'root': source_settings.get(sid, {}).get('root', ''), 'target_count': 0,
                                   'copied_count': 0, 'reused_count': 0, 'renamed_copied_count': 0, 'error_count': 0}
                group = groups[key]
                group['target_count'] += 1
                op = by_media.get(item['media_id'], {})
                for outcome in ('copied', 'reused', 'error'):
                    group[outcome + '_count'] += op.get('status') == outcome
                group['renamed_copied_count'] += op.get('status') == 'copied' and op.get('renamed', False)
        self.data.update(summary=summary, operations=operations, sources=list(groups.values()),
                         renamed_files=[o for o in operations if o.get('renamed') and o['status'] == 'copied'])

    def save(self):
        self.summarize()
        self.directory.mkdir(parents=True, exist_ok=True)
        atomic_text(self.directory / (self.report_id + '.txt'), reuse_log(self.data))
        if self.data.get('compact'):
            self.data.update(operations=[], renamed_files=[])
            for key in ('before', 'after'):
                self.data[key].update(files={}, directories=[])
        atomic_json(self.directory / (self.report_id + '.json'), self.data)
        atomic_text(self.directory / (self.report_id + '.html'), render_html(self.data))
        metadata = {key: self.data[key] for key in ('report_id', 'merge_id', 'started_at', 'finished_at', 'duration_seconds', 'status', 'resumed', 'summary', 'managed_root')}
        metadata.update(scope=self.data.get('scope', 'all'), scope_source_id=self.data.get('scope_source_id'))
        if 'similar_db' in self.data:
            metadata['similar_db'] = self.data['similar_db']
        metadata.update({k: self.data[k] for k in ('previous_archive', 'archive_upgraded', 'archive_warning')
                         if k in self.data})
        metadata['files'] = {format: str(self.directory / (self.report_id + '.' + format)) for format in ('json', 'html', 'txt')}
        metadata['before'] = {k: self.data['before'][k] for k in ('file_count', 'directory_count', 'total_bytes', 'complete')}
        if self.data.get('after'):
            metadata['after'] = {k: self.data['after'][k] for k in ('file_count', 'directory_count', 'total_bytes', 'complete')}
        atomic_json(self.directory / (self.report_id + '.summary.json'), metadata)
        if self.data['status'] != 'running':
            pointer = self.latest_pointer()
            safe_file(pointer)
            atomic_json(pointer, {k: metadata[k] for k in ('report_id', 'merge_id', 'scope_source_id')})
        return metadata

    def finish(self, result):
        self.data['after'] = directory_snapshot(self.root, self.progress)
        before, after = self.data['before'], self.data['after']
        added = after['files'].keys() - before['files'].keys()
        removed = before['files'].keys() - after['files'].keys()
        modified = [key for key in before['files'].keys() & after['files'].keys() if before['files'][key] != after['files'][key]]
        self.data['delta'] = {'added_count': len(added), 'removed_count': len(removed), 'modified_count': len(modified),
                              'file_count_change': after['file_count'] - before['file_count'], 'total_bytes_change': after['total_bytes'] - before['total_bytes'],
                              'complete': before['complete'] and after['complete'],
                              'added_files': [{'path': key, **after['files'][key]} for key in sorted(added)],
                              'removed_files': sorted(removed), 'modified_files': sorted(modified)}
        self.data['compact'] = bool(result.get('unchanged_merge') and not (added or removed or modified))
        if after['complete']:
            from photo_capacity import PhotoSizes, save_profile
            sizes = PhotoSizes()
            for path, info in after['files'].items():
                sizes.add(Path(path), info['size_bytes'])
            try:
                save_profile(self.library.db, sizes.profile('managed'))
            except OSError as exc:
                result['warning'] = result.get('warning', '') + f' 사진 크기 통계 저장 실패 {exc}'
        if 'similar_db' in result:
            self.data['similar_db'] = result['similar_db']
        self.data.update(status=result['status'], finished_at=now(), duration_seconds=round(time.monotonic() - self.clock, 3),
                         warning=result.get('warning'), disk_space=result.get('disk_space'))
        if not self.data['compact']:
            return self.save()
        # Replace only our temporary running report. Full and interrupted histories
        # keep their original IDs and never share this rolling summary slot.
        slot = unchanged_slot([result.get('scope_source_id'), result['content_version']])
        # Rolling summaries must never replace the pre-upgrade TXT.
        if safe_file(self.directory / (slot + '.txt')):
            with (self.directory / (slot + '.txt')).open(encoding='utf-8-sig', errors='replace') as old:
                old.readline(65536)
                if old.readline(65536).strip() != marker('merge'):
                    slot += f'_v{TARGETS["merge"]}'
        old_report = self.report_id
        session_path = self.library.db / 'merges' / (self.merge_id + '.json')
        session = read_json(session_path)
        self.report_id = self.merge_id = slot
        self.data.update(report_id=slot, merge_id=slot)
        session.update(merge_id=slot, history_report_ids=[slot])
        metadata = self.save()
        atomic_json(session_path.with_name(slot + '.json'), session)
        result.update(summary_slot=unchanged_slot(result.get('scope_source_id')), merge_id=slot, plan_id=slot)
        session_path.unlink(missing_ok=True)
        for suffix in ('.json', '.summary.json', '.html', '.txt'):
            (self.directory / (old_report + suffix)).unlink(missing_ok=True)
        return metadata


def list_reports(library):
    reports = []
    for path in (library.db / 'reports' / 'merges').glob('*.summary.json'):
        try:
            report = read_json(path)
            if isinstance(report, dict) and report.get('report_id') and report.get('started_at'):
                reports.append(report)
        except (OSError, ValueError):
            continue
    return sorted(reports, key=lambda r: r['started_at'], reverse=True)


def first_merge_start(library, merge_id, fallback):
    """Recover the earliest timestamp for legacy checkpoints as well as new ones."""
    values = []
    checkpoint = read_json(library.db / 'merges' / (component(merge_id) + '.json'), {})
    if checkpoint.get('merge_started_at'):
        return checkpoint['merge_started_at']
    for directory, pattern in [('jobs', '*.json'), ('reports/merges', '*.summary.json')]:
        for path in (library.db / directory).glob(pattern):
            try:
                value = read_json(path)
                detail = value.get('result') or value.get('progress') or {}
                if value.get('merge_id') == merge_id or detail.get('merge_id') == merge_id:
                    stamp = value.get('started_at') or value.get('created_at')
                    if stamp:
                        values.append(stamp)
            except (ValueError, OSError, AttributeError):
                continue
    return min(values, key=lambda value: datetime.fromisoformat(value)) if values else fallback
