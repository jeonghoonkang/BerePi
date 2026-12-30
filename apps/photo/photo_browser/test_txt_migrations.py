"""Compatibility tests, including an unreleased schema simulated only in memory."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from directory_history import DirectoryHistory
from job_archive import archive_job
from server_control import HISTORY, record_history
from txt_migrations import MigrationError, SCHEMAS, Schema, TARGETS, migrate
from txt_versions import current_txt, prepare_report, revision, TITLES
import test_txt_versions


class MigrationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name).resolve()

    def test_every_released_format_has_a_complete_chain(self):
        self.assertEqual(set(TARGETS), set(SCHEMAS))
        for kind, versions in SCHEMAS.items():
            start = 0 if kind in ('managed', 'managed_row') else 1
            self.assertEqual(sorted(versions), list(range(start, TARGETS[kind] + 1)), kind)
            for v in range(start + 1, TARGETS[kind] + 1):
                self.assertTrue(callable(versions[v].upgrade), (kind, v))

    def test_missing_middle_step_and_failed_intermediate_validation(self):
        stages = []
        def step(fields, context):
            stages.append('first')
            fields['new'] = fields.pop('old')
        def final(fields, context):
            stages.append('last')
            fields['new'] = 'replacement'
        versions = {1: Schema(('id',)), 3: Schema(('new',), upgrade=final)}
        old = {'id': 'ok', 'old': ''}
        with patch.dict(TARGETS, sample=3), patch.dict(SCHEMAS, sample=versions):
            with self.assertRaisesRegex(MigrationError, 'v1 → v2.*미등록'):
                migrate('sample', 1, old)
            versions[2] = Schema(('new',), upgrade=step)
            with self.assertRaisesRegex(MigrationError, 'v1 → v2.*new'):
                migrate('sample', 1, old)
            self.assertEqual(stages, ['first'])
            self.assertEqual(old, {'id':'ok', 'old':''})

    def test_existing_sidecar_upgrades_once_and_preserves_prior_revision(self):
        job = dict(job_id='job', status='completed', kind='scan')
        base = Path(archive_job(self.db, job)['path'])
        base.write_text(base.read_text().replace('Photo Browser TXT · job v2', 'Photo Browser TXT · job v1'))
        v2 = prepare_report(base, 'job', 'job')
        content = v2.read_bytes()
        def add_source(fields, context):
            fields['분류'] = fields['종류']
        v3 = Schema(('작업 ID', '분류'), upgrade=add_source)
        with patch.dict(TARGETS, job=3), patch.dict(SCHEMAS['job'], {3: v3}):
            self.assertEqual(current_txt(base), v2)
            upgraded = prepare_report(base, 'job', 'job')
            self.assertEqual(upgraded, revision(v2, 3))
            self.assertEqual(upgraded.stat().st_mtime_ns, v2.stat().st_mtime_ns + 10**9)
            self.assertEqual(v2.read_bytes(), content)
            self.assertIn('분류: scan', upgraded.read_text())
            self.assertIn(f'TXT 보관 경로: {upgraded}', upgraded.read_text())
            self.assertEqual(prepare_report(base, 'job', 'job'), upgraded)
            self.assertEqual(len(list(base.parent.glob('*.txt'))), 3)

    def test_legacy_visits_and_mixed_versions_preserve_false_and_unknown_fields(self):
        visits = DirectoryHistory(self.db)
        visit = dict(id='old', path=str(self.db), recorded_at='2026-01-01T01:23:45+09:00', extra=0)
        current = dict(visit, id='new', txt_version=2, recursive=True)
        visits.path.write_text(json.dumps(visit) + '\n' + json.dumps(current) + '\n')
        active = revision(visits.path, 2)
        visits.add(self.db)
        self.assertEqual([json.loads(r) for r in active.read_text().splitlines()],
                         [dict(visit, txt_version=2, recursive=False), current])

    def test_future_visit_and_incomplete_server_history_are_not_rewritten(self):
        visits = DirectoryHistory(self.db)
        visits.path.write_text('{"txt_version":98,"new_path":"elsewhere"}\n')
        with self.assertRaisesRegex(MigrationError, 'history.txt 1행.*v98'):
            visits.add(self.db)
        self.assertIn('new_path', visits.path.read_text())
        path = self.db / HISTORY
        path.write_text('{"event":0}\n{"state":"running"}\n')
        with self.assertRaisesRegex(MigrationError, '2행.*instance_id'):
            record_history(self.db, {'event':1})
        self.assertEqual(len(path.read_text().splitlines()), 2)
        self.assertFalse(list(self.db.glob('*.v*.txt')))

    def test_missing_fields_are_filled_only_when_allowed(self):
        path = self.db / 'job-archives' / 'old.txt'
        path.parent.mkdir()
        path.write_text(TITLES['job'] + '\n작업 ID: old\n상태: completed\n종류: \n\n전체 작업 기록 (JSON)\n{}\n')
        new = prepare_report(path, 'job', 'old')
        self.assertIn('시작 시각: 기록 없음', new.read_text())
        self.assertIn('종류: 기록 없음', new.read_text())
        self.assertIn(f'TXT 보관 경로: {new}', new.read_text())


class ScanMigrationTests(unittest.TestCase):
    setUp = test_txt_versions.TextVersionTests.setUp
    legacy = test_txt_versions.TextVersionTests.legacy
    scan = test_txt_versions.TextVersionTests.scan

    def test_ten_column_record_uses_both_steps_then_publishes_one_result(self):
        path = self.legacy(managed=False)
        path.write_text(path.read_text().replace('소요 시간: 0.123초', '소요 시간: ')
                        .replace('종료: 2026-12-24 23:59:59', '종료: 2026-12-25 00:00:04'))
        result = self.scan('next', 'sources')
        text = (path.parent / result['previous_archive']).read_text()
        self.assertIn('소스 간 동일 사진', text)
        self.assertIn('5.000초', text)
        self.assertIn('검사 3  |  DB 3', text)
        self.assertEqual(len(list(path.parent.glob('*-old.txt'))), 2)

    def test_unrecoverable_blank_path_reports_file_row_and_field(self):
        path = self.legacy()
        path.write_text(path.read_text().replace(str(self.managed / '한글.jpg'), ''))
        original = path.read_bytes()
        result = self.scan('next')
        self.assertNotIn('previous_archive', result)
        for detail in (path.name, '1행', 'v1', '파일 경로'):
            self.assertIn(detail, result['archive_warning'])
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse(list(path.parent.glob('*-names-old.txt')))
        self.assertFalse(list(path.parent.glob('*.tmp')))

    def test_future_writer_missing_new_field_cannot_publish_conversion(self):
        old = self.legacy()
        contents = old.read_bytes()
        def upgrade(fields, context):
            fields['필수 추가 필드'] = '값'
        future = Schema(('필수 추가 필드',), upgrade=upgrade)
        with patch.dict(TARGETS, managed=3), patch.dict(SCHEMAS['managed'], {3: future}):
            result = self.scan('future')
        self.assertIn('필수 추가 필드', result['archive_warning'])
        self.assertIn('필수 추가 필드', result['archive_error'])
        self.assertEqual(old.read_bytes(), contents)
        self.assertEqual(list(old.parent.iterdir()), [old])
