from contextlib import closing
import shutil
import sqlite3
import time
import unittest
import unicodedata
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from managed_duplicates import checked_copy, digest, scan_managed
from managed_scan_archive import archive_directory, archive_scan
from similar_photos import SimilarPhotos, Stopped
from test_support import create_app
import test_photo_capacity


class ManagedDuplicatesTests(unittest.TestCase):
    setUp = test_photo_capacity.CapacityTests.setUp
    scan_both = test_photo_capacity.CapacityTests.scan_both
    url = '/api/managed-duplicates'

    def managed_pair(self):
        self.scan_both()
        self.library.merge()
        SimilarPhotos(self.library).scan(['A', 'B'], 100, lambda _: None, lambda: False)
        items = self.library.items()
        keep = Path(self.library.managed_location(items[0])['path'])
        other = keep.with_name('legacy.png')
        shutil.copy2(keep, other)
        self.library.managed_location(items[1])['path'] = str(other)
        self.library.commit(items)
        return keep, other

    def run_managed_scan(self, client, force=False, **options):
        response = client.post(self.url + '/scan', json=dict(force=force, **options), headers={'X-Photo-Browser': '1'})
        self.assertEqual(response.status_code, 202, response.json)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            job = client.get('/api/jobs/' + response.json['job_id']).json
            if job['status'] not in ('queued', 'running', 'stopping'):
                return job['result']
            time.sleep(.01)
        self.fail('관리 사본 검사가 끝나지 않았습니다.')

    def files(self, client, job_id, page=1):
        response = client.get(self.url + '/scan-files', query_string=dict(job_id=job_id, page=page))
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def archive(self, client, job_id):
        return client.post(self.url + '/scan-archives', json={'job_id': job_id},
                           headers={'X-Photo-Browser': '1'})

    def test_full_directory_without_sources_or_search_database(self):
        client = self.app.test_client()
        original = self.managed / 'old' / 'photo.PNG'
        original.parent.mkdir()
        other = self.managed / 'second.png'
        for path in (original, other):
            shutil.copy2(self.image, path)
        (self.managed / 'different.png').write_bytes(b'x' * original.stat().st_size)
        (self.managed / 'unique.jpg').write_bytes(b'abc')
        (self.managed / '.trash').mkdir()
        for path in (self.managed / '.trash' / 'trash.png', self.managed / 'video.mp4'):
            shutil.copy2(original, path)
        (self.managed / 'link.png').symlink_to(self.image)
        (self.managed / 'outside').symlink_to(self.a, target_is_directory=True)

        def scan(force=False):
            with patch('managed_duplicates.exact_rows', side_effect=AssertionError('source lookup')):
                return self.run_managed_scan(client, force, scope='managed')

        first = scan()
        self.assertEqual(first['status'], 'completed', first)
        self.assertEqual((first['total'], first['processed'], first['hashed'], first['unique_size']), (4, 4, 3, 1))
        result = client.get(self.url + '/scan-status', query_string={'result': first['job_id']}).json['result']
        self.assertEqual(result['scope'], 'managed')
        group, = result['groups']
        self.assertEqual({row['path'] for row in group['copies']}, {str(original), str(other)})
        self.assertFalse(any(row['ids'] for row in group['copies']))
        self.assertEqual(result['folders'], [])
        self.assertEqual(client.post(self.url + '/trash', json=dict(scope='managed', sha=group['sha'],
                         copies=group['copies'][:1]), headers={'X-Photo-Browser': '1'}).status_code, 400)
        self.assertTrue(original.exists() and other.exists())
        text = next((self.db / 'managed-duplicate-history').glob('*.txt')).read_text(encoding='utf-8')
        self.assertIn('managed 전체', text)
        self.assertIn('동일 크기 없음', text)
        self.assertIn('DB 연결 미확인', text)
        self.assertFalse(SimilarPhotos(self.library).db.exists())

        self.assertEqual(self.run_managed_scan(client)['total'], 0)
        again = scan()
        self.assertEqual((again['reused'], again['change']), (3, 'unchanged'))
        forced = scan(True)
        self.assertEqual((forced['hashed'], forced['reused'], forced['change']), (4, 0, 'unchanged'))
        runs = client.get(self.url + '/scan-files').json['runs']
        self.assertEqual([run['scope'] for run in runs], ['managed', 'managed', 'sources', 'managed'])
        other.write_bytes(b'z' * original.stat().st_size)
        updated = scan()
        self.assertEqual((updated['groups'], updated['hashed'], updated['change']), (0, 1, 'changed'))

    def test_full_directory_rechecks_registered_copies_for_trash_and_restore(self):
        self.scan_both()
        self.library.merge()
        items = self.library.items()
        keep = Path(self.library.managed_location(items[0])['path'])
        remove = self.managed / 'backup' / keep.name
        remove.parent.mkdir()
        shutil.copy2(keep, remove)
        self.library.managed_location(items[1])['path'] = str(remove)
        self.library.commit(items)
        client = self.app.test_client()

        def post(endpoint, **data):
            return client.post(self.url + endpoint, json=dict(scope='managed', **data),
                               headers={'X-Photo-Browser': '1'})

        with patch('managed_duplicates.exact_rows', side_effect=AssertionError('source lookup')):
            scan = self.run_managed_scan(client, scope='managed')
            result = client.get(self.url + '/scan-status', query_string={'result': scan['job_id']}).json['result']
            group, = result['groups']
            selected = [copy for copy in group['copies'] if copy['path'] == str(remove)]
            self.assertEqual(post('/trash', copies=group['copies'], sha=group['sha']).status_code, 400)
            pair = dict(remove_folder=str(remove.parent), keep_folder=str(keep.parent))
            plan = post('/folder-preview', **pair)
            self.assertEqual(plan.status_code, 200, plan.json)
            self.assertEqual(plan.json['scope'], 'managed')
            keep.write_bytes(b'x' * remove.stat().st_size)
            self.assertEqual(post('/trash', copies=selected, sha=group['sha']).status_code, 400)
            shutil.copy2(remove, keep)
            entry = post('/trash', copies=selected, sha=group['sha'])
            self.assertEqual(entry.status_code, 200, entry.json)
            self.assertTrue(keep.exists())
            self.assertFalse(remove.exists())
            self.assertEqual(self.run_managed_scan(client, scope='managed')['total'], 1)
            self.library.restore(entry.json['trash_id'])
            job = post('/folder-trash', plan_id=plan.json['plan_id'], **pair)
            self.assertEqual(job.status_code, 202)
            for _ in range(500):
                outcome = client.get('/api/jobs/' + job.json['job_id']).json
                if outcome['status'] not in ('queued', 'running'):
                    break
                time.sleep(.01)
            self.assertEqual(outcome['status'], 'completed', outcome)
            self.assertFalse(remove.exists())
            self.library.restore(outcome['result']['trash_id'])
            self.assertEqual(keep.read_bytes(), remove.read_bytes())

    def test_full_directory_reports_actual_duplicates_despite_catalog_mismatch(self):
        self.library.scan('A')
        path = Path(self.library.merge()['operations'][0]['destination'])
        path.write_bytes(b'x' * path.stat().st_size)
        other = path.with_name('another.png')
        shutil.copy2(path, other)
        client = self.app.test_client()
        run = self.run_managed_scan(client, scope='managed')
        result = client.get(self.url + '/scan-status', query_string={'result': run['job_id']}).json['result']
        group, = result['groups']
        self.assertEqual(group['sha'], digest(path))
        self.assertTrue(all(not copy['ids'] for copy in group['copies']))
        rows = self.files(client, run['job_id'])['files']
        self.assertEqual({row['outcome'] for row in rows}, {'hash_mismatch', 'unverified'})

    def test_scope_migration_preserves_source_runs_and_rejects_unknown_scope(self):
        client = self.app.test_client()
        with closing(sqlite3.connect(self.db / 'managed-duplicate-scan.sqlite')) as db:
            db.executescript("""CREATE TABLE scan_runs(job_id TEXT PRIMARY KEY, started_at TEXT NOT NULL,
                                status TEXT NOT NULL, count INTEGER NOT NULL);
                                INSERT INTO scan_runs VALUES ('prior','2026-01-01','completed',0);
                                CREATE TABLE scan_state(key TEXT PRIMARY KEY,value TEXT NOT NULL);""")
        self.assertEqual(client.get(self.url + '/scan-files').json['runs'][0]['scope'], 'sources')
        self.assertEqual(self.run_managed_scan(client, scope='managed')['total'], 0)
        self.assertEqual(client.get(self.url + '/scan-files').json['runs'][1]['scope'], 'sources')
        self.assertEqual(client.post(self.url + '/scan', json=dict(scope='other'),
                                    headers={'X-Photo-Browser': '1'}).status_code, 400)

    def test_text_archives_survive_cache_loss_and_repeat_export(self):
        keep, other = self.managed_pair()
        client = self.app.test_client()
        url = self.url + '/scan-archives'
        first = self.run_managed_scan(client)
        self.assertNotIn('archive_error', first)
        listing = client.get(url).json
        name, = listing['names']
        path = Path(listing['directory']) / name
        original = path.read_text(encoding='utf-8')
        for text in (first['job_id'], '기록 건수: 2', 'KST', str(keep), str(other), 'DB 일치', digest(keep)):
            self.assertIn(text, original)
        self.run_managed_scan(client)
        self.assertEqual(self.archive(client, first['job_id']).json['name'], name)
        self.assertEqual(path.read_text(encoding='utf-8'), original)
        self.assertEqual(self.archive(client, 'unknown').status_code, 400)
        self.assertEqual(client.get(url + '/settings.txt').status_code, 400)
        (self.db / 'managed-duplicate-scan.sqlite').rename(self.db / 'saved.sqlite')
        client = create_app(self.root, self.root, self.db).test_client()
        self.assertEqual(len(client.get(url).json['names']), 2)
        for download in (0, 1):
            with client.get(f'{url}/{name}?download={download}') as result:
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.mimetype, 'text/plain')
                self.assertEqual(result.data, path.read_bytes())
                self.assertEqual('attachment' in result.headers['Content-Disposition'], bool(download))

    def test_archive_compares_names_and_keeps_original_detail_numbers(self):
        when = '2026-12-24T22:31:27+09:00'
        run = dict(started_at=when, job_id='comparison', status='completed', count=7)
        name = '사진 24-02-15 20-26-15 1275.jpg'
        photo = dict(checked_at=when, expected_sha='a'*64, sha='a'*64, expected_size=4242133,
                     ids=['abc', 'def'], method='reused', outcome='matched')
        rows = [
            dict(photo, path='/library/photo_box/' + name),
            dict(photo, path='/library/a/long.jpg', size=123),
            dict(photo, path='/library/b/unique.jpg'),
            dict(photo, path='/library/family/' + unicodedata.normalize('NFD', name)),
            dict(photo, path='/library/b/long.jpg', sha='a'*63 + 'b', outcome='hash_mismatch'),
            dict(photo, path='/library/c/error.png', method=None, outcome='failed', sha=None,
                 expected_size=None, ids=[], error='오류\n상세\t설명'),
            dict(photo, path='/library/' + '경로'*80 + '/error.png'),
        ]
        filename = archive_scan(self.library, run, iter(rows))
        report = (archive_directory(self.library) / filename).read_text(encoding='utf-8')
        self.assertNotIn('\t', report)
        comparison, details = report.split('[2] 파일별 상세 기록')
        self.assertIn('공통 경로  /library', comparison)
        self.assertIn(name + '  |  2개  |  내용 동일', comparison)
        self.assertIn('long.jpg  |  2개  |  내용 다름', comparison)
        self.assertIn('error.png  |  2개  |  내용 확인 불가', comparison)
        self.assertNotIn('unique.jpg', comparison)
        self.assertLess(comparison.index('#0000004'), comparison.index('#0000001'))
        self.assertIn('4,242,133', comparison)
        columns = [line[2:].split(' | ') for line in comparison.splitlines()
                   if line.startswith(('  번호', '  #'))]
        self.assertEqual(len(columns), 9)
        for number, amount, sha, folder in columns:
            widths = [sum(2 if ord(ch) > 127 else 1 for ch in text) for text in (number, amount, sha)]
            self.assertEqual(widths, [8, 16, 15])
        for i, row in enumerate(rows, 1):
            self.assertIn(f'#{i:07d}  ', details)
            self.assertIn(row['path'], details)
        self.assertIn(rows[4]['sha'], details)
        self.assertIn(r'오류\n상세\t설명', details)
        self.assertIn('abc\n  DB 항목 ID', details)

    def test_resave_creates_comparison_beside_old_txt_without_rescanning(self):
        self.managed_pair()
        client = self.app.test_client()
        run = self.run_managed_scan(client)
        directory = archive_directory(self.library)
        new, = directory.glob('*.txt')
        old = new.with_name(new.name.replace('-names-', '-'))
        old.write_text('과거\t검사 기록', encoding='utf-8')
        new.unlink()
        with patch('managed_duplicates.digest', side_effect=AssertionError('unexpected file read')):
            saved = self.archive(client, run['job_id'])
        self.assertEqual(saved.json['name'], new.name)
        self.assertIn('같은 파일명이 없습니다.', new.read_text(encoding='utf-8'))
        self.assertEqual(old.read_text(encoding='utf-8'), '과거\t검사 기록')
        self.assertCountEqual(client.get(self.url + '/scan-archives').json['names'], [old.name, new.name])

    def test_export_failure_keeps_sqlite_and_allows_manual_retry(self):
        self.managed_pair()
        client = self.app.test_client()
        with patch('managed_duplicates.archive_scan', side_effect=OSError('TXT 저장 오류')):
            result = self.run_managed_scan(client)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['archive_error'], 'TXT 저장 오류')
        self.assertEqual(self.files(client, result['job_id'])['count'], 2)
        response = self.archive(client, result['job_id'])
        self.assertEqual(response.status_code, 200, response.json)
        self.assertIn(response.json['name'], client.get(self.url + '/scan-archives').json['names'])

    def test_archive_rejects_running_and_incomplete_history(self):
        self.managed_pair()
        client = self.app.test_client()
        directory = self.db / 'managed-duplicate-history'
        attempts = []

        def interrupt(state):
            if state['status'] == 'running':
                attempts.append(self.archive(client, state['job_id']).status_code)
                raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            scan_managed(self.library, 'unfinished', False, interrupt, lambda: False)
        self.assertEqual(attempts, [400])
        with closing(sqlite3.connect(self.db / 'managed-duplicate-scan.sqlite')) as db:
            db.execute("UPDATE scan_runs SET count=1 WHERE job_id='unfinished'")
            db.commit()
        self.assertEqual(self.archive(client, 'unfinished').status_code, 400)
        self.assertEqual(list(directory.glob('*')), [])

    def test_file_history_survives_new_scans_and_restart(self):
        keep, other = self.managed_pair()
        client = self.app.test_client()
        self.assertEqual(client.get(self.url + '/scan-files').json['runs'], [])
        first = self.run_managed_scan(client)
        other.write_bytes(b'x' * other.stat().st_size)
        second = self.run_managed_scan(client)
        client = create_app(self.root, self.root, self.db).test_client()
        runs = client.get(self.url + '/scan-files').json['runs']
        self.assertEqual([run['job_id'] for run in runs], [second['job_id'], first['job_id']])
        self.assertEqual([run['count'] for run in runs], [2, 2])
        old = self.files(client, first['job_id'])['files']
        self.assertEqual({row['path'] for row in old}, {str(keep), str(other)})
        for row in old:
            self.assertEqual((row['method'], row['outcome']), ('hashed', 'matched'))
            self.assertEqual(row['sha'], row['expected_sha'])
            self.assertTrue(row['ids'] and row['checked_at'])
        current = {row['path']: row for row in self.files(client, second['job_id'])['files']}
        self.assertEqual(current[str(keep)]['method'], 'reused')
        changed = current[str(other)]
        self.assertEqual((changed['outcome'], changed['method']), ('hash_mismatch', 'hashed'))
        self.assertNotEqual(changed['sha'], changed['expected_sha'])
        other.write_bytes(b'')
        third = self.run_managed_scan(client)
        self.assertIn('size_mismatch', [row['outcome'] for row in self.files(client, third['job_id'])['files']])

    def test_file_pages_and_interrupted_checkpoint(self):
        client = self.app.test_client()
        copies = [dict(path=str(self.managed / f'사진 {i}.jpg'), ids=[str(i)]) for i in range(102)]
        pending = [dict(copies=copies, sha='a' * 64, size=10)]
        with patch('managed_duplicates.candidates', return_value=pending):
            complete = self.run_managed_scan(client)
            def interrupt(state):
                if state['processed'] == 100:
                    raise KeyboardInterrupt
            with self.assertRaises(KeyboardInterrupt):
                scan_managed(self.library, 'partial', False, interrupt, lambda: False)
            self.run_managed_scan(client)
        runs = client.get(self.url + '/scan-files').json['runs']
        self.assertEqual((runs[1]['status'], runs[1]['count']), ('interrupted', 100))
        first = self.files(client, complete['job_id'])
        second = self.files(client, complete['job_id'], 2)
        self.assertEqual((first['count'], len(first['files']), len(second['files'])), (102, 100, 2))
        self.assertEqual([row['path'] for row in first['files'] + second['files']], [c['path'] for c in copies])
        partial = self.files(client, 'partial')
        self.assertEqual(len(partial['files']), 100)
        self.assertTrue(all(row['outcome'] == 'unavailable' for row in partial['files']))
        directory = self.db / 'managed-duplicate-history'
        txt, = directory.glob('*' + complete['job_id'] + '.txt')
        text = txt.read_text(encoding='utf-8')
        self.assertIn('기록 건수: 102', text)
        self.assertIn(copies[-1]['path'], text)
        response = self.archive(client, 'partial')
        self.assertEqual(response.status_code, 200, response.json)
        text = (directory / response.json['name']).read_text(encoding='utf-8')
        self.assertIn('상태: 중단', text)
        self.assertIn('기록 건수: 100', text)
        self.assertNotIn(copies[-1]['path'], text)
        for job_id, page in [('partial', 2), ('missing', 1), ('partial', 0), ('partial', 'x')]:
            response = client.get(self.url + '/scan-files', query_string=dict(job_id=job_id, page=page))
            self.assertEqual(response.status_code, 400)

    def test_stopped_scan_saves_partial_page_before_next_scan(self):
        self.managed_pair()
        client = self.app.test_client()
        calls = []

        def stop_second(value, *args):
            if calls:
                raise Stopped
            calls.append(value)
            return checked_copy(value, *args)

        with patch('managed_duplicates.checked_copy', side_effect=stop_second):
            partial = self.run_managed_scan(client)
        self.assertEqual((partial['status'], partial['processed']), ('stopped', 1))
        txt, = (self.db / 'managed-duplicate-history').glob('*.txt')
        self.assertIn('상태: 중지', txt.read_text(encoding='utf-8'))
        self.assertEqual(self.run_managed_scan(client)['reused'], 1)
        self.assertEqual([row['path'] for row in self.files(client, partial['job_id'])['files']], calls)

    def test_managed_scan_persists_counts_and_only_hashes_changed_copies(self):
        keep, other = self.managed_pair()
        client = self.app.test_client()
        first = self.run_managed_scan(client)
        self.assertEqual((first['status'], first['change']), ('completed', 'first'))
        self.assertEqual((first['total'], first['processed'], first['hashed'], first['reused']), (2, 2, 2, 0))
        self.assertIn('elapsed_ms', first)

        client = create_app(self.root, self.root, self.db).test_client()
        history = client.get(self.url + '/scan-status').json
        self.assertEqual(history['last_complete'], first)
        with patch('managed_duplicates.digest', wraps=digest) as hasher:
            unchanged = self.run_managed_scan(client)
            hasher.assert_not_called()
        self.assertEqual((unchanged['change'], unchanged['processed'], unchanged['reused']), ('unchanged', 2, 2))
        result = client.get(self.url + '/scan-status', query_string={'result': unchanged['job_id']}).json
        self.assertEqual(len(result['result']['groups']), 1)

        other.write_bytes(b'x' * other.stat().st_size)
        with patch('managed_duplicates.digest', wraps=digest) as hasher:
            changed = self.run_managed_scan(client)
            self.assertEqual([call.args[0] for call in hasher.call_args_list], [other])
        self.assertEqual((changed['change'], changed['hashed'], changed['reused'], changed['excluded']),
                         ('changed', 1, 1, 1))
        result = client.get(self.url + '/scan-status', query_string={'result': changed['job_id']}).json
        self.assertEqual(result['result']['groups'], [])
        refreshed = self.run_managed_scan(client, force=True)
        self.assertEqual((refreshed['change'], refreshed['hashed'], refreshed['reused']), ('unchanged', 2, 0))
        self.assertTrue(keep.is_file())

    def test_unreadable_copy_keeps_last_complete_scan(self):
        _, other = self.managed_pair()
        client = self.app.test_client()
        complete = self.run_managed_scan(client)

        def inaccessible(value, *args):
            if value == str(other):
                raise PermissionError('관리 사본을 읽을 수 없습니다.')
            return checked_copy(value, *args)

        with patch('managed_duplicates.checked_copy', side_effect=inaccessible):
            partial = self.run_managed_scan(client)
        self.assertEqual((partial['status'], partial['processed'], partial['total'], partial['failed']),
                         ('failed', 1, 2, 1))
        self.assertIsNone(partial['change'])
        history = client.get(self.url + '/scan-status').json
        self.assertEqual(history['latest'], partial)
        self.assertEqual(history['last_complete'], complete)
        rows = self.files(client, partial['job_id'])['files']
        self.assertEqual(len(rows), partial['processed'] + partial['failed'])
        failure, = [row for row in rows if row['outcome'] == 'failed']
        self.assertEqual(failure['path'], str(other))
        self.assertIn('읽을 수 없습니다', failure['error'])
        txt, = (self.db / 'managed-duplicate-history').glob('*' + partial['job_id'] + '.txt')
        self.assertIn(failure['error'], txt.read_text(encoding='utf-8'))

    def test_interrupted_scan_is_never_reported_as_completed(self):
        self.managed_pair()
        client = self.app.test_client()
        complete = self.run_managed_scan(client)
        with patch('managed_duplicates.checked_copy', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            scan_managed(self.library, 'interrupted', False, lambda _: None, lambda: False)
        history = client.get(self.url + '/scan-status').json
        self.assertEqual(history['latest']['status'], 'interrupted')
        self.assertEqual(history['latest']['processed'], 0)
        self.assertEqual(history['last_complete'], complete)
        self.assertEqual(self.files(client, 'interrupted')['files'], [])

    def test_search_select_and_restore(self):
        original = self.scan_both()
        self.library.merge()
        client = self.app.test_client()
        def groups():
            return client.get(self.url).get_json()['groups']
        def remove(copies):
            return client.post(self.url + '/trash', json=dict(sha=group['sha'], copies=copies),
                               headers={'X-Photo-Browser': '1'})

        self.assertEqual(groups(), [])
        SimilarPhotos(self.library).scan(['A', 'B'], 100, lambda _: None, lambda: False)
        self.assertEqual(groups(), [])  # Two DB entries share one physical path.
        items = self.library.items()
        keep = Path(self.library.managed_location(items[0])['path'])
        other = keep.with_name('legacy.png')
        shutil.copy2(keep, other)
        self.library.managed_location(items[1])['path'] = str(other)
        self.library.commit(items)
        group, = groups()
        copies = group['copies']
        self.assertEqual({c['path'] for c in copies}, {str(keep), str(other)})
        selected = [c for c in copies if c['path'] == str(other)]
        self.assertEqual(remove(copies).status_code, 400)
        keep.write_bytes(b'x' * other.stat().st_size)
        self.assertEqual(remove(selected).status_code, 400)
        self.assertTrue(other.exists())
        shutil.copy2(other, keep)
        result = remove(selected)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.json['moved'], 1)
        self.assertFalse(other.exists())
        self.assertEqual(keep.read_bytes(), original.read_bytes())
        self.assertEqual(groups(), [])
        self.library.restore(result.json['trash_id'])
        self.assertEqual(groups(), [group])

    def test_folder_preview_revalidates_and_moves_only_matching_copies(self):
        second_image = self.a / 'second.png'
        Image.new('RGB', (40, 30), 'blue').save(second_image)
        shuffled_name = self.b / 'another-name.png'
        shutil.copy2(second_image, shuffled_name)
        unique_source = self.b / 'unique.png'
        Image.new('RGB', (40, 30), 'green').save(unique_source)
        original = self.scan_both()
        SimilarPhotos(self.library).scan(['A', 'B'], 100, lambda _: None, lambda: False)
        self.library.merge()

        keep_folder, remove_folder = self.managed / 'first', self.managed / 'second'
        items = self.library.items()
        managed_pairs = []
        unique_copy = None
        for item in items:
            if item['classification']['category_id'] != 'second':
                continue
            location = self.library.managed_location(item)
            path = Path(location['path'])
            if path.is_relative_to(remove_folder):
                unique_copy = path
                continue
            remove = (remove_folder / path.relative_to(keep_folder)).with_name('copy-' + path.name)
            remove.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, remove)
            location['path'] = str(remove)
            managed_pairs.append((path, remove))
        self.assertEqual(len(managed_pairs), 2)
        self.assertIsNotNone(unique_copy)
        self.library.commit(items)

        client = self.app.test_client()
        def post(endpoint, data):
            return client.post(self.url + endpoint, json=data, headers={'X-Photo-Browser': '1'})

        def apply(plan_id, expected_status):
            response = post('/folder-trash', dict(pair, plan_id=plan_id))
            self.assertEqual(response.status_code, 202, response.json)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                job = client.get('/api/jobs/' + response.json['job_id']).json
                if job['status'] in ('completed', 'failed'):
                    self.assertEqual(job['status'], expected_status, job)
                    return job
                time.sleep(.01)
            self.fail('일괄 이동 작업이 끝나지 않았습니다.')

        pair = dict(remove_folder=str(remove_folder), keep_folder=str(keep_folder))
        folders = client.get(self.url).json['folders']
        suggestion = next(folder for folder in folders if all(folder[key] == value for key, value in pair.items()))
        self.assertEqual((suggestion['files'], suggestion['groups']), (2, 2))
        self.assertEqual(suggestion['bytes'], sum(remove.stat().st_size for _, remove in managed_pairs))
        self.assertEqual(post('/folder-preview', dict(pair, keep_folder=str(self.a))).status_code, 400)
        preview = post('/folder-preview', pair)
        self.assertEqual(preview.status_code, 200, preview.json)
        self.assertEqual({row['remove']['path'] for row in preview.json['matches']},
                         {str(remove) for _, remove in managed_pairs})
        self.assertEqual({row['keep']['path'] for row in preview.json['matches']},
                         {str(keep) for keep, _ in managed_pairs})

        keep, remove = managed_pairs[0]
        keep.write_bytes(b'x' * remove.stat().st_size)
        failed = apply(preview.json['plan_id'], 'failed')
        self.assertIn('변경되었습니다', failed['error'])
        self.assertTrue(all(path.is_file() for _, path in managed_pairs))
        shutil.copy2(remove, keep)

        result = apply(preview.json['plan_id'], 'completed')['result']
        self.assertEqual(result['moved'], 2)
        for keep, remove in managed_pairs:
            self.assertTrue(keep.is_file())
            self.assertFalse(remove.exists())
        for path in (unique_copy, self.image, original, second_image, shuffled_name, unique_source):
            self.assertTrue(path.is_file())
        self.library.restore(result['trash_id'])
        self.assertTrue(all(keep.read_bytes() == remove.read_bytes() for keep, remove in managed_pairs))

    def test_missing_before_merge_and_after_file_change(self):
        original = self.scan_both()
        client = self.app.test_client()
        def report():
            response = client.get(self.url + '/missing')
            self.assertEqual(response.status_code, 200)
            return response.get_json()

        self.assertEqual(report(), dict(compared=0, groups=[]))
        SimilarPhotos(self.library).scan(['A', 'B'], 100, lambda _: None, lambda: False)
        group, = report()['groups']
        self.assertEqual(group['reason'], '활성 관리 경로 미등록')
        self.assertEqual({(row['source'], row['path']) for row in group['sources']},
                         {('A', str(self.image)), ('B', str(original))})
        result = self.library.merge()
        self.assertEqual(report(), dict(compared=1, groups=[]))
        path = Path(result['operations'][0]['destination'])
        path.write_bytes(b'x' * path.stat().st_size)
        self.assertEqual(report()['groups'][0]['reason'], '등록된 사본의 내용이 다름')
        path.unlink()
        self.assertEqual(report()['groups'][0]['reason'], '사본 파일 없음')
        path.symlink_to(original)
        self.assertEqual(report()['groups'][0]['unchecked'], [str(path)])
