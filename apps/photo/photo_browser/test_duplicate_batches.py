import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from similar_photos import SimilarPhotos
from test_support import create_app


class DuplicateBatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db = self.root / 'db'
        self.source = self.root / 'src'
        self.source.mkdir()
        self.app = create_app(self.root, self.root, self.db)
        self.client = self.app.test_client()
        self.library = self.app.extensions['photo_library']
        self.library.save_config(dict(managed_root=str(self.root / 'managed'),
                                      sources=[dict(source_id='src', root=str(self.source))]))
        self.store = SimilarPhotos(self.library)
        for i in range(3):
            Image.new('RGB', (12, 12), 'blue').save(self.source / f'{i}.png', compress_level=0)

    def post(self, url, data):
        return self.client.post('/api/' + url, json=data, headers={'X-Photo-Browser': '1'})

    def job(self, url, data, expected='completed'):
        response = self.post(url, data)
        self.assertEqual(response.status_code, 202, response.json)
        for _ in range(250):
            status = self.client.get('/api/jobs/' + response.json['job_id']).json
            if status['status'] not in ('queued', 'running'):
                break
            time.sleep(.02)
        self.assertEqual(status['status'], expected, status)
        return status.get('result')

    def batch(self, action, items, expected='completed'):
        return self.job('similar/batch', dict(source_ids=['src'], items=items, action=action), expected)

    def search(self):
        self.store.scan(['src'], 50000, lambda _: None, lambda: False)
        return self.client.get('/api/similar/selection?source=src').json['items']

    def test_remove_restart_restore_and_conflict(self):
        items = self.search()
        self.assertEqual(len(items), 2)
        content = (self.source / '0.png').read_bytes()
        self.assertEqual(self.batch('remove', items)['succeeded'], 2)
        self.assertEqual(len(list(self.source.iterdir())), 1)
        self.client = create_app(self.root, self.root, self.db).test_client()
        restore = self.client.get('/api/similar/selection?source=src&history=1').json['items']
        self.assertEqual(len(restore), 2)
        conflict = Path(restore[0]['confirm_path'])
        conflict.write_bytes(b'new')
        result = self.batch('restore', restore, 'failed')
        self.assertEqual((result['failed'], result['succeeded']), (1, 1))
        self.assertEqual(conflict.read_bytes(), b'new')
        conflict.unlink()
        self.batch('restore', restore[:1])
        self.assertEqual(self.store.suggestions(['src'], True), [])
        self.assertEqual(len(list(self.source.iterdir())), 3)
        self.assertTrue(all(p.read_bytes() == content for p in self.source.iterdir()))

    def test_refuse_circular_selection_and_damaged_backup(self):
        items = self.search()
        for invalid in [[], items * 1501, [items[0], items[0]], [dict(items[0], keep=items[1]['id']), items[1]]]:
            response = self.post('similar/batch', dict(source_ids=['src'], items=invalid, action='remove'))
            self.assertEqual(response.status_code, 400)
        self.batch('remove', items[:1])
        backup = self.store.trash / (items[0]['id'] + '.png')
        backup.write_bytes(b'corrupted')
        self.assertEqual(self.batch('restore', items[:1], 'failed')['failed'], 1)
        self.assertFalse(Path(items[0]['confirm_path']).exists())

    def test_stop_and_recover_single_or_batch(self):
        items = self.search()
        run, _ = self.store.prepare_batch(dict(source_ids=['src'], action='remove', items=items))
        events = {}
        result = run(events.update, lambda: events.get('processed') == 1)
        self.assertEqual((result['status'], result['succeeded']), ('stopped', 1))
        self.assertEqual(self.post('similar/remove', dict(items[1], source_ids=['src'])).status_code, 200)
        restore = self.store.suggestions(['src'], True)
        run, _ = self.store.prepare_batch(dict(source_ids=['src'], action='restore', items=restore))
        with patch.object(Path, 'unlink', side_effect=PermissionError('blocked')):
            self.assertEqual(run(lambda _: None, lambda: False)['failed'], 2)
        self.assertEqual(self.store.suggestions(['src'], True), restore)
        self.assertEqual(self.batch('restore', restore)['succeeded'], 2)
        self.assertFalse(list(self.store.trash.iterdir()))
        with patch.object(Path, 'unlink', side_effect=PermissionError('blocked')):
            self.assertRaises(PermissionError, self.store.remove, dict(items[0], source_ids=['src']))
        self.assertEqual(self.store.suggestions(['src'], True), [])

    def test_no_batch_removal_of_similar_only(self):
        (self.source / '2.png').unlink()
        Image.new('RGB', (12, 12), (0, 0, 252)).save(self.source / '1.png', compress_level=0)
        self.assertEqual(self.search(), [])
        a, b = self.store.page(['src'], 0, False)['groups'][0]['items']
        self.batch('remove', [dict(id=a['id'], keep=b['id'], confirm_path=a['path'])], 'failed')
        self.assertTrue(Path(a['path']).exists())

    def test_duplicate_trash_preserves_shared_managed_and_originals(self):
        self.library.scan('src')
        self.library.merge(source_id='src')
        data = self.client.get('/api/duplicates?paths=1').json
        ids = data['exact'][0]['members']
        self.assertEqual(len(data['paths']), 3)
        self.job('duplicates/trash', dict(ids=ids), 'failed')
        result = self.job('duplicates/trash', dict(ids=ids[1:]))
        self.assertFalse(self.library.duplicates()['exact'])
        self.assertEqual(len(list(self.source.iterdir())), 3)
        self.job('duplicates/trash/' + result['trash_id'] + '/restore', {})
        self.assertEqual(len(self.library.duplicates()['exact'][0]['members']), 3)

    def test_recent_five_and_restart(self):
        for _ in range(6):
            self.job('similar/scan', dict(source_ids=['src']))
        self.client.get('/api/library?managed_only=1')
        self.client.get('/api/duplicates')
        first = self.client.get('/api/tab-runs').json
        self.assertEqual(len(first['similar']), 5)
        for tab in ('similar', 'duplicates', 'managed'):
            for item in first[tab]:
                self.assertEqual(item['status'], 'completed')
                self.assertLessEqual(item['started_at'], item['finished_at'])
        client = create_app(self.root, self.root, self.db).test_client()
        self.assertEqual(client.get('/api/tab-runs').json, first)
