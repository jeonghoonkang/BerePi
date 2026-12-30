import errno
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from scan_engine import local_media_files
from similar_photos import SOURCE_SCOPE, SimilarPhotos, signature
from test_support import create_app


class SimilarTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.app = create_app(self.root, self.root, self.root / 'db')
        self.library = self.app.extensions['photo_library']
        sources = []
        for name in ('a', 'b'):
            folder = self.root / name
            folder.mkdir()
            sources.append(dict(source_id=name, root=str(folder)))
        self.library.save_config(dict(managed_root=str(self.root / 'managed'), sources=sources))
        self.store = SimilarPhotos(self.library)
        self.client = self.app.test_client()

    def image(self, name, color='red', extra=0):
        file = self.root / name
        Image.new('RGB', (48, 40), color).save(file, compress_level=0)
        with file.open('ab') as out:
            out.write(b'x' * extra)
        return file

    def scan(self, limit=50000, ids=None, progress=lambda p: None, stopped=lambda: False):
        return self.store.scan(ids or ['a'], limit, progress, stopped)

    def page(self, history=False):
        return self.store.page([], 0, history)

    def post(self, route, data):
        return self.client.post('/api/similar/' + route, json=data, headers={'X-Photo-Browser': '1'})

    def test_progress_across_batches_and_current_file(self):
        for i in range(3):
            self.image(f'a/{i}.png')
        self.scan(1)
        events = []
        compare = self.store.compare
        def inspect(db, scope, entry, *args):
            current = events[-1]
            self.assertEqual(current['current'], entry['path'])
            self.assertEqual((current['processed'], current['total']), (0, 1))
            self.assertEqual((current['unchanged'], current['found']), (1, 3))
            return compare(db, scope, entry, *args)
        with patch.object(self.store, 'compare', side_effect=inspect):
            result = self.scan(1, progress=events.append)
        self.assertEqual((result['processed'], result['remaining']), (1, 1))
        self.assertNotIn('current', result)
        self.scan()
        done = self.scan()
        self.assertEqual((done['unchanged'], done['found'], done['total']), (3, 3, 0))

    def test_saved_remaining_by_selection_and_auto_resume(self):
        for i in range(6):
            self.image(f'a/{i}.png', extra=i)
        self.scan(2)
        self.assertEqual(self.client.get('/api/similar').json['remaining'], 4)
        self.assertIsNone(self.store.page(['b'], 0, False)['remaining'])
        values = {}
        stopped = self.store.scan(['a'], 2, values.update, lambda: values.get('processed') == 2,
                                  auto_continue=True)
        self.assertEqual(stopped['status'], 'stopped')
        self.assertEqual(self.page()['remaining'], 2)
        with patch('similar_photos.local_media_files', wraps=local_media_files) as inventory:
            result = self.store.scan(['a'], 1, values.update, lambda: False, auto_continue=True)
        inventory.assert_called_once()
        self.assertEqual((result['unchanged'], result['processed'], result['remaining']), (4, 2, 0))
        self.assertEqual(self.page()['remaining'], 0)

    def test_incremental_same_size_only_and_multiple_sources(self):
        self.image('a/1.png')
        self.image('a/2.png', extra=2)
        self.image('b/3.png')
        with patch('similar_photos.describe', side_effect=AssertionError('no size collision')):
            self.assertEqual(self.scan()['found'], 2)
        self.image('a/4.png', (251, 1, 1))
        self.image('a/5.png', 'blue')
        first = self.scan(1)
        self.assertEqual((first['remaining'], first['unchanged']), (1, 2))
        self.assertEqual(self.scan()['processed'], 1)
        group, = self.page()['groups']
        self.assertFalse(group['exact'])
        self.assertEqual({Path(m['path']).name for m in group['items']}, {'1.png', '4.png'})
        with patch('similar_photos.describe', side_effect=AssertionError('cached')):
            self.assertEqual(self.scan()['processed'], 0)
        self.scan(ids=['b', 'a'])
        group, = self.page()['groups']
        self.assertEqual(len(group['items']), 3)
        for item in group['items']:
            self.assertIsNone(item['copy'])
        self.assertEqual(self.scan(ids=['a', 'b'])['processed'], 0)
        self.assertTrue(self.store.db.is_relative_to(self.root / 'similar_find' / 'similar_db'))
        self.image('a/4.png', 'green')
        self.assertEqual(self.scan(ids=['a', 'b'])['processed'], 1)
        self.assertTrue(self.page()['groups'][0]['exact'])
        self.assertEqual(self.store.page(['a'], 0, False)['total'], 0)

    def test_cross_source_only_and_single_source_internal_matches(self):
        self.image('a/1.png')
        self.image('a/2.png')
        self.image('b/unrelated.png', extra=1)
        ids = ['a', 'b']
        with patch('similar_photos.describe', side_effect=AssertionError('same source')):
            self.assertEqual(self.scan(ids=ids)['matched'], 0)
        self.assertEqual(self.page()['total'], 0)
        self.assertFalse(self.store.copies.exists())
        third = self.image('b/3.png')
        self.assertEqual(self.scan(ids=ids)['processed'], 1)
        first, second, other = self.page()['groups'][0]['items']
        self.assertEqual([first['source'], second['source'], other['source']], ['a', 'a', 'b'])
        payload = dict(source_ids=ids, id=first['id'], keep=second['id'], confirm_path=first['path'])
        self.assertEqual(self.post('remove', payload).status_code, 400)
        third.unlink()
        self.scan(ids=ids)
        self.assertEqual(self.page()['total'], 0)
        self.scan(ids=['a'])
        self.assertEqual(self.page()['total'], 1)

    def test_legacy_managed_results_and_checkpoints_are_not_reused(self):
        source = self.image('a/file.png')
        managed = self.root / 'managed'
        managed.mkdir(exist_ok=True)
        target = self.image('managed/file.png')
        _, scope = self.store.selection(['a'])
        legacy = scope.removeprefix(SOURCE_SCOPE)
        with self.store.connect() as db:
            for path, origin in [(source, 'a'), (target, '@managed')]:
                sig, size = signature(path)
                photo = self.store.register(db, dict(path=str(path), signature=sig, size=size))
                self.store.feature(db, photo)
                db.execute('INSERT INTO members VALUES(?,?,?,?,?)', (legacy, photo['id'], origin, size, 'old'))
            db.execute('INSERT INTO settings VALUES(?,?)', ('remaining:' + legacy, '23'))
        page = self.store.page(['a'], 0, False)
        self.assertIsNone(page['remaining'])
        self.assertEqual(page['total'], 0)
        result = self.scan()
        self.assertEqual((result['found'], result['processed'], result['matched']), (1, 1, 0))
        self.assertEqual(self.page()['total'], 0)
        self.assertFalse(self.store.copies.exists())
        with self.store.connect() as db:
            db.execute("UPDATE photos SET deleted='2026-01-01' WHERE path=?", (str(source),))
        self.assertEqual(self.page(history=True)['total'], 1)
        # A pre-upgrade deletion has only a legacy membership.
        with self.store.connect() as db:
            db.execute("DELETE FROM members WHERE scope=?", (scope,))
        old, = self.page(history=True)['groups']
        self.assertEqual([m['source'] for m in old['items']], ['a'])

    def test_delete_only_confirmed_original_preserves_backup_and_last_original(self):
        for i in range(3):
            self.image(f'a/{i}.png')
        self.scan()
        first, second, last = self.page()['groups'][0]['items']
        payload = dict(source_ids=['a'], id=first['id'], keep=second['id'], confirm_path=first['path'])
        self.assertEqual(self.post('remove', dict(payload, keep=first['id'])).status_code, 400)
        self.assertEqual(self.post('remove', dict(payload, confirm_path=last['path'])).status_code, 400)
        before = Path(first['path']).stat()
        result = self.post('remove', payload)
        self.assertEqual(result.status_code, 200)
        trash_file = Path(result.json['copy'])
        self.assertEqual(trash_file.parent, self.store.trash)
        self.assertEqual(trash_file.stat().st_ino, before.st_ino)
        self.assertFalse(self.store.copies.exists())
        with self.client.get('/api/similar/' + first['id'] + '/file') as response:
            self.assertEqual(response.data, trash_file.read_bytes())
        self.assertFalse(Path(first['path']).exists())
        self.assertTrue(Path(second['path']).exists())
        self.assertEqual(self.post('remove', payload).status_code, 400)
        self.assertEqual(self.post('remove', dict(payload, id=last['id'], confirm_path=last['path'])).status_code, 200)
        self.assertEqual(self.scan()['processed'], 0)
        self.assertEqual(self.page()['total'], 0)
        self.assertEqual(self.page(True)['total'], 1)
        self.assertEqual(self.post('remove', dict(payload, id=second['id'], keep=last['id'],
                                                  confirm_path=second['path'])).status_code, 400)
        self.assertTrue(Path(second['path']).is_file())

    def test_fail_closed_if_original_or_backup_changed(self):
        a = self.image('a/1.png')
        b = self.image('a/2.png')
        self.scan()
        first, second = self.page()['groups'][0]['items']
        payload = dict(source_ids=['a'], id=first['id'], keep=second['id'], confirm_path=str(a))
        self.store.trash.mkdir()
        target = self.store.trash / (first['id'] + '.png')
        target.write_bytes(b'bad')
        self.assertEqual(self.post('remove', payload).status_code, 400)
        self.assertEqual(target.read_bytes(), b'bad')
        target.unlink()
        self.image('a/2.png', 'blue')
        self.assertEqual(self.post('remove', payload).status_code, 400)
        b.unlink()
        b.symlink_to(a)
        self.assertEqual(self.post('remove', payload).status_code, 400)
        self.assertTrue(a.is_file())

    def test_stop_and_resume_skips_scanned_files_and_reconciles_missing(self):
        a = self.image('a/a.png')
        self.image('a/b.png')
        values = {}
        result = self.scan(progress=values.update, stopped=lambda: values.get('processed') == 1)
        self.assertEqual(result['status'], 'stopped')
        self.assertEqual(self.scan()['processed'], 1)
        self.assertEqual(self.page()['total'], 1)
        files = list(local_media_files(self.library, {'root': str(self.root)}))
        self.assertEqual(len(files), 2)
        a.unlink()
        self.scan()
        self.assertEqual(self.page()['total'], 0)

    def test_cross_device_move_and_disk_reserve(self):
        files = [self.image(f'a/{i}.png') for i in range(2)]
        with patch('similar_photos.os.link', side_effect=OSError(errno.EXDEV, 'cross-device')):
            with patch('similar_photos.shutil.disk_usage') as usage:
                usage.return_value.free = 10
                self.scan()
                usage.assert_not_called()
                item, = self.store.suggestions(['a'], False)
                data = dict(item, source_ids=['a'])
                with self.assertRaisesRegex(ValueError, '공간이 부족'):
                    self.store.remove(data)
            self.assertTrue(all(path.is_file() for path in files))
            self.assertFalse(self.store.copies.exists())
            with patch('similar_photos.shutil.copyfileobj', return_value=None):
                with self.assertRaisesRegex(ValueError, '해시'):
                    self.store.remove(data)
            self.assertTrue(all(path.is_file() for path in files))
            self.assertFalse(list(self.store.trash.iterdir()))
            trash = Path(self.store.remove(data)['copy'])
            self.assertTrue(trash.is_file())
            run, _ = self.store.prepare_batch(dict(source_ids=['a'], action='restore', items=[item]))
            self.assertEqual(run(lambda _: None, lambda: False)['succeeded'], 1)
            self.assertFalse(trash.exists())
            self.assertEqual(files[0].read_bytes(), files[1].read_bytes())
            self.assertEqual(self.scan()['processed'], 0)

    def legacy_copies(self, count):
        originals = [self.image(f'a/{i}.png') for i in range(count)]
        self.scan()
        items = self.page()['groups'][0]['items']
        self.store.copies.mkdir()
        copies = [self.store.copy_path(item) for item in items]
        for orig, path in zip(originals, copies):
            path.write_bytes(orig.read_bytes())
        with self.store.connect() as db:
            db.execute('UPDATE photos SET copied=1')
        return items, originals, copies

    def cleanup_job(self, **data):
        response = self.post('cleanup', data)
        self.assertEqual(response.status_code, 202)
        for _ in range(200):
            job = self.client.get('/api/jobs/' + response.json['job_id']).json
            if job['status'] not in ('queued', 'running'):
                break
            time.sleep(.01)
        self.assertEqual(job['status'], 'completed', job)
        return job['result']

    def test_legacy_cleanup_protects_deleted_unknown_links_and_changes(self):
        items, originals, copies = self.legacy_copies(8)
        originals[0].unlink()
        with self.store.connect() as db:
            db.execute("UPDATE photos SET deleted='old' WHERE id=?", (items[0]['id'],))
        originals[1].unlink()
        copies[2].write_bytes(b'corrupt')
        copies[3].unlink()
        copies[3].symlink_to(originals[3])
        unknown = self.store.copies / 'unknown.png'
        unknown.write_bytes(b'keep')
        self.assertEqual(self.post('cleanup', {'action': 'apply'}).status_code, 400)
        preview = self.cleanup_job(action='preview')
        self.assertEqual((preview['verified'], preview['skipped']), (4, 5))
        self.assertTrue(all(path.exists() for path in copies))
        originals[4].write_bytes(b'changed')
        copies[5].write_bytes(originals[5].read_bytes())
        self.store.remove(dict(source_ids=['a'], id=items[6]['id'], keep=items[7]['id'],
                               confirm_path=str(originals[6])))
        result = self.cleanup_job(action='apply', plan_id=preview['plan_id'])
        self.assertEqual((result['verified'], result['skipped']), (1, 3))
        self.assertTrue(all(path.exists() for path in copies[:-1]))
        self.assertFalse(copies[-1].exists())
        self.assertTrue(originals[-1].is_file())
        self.assertEqual(unknown.read_bytes(), b'keep')
        with self.assertRaises(ValueError):
            self.store.cleanup(preview['plan_id'], lambda _: None, lambda: False)
        restore = self.store.suggestions(['a'], True)
        self.assertEqual(len(restore), 2)
        run, _ = self.store.prepare_batch(dict(source_ids=['a'], action='restore', items=restore))
        self.assertEqual(run(lambda _: None, lambda: False)['succeeded'], 2)
        self.assertEqual(originals[0].read_bytes(), copies[0].read_bytes())
        self.assertFalse(list(self.store.trash.iterdir()))

    def test_cleanup_rejects_links_and_stale_or_stopped_plans(self):
        items, originals, copies = self.legacy_copies(2)
        copies[0].write_bytes(b'bad')
        with self.client.get('/api/similar/' + items[0]['id'] + '/file') as response:
            self.assertEqual(response.data, originals[0].read_bytes())
        plan = self.store.cleanup(None, lambda _: None, lambda: False)
        result = self.store.cleanup(None, lambda _: None, lambda: True)
        self.assertEqual(result['status'], 'stopped')
        with self.assertRaises(ValueError):
            self.store.cleanup(plan['plan_id'], lambda _: None, lambda: False)
        self.store.copies.rename(self.root / 'outside')
        self.store.copies.symlink_to(self.root / 'outside')
        with self.assertRaises(ValueError):
            self.store.cleanup(None, lambda _: None, lambda: False)
        self.assertTrue(all(path.exists() for path in copies))

    def test_bad_file_and_unselected_sources_are_excluded(self):
        first = self.image('a/1.png')
        (self.root / 'a' / '0.png').write_bytes(b'x' * first.stat().st_size)
        self.image('a/2.png')
        self.image('b/3.png')
        self.assertEqual(self.scan()['invalid'], 1)
        self.assertEqual(len(self.page()['groups'][0]['items']), 2)
        self.assertEqual(self.scan()['processed'], 0)
        self.assertEqual(self.store.page(['b'], 0, False)['total'], 0)
        self.library.save_config(dict(managed_root=str(self.root / 'managed'), sources=[]))
        self.assertEqual(self.post('remove', dict(source_ids=['a'])).status_code, 400)
        self.assertTrue(first.is_file())

    def test_storage_paths_before_selecting_sources(self):
        page = self.client.get('/api/similar').json
        self.assertEqual(page['selection'], [])
        self.assertEqual(page['managed_root'], str(self.root / 'managed'))
        self.assertEqual(page['root'], str(self.root / 'similar_find'))
        self.assertEqual(page['copies'], str(self.root / 'similar_find' / 'photos'))
        self.assertEqual(page['database'], str(self.store.db))

    def test_result_views_filter_before_pagination_and_allow_near_removal(self):
        for i in range(11):
            self.image(f'a/exact-{i}-one.png', extra=i)
            self.image(f'a/exact-{i}-two.png', extra=i)
        near_original = self.image('a/near-one.png', extra=15)
        preserved = self.image('a/near-two.png', color=(254, 0, 0), extra=15)
        self.scan()

        url = '/api/similar?source=a'
        self.assertEqual(self.client.get(url).json['total'], 12)
        first = self.client.get(url + '&kind=exact').json
        second = self.client.get(url + '&kind=exact&offset=10').json
        self.assertEqual((first['total'], len(first['groups']), len(second['groups'])), (11, 10, 1))
        self.assertTrue(all(group['exact'] for group in first['groups'] + second['groups']))
        near = self.client.get(url + '&kind=near').json
        self.assertEqual(near['total'], 1)
        group, = near['groups']
        self.assertFalse(group['exact'])
        victim, keep = group['items']
        self.assertEqual(victim['path'], str(near_original))
        self.assertEqual(keep['path'], str(preserved))
        suggested = self.client.get('/api/similar/selection?source=a').json['items']
        self.assertNotIn(victim['id'], {item['id'] for item in suggested})

        response = self.post('remove', dict(source_ids=['a'], id=victim['id'], keep=keep['id'],
                                            confirm_path=victim['path']))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(Path(response.json['copy']).is_file())
        self.assertTrue(preserved.is_file())
        self.assertFalse(near_original.exists())
        self.assertEqual(self.client.get(url + '&kind=near').json['total'], 0)
        self.assertEqual(self.client.get(url + '&kind=exact').json['total'], 11)
        self.assertEqual(self.client.get(url + '&history=1').json['total'], 1)

    def test_duplicate_paths_export_reads_all_saved_exact_matches(self):
        route = '/api/similar/duplicate-paths.txt'
        query = '?source=b&source=a'
        self.assertEqual(self.client.get(route + query).status_code, 404)
        self.assertFalse(self.store.db.exists())

        expected = []
        for i in range(12):
            expected.append(self.image(f'a/사진 {i}.png', extra=i))
            expected.append(self.image(f'b/복사 {i}.png', extra=i))
        self.image('b/유사.png', color=(254, 0, 0))
        removed = self.image('b/삭제.png')
        self.image('a/단독.png', extra=12)
        self.scan(ids=['a', 'b'])
        self.assertGreater(self.page()['total'], self.page()['limit'])
        with self.store.connect() as db:
            db.execute("UPDATE photos SET deleted='removed' WHERE path=?", (str(removed),))

        reopened = create_app(self.root, self.root, self.root / 'db').test_client()
        with reopened.get(route + query) as response:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, 'text/plain')
            self.assertTrue(response.cache_control.no_store)
            self.assertIn('attachment; filename=duplicate-paths.txt', response.headers['Content-Disposition'])
            self.assertEqual(response.data.decode('utf-8'), ''.join(f'{path}\n' for path in sorted(expected)))
        self.assertEqual(reopened.get(route + '?source=a').status_code, 404)
        self.assertEqual(reopened.get(route + '?source=unknown').status_code, 400)

    def test_web_job_and_previews(self):
        self.image('a/a.png')
        self.image('a/b.png')
        self.assertIn(b'data-tab="similar-panel"', self.client.get('/').data)
        for data in [{}, {'source_ids': ['unknown']}, {'source_ids': ['a'], 'limit': 50001},
                     {'source_ids': ['a'], 'auto_continue': 'false'}]:
            self.assertEqual(self.post('scan', data).status_code, 400)
        job = self.post('scan', {'source_ids': ['a'], 'limit': 1, 'auto_continue': True})
        self.assertEqual(job.status_code, 202)
        for _ in range(100):
            status = self.client.get('/api/jobs/' + job.json['job_id']).json
            if status['status'] not in ('queued', 'running'):
                break
            time.sleep(.02)
        self.assertEqual(status['status'], 'completed', status)
        self.assertEqual(status['result']['processed'], 2)
        item = self.client.get('/api/similar').json['groups'][0]['items'][0]
        for query, mime in [('?thumb=1', 'image/jpeg'), ('', 'image/png')]:
            with self.client.get('/api/similar/' + item['id'] + '/file' + query) as result:
                self.assertEqual(result.mimetype, mime)
                self.assertTrue(result.data)
