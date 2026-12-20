import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tab_runs import job_progress
from test_support import create_app


class TabRunTests(unittest.TestCase):
    def test_live_inventory_and_partial_batch(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        source = root / 'src'
        source.mkdir()
        db = root / 'db'
        app = create_app(root, root, db)
        app.extensions['photo_library'].save_config(dict(managed_root=str(root / 'managed'),
                                                        sources=[dict(source_id='src', root=str(source))]))
        client = app.test_client()
        listing, proceed, comparing, finish = [threading.Event() for _ in range(4)]

        def scan(store, ids, limit, progress, stopped, auto_continue):
            progress(dict(phase='inventory', found=500, current='private filename'))
            listing.set()
            proceed.wait(5)
            state = dict(phase='compare', found=120000, unchanged=50000, processed=10000,
                         total=50000, remaining=60000, current='private filename')
            progress(state)
            comparing.set()
            finish.wait(5)
            return dict(state, processed=50000, remaining=20000)

        with patch('similar_photos.SimilarPhotos.scan', scan):
            job = client.post('/api/similar/scan', json={'source_ids': ['src']},
                              headers={'X-Photo-Browser': '1'})
            self.assertEqual(job.status_code, 202)
            try:
                self.assertTrue(listing.wait(3))
                response = client.get('/api/tab-runs')
                self.assertIn('X-Photo-Server-Time', response.headers)
                first = response.json['similar'][0]
                self.assertEqual(first['status'], 'running')
                self.assertIsNone(first['finished_at'])
                self.assertEqual(first['progress'], {'found': 500})
                proceed.set()
                self.assertTrue(comparing.wait(3))
                row = client.get('/api/tab-runs').json['similar'][0]
                self.assertEqual(row['progress'], dict(label='전체 소스', processed=60000, total=120000))
                self.assertNotIn('private filename', json.dumps(row))
                saved = json.loads((db / 'tab-runs.json').read_text())['similar'][0]
                self.assertNotIn('progress', saved)
            finally:
                proceed.set()
                finish.set()
            for _ in range(100):
                row = client.get('/api/tab-runs').json['similar'][0]
                if row['finished_at']:
                    break
                time.sleep(.02)
        self.assertEqual(row['status'], 'completed')
        self.assertEqual(row['started_at'], first['started_at'])
        self.assertGreaterEqual(row['finished_at'], row['started_at'])
        self.assertEqual(row['progress']['processed'], 100000)
        self.assertEqual(row['progress']['total'], 120000)

    def test_other_progress_units(self):
        listing = dict(total=420, processed=0, inventory_complete=False)
        self.assertEqual(job_progress(dict(kind='scan', progress=listing)), {'found': 420})
        for kind in ('merge', 'scan', 'location_scan', 'similar_remove', 'similar_restore', 'download'):
            self.assertEqual(job_progress(dict(kind=kind, progress=dict(total=3000, processed=200))),
                             dict(label='처리', total=3000, processed=200))
        self.assertIsNone(job_progress(dict(kind='source_path_check')))
        self.assertEqual(job_progress(dict(kind='source_folder_sync', status='running',
                                           progress=dict(folder_total=3, folder_processed=1))),
                         dict(label='폴더', total=3, processed=1))
