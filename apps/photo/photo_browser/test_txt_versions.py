"""Upgrade fixtures use only private, temporary databases and media."""
import json
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import test_photo_capacity
from job_archive import archive_job
from library import atomic_json
from managed_duplicates import scan_managed
from managed_scan_archive import archive_directory, COLUMNS, SIZED_COLUMNS
from test_support import create_app
from txt_versions import marker, revision, TITLES


class TextVersionTests(unittest.TestCase):
    setUp = test_photo_capacity.CapacityTests.setUp

    def legacy(self, stamp='20261224-235959', identifier='old', managed=True):
        directory = archive_directory(self.library)
        directory.mkdir(exist_ok=True)
        path = directory / f'{stamp}-{identifier}.txt'
        date = '2026-12-24 23:59:59 KST'
        photo = str(self.managed / '한글.jpg')
        lines = [TITLES['managed']]
        if managed:
            lines.append('검사 범위: managed 전체')
            row = ['1', date, '동일 크기 없음', '-', photo, '3', '-', '', '-', '-', '']
        else:
            row = ['1', date, 'DB 일치', '계산', photo, '3', 'id', 'a'*64, 'a'*64, '']
        lines.extend([f'작업 ID: {identifier}', '시작: ' + date, '상태: 완료 (completed)', '기록 건수: 1',
                      '종료: ' + date, '소요 시간: 0.123초',
                      '대상: 1 · 확인: 1 · 해시 계산: 0 · 재사용: 0 · 제외: 0 · 오류: 0', '',
                      '\t'.join(SIZED_COLUMNS if managed else COLUMNS), '\t'.join(row)])
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        return path

    def scan(self, job, scope='managed'):
        self.managed.mkdir(exist_ok=True)
        return scan_managed(self.library, job, False, lambda _: None, lambda: False, scope=scope)

    def test_lazy_by_scope_midnight_and_reuse_without_old_cache(self):
        old = self.legacy()
        original = old.read_bytes()
        other = self.legacy('20261225-000001', 'sources', False)
        self.legacy('20261221-000000', 'older')
        self.app.test_client().get('/api/managed-duplicates/scan-archives')
        self.assertEqual(len(list(old.parent.glob('*.txt'))), 3)
        self.managed.mkdir(exist_ok=True)
        (self.managed / '한글.jpg').write_bytes(b'abc')
        result = self.scan('first')
        active = old.parent / '20261225-000000-names-old.txt'
        self.assertEqual(result.get('previous_archive'), active.name, result)
        self.assertTrue(result['archive_upgraded'])
        self.assertEqual(result['archive_change'], 'unchanged')
        self.assertEqual(old.read_bytes(), original)
        self.assertEqual(active.stat().st_mtime_ns, old.stat().st_mtime_ns + 10**9)
        for value in ('[1] 같은 파일명 비교', '[2] 파일별 상세 기록', '한글.jpg', '23:59:59 KST', '0.123초'):
            self.assertIn(value, active.read_text())
        self.assertEqual(len(list(old.parent.glob('*.txt'))), 5)
        with patch('managed_scan_archive.legacy_rows', side_effect=AssertionError):
            second = self.scan('second')
        self.assertEqual(second['previous_archive'], result['archive_name'])
        self.assertFalse(second['archive_upgraded'])
        self.assertEqual(second['archive_change'], 'unchanged')
        third = self.scan('third', 'sources')
        converted = other.parent / third['previous_archive']
        self.assertEqual(converted.name, '20261225-000002-names-sources.txt')
        self.assertIn('a'*64, converted.read_text())
        self.assertEqual(len(list(old.parent.glob('*names-older.txt'))), 0)

    def test_incomplete_rows_and_unknown_versions_do_not_publish(self):
        for i, (before, after) in enumerate((('기록 건수: 1', '기록 건수: 2'),
                                             ('검사 범위:', 'Photo Browser TXT · managed v99\n검사 범위:'))):
            path = self.legacy(f'20991224-23595{i}', f'broken{i}')
            path.write_text(path.read_text().replace(before, after))
            before_bytes = path.read_bytes()
            result = self.scan(f'run{i}')
            self.assertEqual(result['status'], 'completed')
            self.assertIn('archive_warning', result)
            self.assertEqual(path.read_bytes(), before_bytes)
            self.assertFalse(list(path.parent.glob(f'*-names-broken{i}.txt')))
            self.assertFalse(list(path.parent.glob('*.tmp')))

    @staticmethod
    def remove_version(path, kind):
        path.write_text(path.read_text().replace(marker(kind) + '\n', ''))
        return path.read_bytes()

    def test_archived_job_migrates_only_on_matching_launch(self):
        for source in ('A', 'B'):
            job = dict(job_id='old' + source, kind='scan', source_id=source, status='completed',
                       created_at='2026-11-02T00:00:00+00:00', result=dict(processed=123))
            job['archive'] = archive_job(self.db, job)
            atomic_json(self.db / 'jobs' / (job['job_id'] + '.json'), job)
            original = Path(job['archive']['path'])
            content = self.remove_version(original, 'job')
        old = original.with_name('oldA.txt')
        converted = revision(old)
        client = create_app(self.root, self.root, self.db).test_client()
        self.assertFalse(converted.exists())
        response = client.post('/api/scan', json=dict(source_id='A'), headers={'X-Photo-Browser':'1'})
        self.assertEqual(response.status_code, 202)
        for _ in range(250):
            status = client.get('/api/jobs/' + response.json['job_id']).json
            if status['status'] in ('failed', 'completed'):
                break
            time.sleep(.02)
        self.assertEqual(status['status'], 'completed', status)
        self.assertEqual(status.get('previous_archive'), str(converted))
        self.assertEqual(client.get('/api/jobs/oldA').json['archive']['path'], str(converted))
        self.assertEqual(converted.stat().st_mtime_ns, old.stat().st_mtime_ns + 10**9)
        self.assertIn('처리 개수: 123', converted.read_text())
        self.assertNotIn(marker('job'), old.read_text())
        self.assertEqual(original.read_bytes(), content)
        self.assertFalse(revision(original).exists())

    def test_merge_defers_until_real_execution_and_preserves_compact_details(self):
        self.library.scan('A')
        self.library.merge(source_id='A')
        info = self.library.merge(source_id='A')['history_report']
        path = Path(info['files']['txt'])
        path.write_text(''.join(l for l in path.read_text().splitlines(True) if not l.startswith('기준 TXT')))
        original = self.remove_version(path, 'merge')
        newer = revision(path)
        self.library.merge(preview=True, source_id='A')
        self.assertFalse(newer.exists())
        report = self.library.merge(source_id='A')['history_report']
        self.assertEqual(report.get('previous_archive'), newer.name, report)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(newer.stat().st_mtime_ns, path.stat().st_mtime_ns + 10**9)
        self.assertIn(str(self.image), newer.read_text())
        with self.app.test_client().get('/api/merge-reports/' + info['report_id'] + '/txt') as response:
            self.assertEqual(response.data, newer.read_bytes())

    def test_aligned_unversioned_report_is_migrated_once(self):
        first = self.scan('aligned')
        folder = archive_directory(self.library)
        old = folder / first['archive_name']
        old.write_text(''.join(line for line in old.read_text().splitlines(True)
                               if not line.startswith(marker('managed')) and '목록 지문' not in line))
        original = old.read_bytes()
        result = self.scan('after')
        self.assertTrue(result.get('archive_upgraded'), result)
        self.assertEqual(old.read_bytes(), original)
        baseline = folder / result['previous_archive']
        self.assertIn(marker('managed'), baseline.read_text())
        self.assertEqual(baseline.read_text().split('[1]')[1], old.read_text().split('[1]')[1])
        self.assertEqual(self.scan('last')['previous_archive'], result['archive_name'])
        self.assertEqual(len(list(folder.glob('*.txt'))), 4)

    def test_server_and_directory_histories_only_on_own_write(self):
        from directory_history import DirectoryHistory
        from server_control import history, record_history, HISTORY
        visit = DirectoryHistory(self.db)
        server = self.db / HISTORY
        server.write_text('{"event":1}\n')
        first = dict(id='old', path=str(self.a), recursive=False, recorded_at='2026-11-02T00:00:00+00:00')
        visit.path.write_text(json.dumps(first) + '\n')
        self.assertEqual(visit.entries()[0], [first])
        self.assertEqual(history(self.db), [{'event': 1}])
        self.assertFalse(list(self.db.glob('*.v*.txt')))
        for path, write in [(visit.path, lambda: visit.add(self.b)),
                            (server, lambda: record_history(self.db, {'event':2}))]:
            original = path.read_bytes()
            mtime = path.stat().st_mtime_ns
            active = revision(path)
            self.assertFalse(active.exists())
            write()
            self.assertEqual(active.stat().st_mtime_ns, mtime + 10**9)
            self.assertEqual(json.loads(active.read_text()), dict(json.loads(original), txt_version=2))
            self.assertEqual(path.read_text().splitlines()[0], active.read_text().strip())
            backup, = path.parent.glob(path.stem + '.v1.*.txt')
            self.assertEqual(backup.read_bytes(), original)
            write()
            self.assertEqual(len(list(path.parent.glob(path.stem + '.v2.*.txt'))), 1)
            self.assertEqual(len(path.read_text().splitlines()), 3)

    def test_wrong_sidecar_never_overwritten_or_used(self):
        job = dict(job_id='old', kind='scan', source_id='A', status='completed')
        path = Path(archive_job(self.db, job)['path'])
        old = self.remove_version(path, 'job')
        sidecar = revision(path)
        sidecar.write_text('unrelated')
        with self.assertRaises(ValueError):
            archive_job(self.db, job)
        self.assertEqual(path.read_bytes(), old)
        self.assertEqual(sidecar.read_text(), 'unrelated')

    def test_explicit_reexport_uses_same_conversion_and_keeps_both_files(self):
        run = self.scan('manual')
        folder = archive_directory(self.library)
        original = folder / run['archive_name']
        old = self.remove_version(original, 'managed')
        client = self.app.test_client()
        names = [client.post('/api/managed-duplicates/scan-archives', json=dict(job_id='manual'),
                             headers={'X-Photo-Browser': '1'}).json['name'] for _ in range(2)]
        self.assertEqual(names[0], names[1])
        self.assertNotEqual(names[0], original.name)
        self.assertEqual(original.read_bytes(), old)
        self.assertEqual((folder / names[0]).stat().st_mtime_ns, original.stat().st_mtime_ns + 10**9)
        self.assertEqual(self.scan('next')['previous_archive'], names[0])
