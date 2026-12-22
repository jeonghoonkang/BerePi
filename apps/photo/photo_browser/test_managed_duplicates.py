from contextlib import closing
import shutil
import sqlite3
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from managed_duplicates import checked_copy, digest, scan_managed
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

    def run_managed_scan(self, client, force=False):
        response = client.post(self.url + '/scan', json={'force': force}, headers={'X-Photo-Browser': '1'})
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
