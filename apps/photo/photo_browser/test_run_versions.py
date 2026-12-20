import json
from pathlib import Path
import time
import unittest

from PIL import Image

from library import read_json
from merge_history import list_reports
import test_photo_capacity


class RunVersionTests(unittest.TestCase):
    setUp = test_photo_capacity.CapacityTests.setUp

    def run_source(self, full=False):
        scan = self.library.scan('A', mode='restart' if full else 'incremental')
        preview = self.library.merge(source_id='A', preview=True)
        merge = self.library.merge(source_id='A')
        for value in (scan, preview, merge):
            self.assertEqual(value['status'], 'completed', value)
            self.assertIn('history_versions', value)
        return scan, preview, merge

    def test_clock_changes_and_restarts_do_not_consume_the_previous_slot(self):
        one = self.run_source()
        for _ in range(3):
            same = self.run_source(full=True)
            self.assertEqual(same[2]['disk_space']['copy_bytes'], 0)
            for result, first in zip(same, one):
                self.assertEqual(result['history_versions'], [first['content_version']])
        self.assertEqual(len(list_reports(self.library)), 1)
        self.assertEqual(len(list((self.db / 'plans').glob('*.json'))), 2)
        for i in range(3):
            Image.new('RGB', (6, 6), (10, 5, i)).save(self.a / f'new{i}.png')
            prior, same = same, self.run_source()
            same = self.run_source(full=True)
            for result, previous in zip(same, prior):
                self.assertEqual(result['history_versions'], [result['content_version'], previous['content_version']])
        for name, expected in [('plans', 4), ('scans', 2), ('merges', 2), ('merge-progress', 2)]:
            self.assertEqual(len(list((self.db / name).glob('*.json'))), expected, name)
        self.assertEqual(len(list_reports(self.library)), 2)
        self.assertEqual(len(list((self.db / 'scans/sessions').glob('*/results.jsonl'))), 2)
        self.assertEqual(len(list(self.managed.rglob('*.png'))), 4)
        for report in list_reports(self.library):
            self.assertTrue(all(Path(p).exists() for p in report['files'].values()))

    def test_catalog_retains_live_previous_and_recovery_references(self):
        legacy = self.db / 'media/legacy.json'
        legacy.parent.mkdir(exist_ok=True)
        legacy.write_text('{}')
        self.library.scan('A')
        pinned = read_json(self.db / 'index.json')['chunks'][0]['path']
        (self.db / 'recovery.json').write_text(json.dumps(dict(chunk=pinned)))
        for i in range(4):
            (self.a / f'copy{i}.png').write_bytes(self.image.read_bytes())
            self.run_source()
        live = read_json(self.db / 'index.json')
        previous = read_json(self.db / 'run-versions/catalog.json')['previous']
        allowed = set(previous) | {entry['path'] for entry in live['chunks']} | {pinned, 'media/legacy.json'}
        pages = {p.relative_to(self.db).as_posix() for p in (self.db / 'media').rglob('*.json')}
        self.assertEqual(pages, {path for path in allowed if path.startswith('media/')})
        self.assertEqual(len(list((self.db / 'duplicates').glob('*.json'))), 3)  # two indexes and latest pointer
        self.assertEqual(len(self.library.items()), 5)

    def test_source_scope_and_failed_or_stopped_work_are_independent(self):
        (self.b / 'second.png').write_bytes(self.image.read_bytes())
        b = self.library.scan('B')
        self.library.scan('A')
        stopped = self.library.merge(source_id='A', stopped=lambda: True)
        for i in range(3):
            Image.new('RGB', (6, 6), (8, i, 0)).save(self.a / f'new{i}.png')
            self.run_source()
        self.assertTrue((self.db / 'scans' / (b['scan_id'] + '.json')).exists())
        self.assertEqual(self.library.merge(resume=stopped['merge_id'])['status'], 'completed')

    def test_jobs_collapse_on_disk_and_in_memory(self):
        client = self.app.test_client()
        def job(url, data):
            response = client.post('/api/' + url, json=data, headers={'X-Photo-Browser': '1'})
            self.assertEqual(response.status_code, 202)
            for _ in range(200):
                status = client.get('/api/jobs/' + response.json['job_id']).json
                if status['status'] not in ('queued', 'running'):
                    break
                time.sleep(.01)
            self.assertEqual(status['status'], 'completed', status)
        for i in (0, 0, 1, 2, 2):
            Image.new('RGB', (12, 12), (5, 30, i)).save(self.a / 'changing.png')
            job('scan', dict(source_id='A', mode='restart'))
            job('merge', dict(source_id='A', preview=True))
            job('merge', dict(source_id='A', preview=False))
        self.assertEqual(client.get('/api/jobs').json['total'], 6)
        self.assertEqual(len(list((self.db / 'jobs').glob('*.json'))), 6)
