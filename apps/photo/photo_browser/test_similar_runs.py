import time
import unittest
from unittest.mock import patch

import similar_runs
import test_similar_photos
from test_support import create_app


class SimilarRunTests(unittest.TestCase):
    setUp = test_similar_photos.SimilarTests.setUp
    image = test_similar_photos.SimilarTests.image
    scan = test_similar_photos.SimilarTests.scan
    post = test_similar_photos.SimilarTests.post

    def restart(self):
        self.app = create_app(self.root, self.root, self.root / 'db')
        self.client = self.app.test_client()

    def history(self, **params):
        response = self.client.get('/api/similar/runs', query_string=params)
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def web_scan(self):
        response = self.post('scan', {'source_ids': ['a']})
        self.assertEqual(response.status_code, 202)
        for _ in range(200):
            job = self.client.get('/api/jobs/' + response.json['job_id']).json
            if job['status'] not in ('queued', 'running'):
                break
            time.sleep(.01)
        self.assertEqual(job['status'], 'completed', job)
        return job

    def test_wall_clock_order_restart_and_return_to_previous_result(self):
        self.image('a/1.png')
        self.image('a/2.png')
        times = ['2026-06-01', '2029-06-01', '2025-01-01', '2025-01-01']
        for i, day in enumerate(times):
            if i == 2:
                self.image('a/new.png')
            if i == 3:
                (self.root / 'a/new.png').unlink()
            stamp = day + 'T00:00:00+00:00'
            with patch('similar_runs.now', return_value=stamp), patch('library_api.now', return_value=stamp):
                job = self.web_scan()
            self.assertEqual(job['result']['run_id'], i+1)
            self.restart()
        rows = self.history(source='a')['items']
        self.assertEqual([r['run_id'] for r in rows], [4, 3, 2, 1])
        self.assertEqual([r['result_version'] for r in rows], [3, 2, 1, 1])
        self.assertEqual(rows[0]['content_version'], rows[-1]['content_version'])
        self.assertEqual(rows[0]['job_id'], job['job_id'])
        self.assertEqual(rows[0]['previous_run_id'], 3)
        self.assertEqual(rows[0]['managed_root'], str(self.root / 'managed'))
        self.assertEqual(rows[0]['software']['version'], self.app.config['PHOTO_BROWSER_VERSION']['version'])
        self.assertTrue(rows[1]['clock_warning'])
        self.assertEqual(rows[2]['processed'], 0)
        self.assertEqual(rows[2]['groups'], 1)
        self.assertEqual(rows[2]['unchanged'], 2)
        self.assertEqual([r['run_id'] for r in self.client.get('/api/jobs').json['items']], [4, 3])
        self.assertEqual([r['run_id'] for r in self.client.get('/api/tab-runs').json['similar']], [4, 3, 2, 1])
        self.assertFalse(self.store.copies.exists())

    def test_elapsed_uses_monotonic_clock_during_backward_and_forward_steps(self):
        for day in ('2024-01-01', '2030-01-01'):
            state = dict(scope='test', phase='inventory')
            with self.library.writing(), self.store.connect() as db:
                with patch('similar_runs.now', side_effect=['2026-01-01T00:00:00+00:00', day+'T00:00:00+00:00']), \
                        patch('similar_runs.time.monotonic_ns', side_effect=[10**9, 4500000000]):
                    run = similar_runs.ScanRun(db, state, [], 20, False, None, None)
                    run.save(state, 'stopped')
            latest = self.history()['items'][0]
            self.assertEqual(latest['elapsed_ms'], 3500)
            self.assertTrue(latest['clock_warning'])
            self.assertTrue(latest['finished_at'].startswith(day))

    def test_cursor_scope_and_unchanged_history_survive_job_retirement(self):
        for _ in range(6):
            self.web_scan()
        self.scan(ids=['b'])
        self.restart()
        self.assertEqual(self.client.get('/api/jobs').json['total'], 1)
        self.assertEqual(len(self.client.get('/api/tab-runs').json['similar']), 5)
        self.assertEqual(self.history()['total'], 7)
        self.assertEqual(self.history(source='b')['items'][0]['scope_run'], 1)
        first = self.history(source='a', limit=2)
        self.assertEqual(first['total'], 6)
        self.assertEqual([r['scope_run'] for r in first['items']], [6, 5])
        self.scan()
        older = self.history(source='a', limit=2, before=first['older'])
        self.assertEqual([r['scope_run'] for r in older['items']], [4, 3])
        newer = self.history(source='a', limit=2, after=older['newer'])
        self.assertEqual(newer['items'], first['items'])
        self.assertIsNotNone(newer['newer'])
        self.assertEqual(self.client.get('/api/similar/runs?before=2&after=1').status_code, 400)
        self.assertEqual(self.client.get('/api/similar/runs?limit=0').status_code, 400)

    def test_stopped_failed_and_interrupted_keep_last_checkpoint(self):
        for i in range(3):
            self.image(f'a/{i}.png')
        partial = self.scan(limit=1)
        self.assertEqual((partial['scope_run'], partial['result_version'], partial['remaining']), (1, 1, 2))
        self.scan(stopped=lambda: True)
        with patch.object(self.store, 'compare', side_effect=ValueError('read failed')):
            self.assertRaisesRegex(ValueError, 'read failed', self.scan)
        with self.assertRaises(KeyboardInterrupt), patch.object(self.store, 'compare', side_effect=KeyboardInterrupt):
            self.scan()
        self.restart()
        interrupted, failed, stopped, first = self.history()['items']
        self.assertEqual([interrupted['status'], failed['status'], stopped['status']],
                         ['interrupted', 'failed', 'stopped'])
        self.assertIsNone(interrupted['finished_at'])
        self.assertEqual(interrupted['remaining'], 2)
        self.assertEqual(failed['error'], 'read failed')
        self.assertIsNone(failed['result_version'])
        self.assertTrue(stopped['finished_at'])
        self.assertEqual(first['remaining'], 2)
        result = self.scan()
        self.assertEqual((result['processed'], result['result_version'], result['scope_run']), (2, 2, 5))
