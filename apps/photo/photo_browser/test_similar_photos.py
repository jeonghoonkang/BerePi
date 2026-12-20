import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from scan_engine import local_media_files
from similar_photos import SimilarPhotos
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
            self.assertEqual(Path(item['path']).read_bytes(), Path(item['copy']).read_bytes())
        self.assertEqual(self.scan(ids=['a', 'b'])['processed'], 0)
        self.assertTrue(self.store.db.is_relative_to(self.root / 'similar_find' / 'similar_db'))
        self.image('a/4.png', 'green')
        self.assertEqual(self.scan(ids=['a', 'b'])['processed'], 1)
        self.assertTrue(self.page()['groups'][0]['exact'])
        self.assertEqual(self.store.page(['a'], 0, False)['total'], 0)

    def test_delete_only_confirmed_original_preserves_backup_and_last_original(self):
        for i in range(3):
            self.image(f'a/{i}.png')
        self.scan()
        first, second, last = self.page()['groups'][0]['items']
        payload = dict(source_ids=['a'], id=first['id'], keep=second['id'], confirm_path=first['path'])
        self.assertEqual(self.post('remove', dict(payload, keep=first['id'])).status_code, 400)
        self.assertEqual(self.post('remove', dict(payload, confirm_path=last['path'])).status_code, 400)
        self.assertEqual(self.post('remove', payload).status_code, 200)
        self.assertTrue(Path(first['copy']).is_file())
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
        Path(first['copy']).write_bytes(b'bad')
        self.assertEqual(self.post('remove', payload).status_code, 400)
        Path(first['copy']).write_bytes(a.read_bytes())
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

    def test_disk_reserve_and_resume_preserve_originals(self):
        files = [self.image(f'a/{i}.png') for i in range(2)]
        with patch('similar_photos.shutil.disk_usage') as usage:
            usage.return_value.free = 10
            with self.assertRaisesRegex(ValueError, '공간이 부족'):
                self.scan()
        self.assertTrue(all(path.is_file() for path in files))
        self.assertFalse(list(self.store.copies.iterdir()))
        self.scan()
        self.assertEqual(self.page()['total'], 1)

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

    def test_web_job_and_previews(self):
        self.image('a/a.png')
        self.image('a/b.png')
        self.assertIn(b'data-tab="similar-panel"', self.client.get('/').data)
        for data in [{}, {'source_ids': ['unknown']}, {'source_ids': ['a'], 'limit': 50001}]:
            self.assertEqual(self.post('scan', data).status_code, 400)
        job = self.post('scan', {'source_ids': ['a']})
        self.assertEqual(job.status_code, 202)
        for _ in range(100):
            status = self.client.get('/api/jobs/' + job.json['job_id']).json
            if status['status'] not in ('queued', 'running'):
                break
            time.sleep(.02)
        self.assertEqual(status['status'], 'completed', status)
        item = self.client.get('/api/similar').json['groups'][0]['items'][0]
        for query, mime in [('?thumb=1', 'image/jpeg'), ('', 'image/png')]:
            with self.client.get('/api/similar/' + item['id'] + '/file' + query) as result:
                self.assertEqual(result.mimetype, mime)
                self.assertTrue(result.data)
