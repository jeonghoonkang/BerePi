import os
import time
import unittest

import test_db_prune
from db_locks import exclusive_file_lock
from retention import DEFAULTS, Retention
from test_support import create_app


class RetentionTests(unittest.TestCase):
    setUp = test_db_prune.DBPruneTests.setUp
    write = test_db_prune.DBPruneTests.write

    def test_policy_applies_only_to_verified_old_generations(self):
        store = Retention(self.db)
        self.assertEqual(store.run()['status'], 'off')
        files = []
        for number, age in enumerate((100, 90, 80, 70, 5)):
            path = self.write(f'media_{number:032x}_000001.json', self.item)
            stamp = time.time() - age * 86400
            os.utime(path, (stamp, stamp))
            files.append(path)
        store.save(dict(DEFAULTS, mode='preview'))
        with exclusive_file_lock(self.db / '.server.lock'):
            self.assertEqual(store.run()['status'], 'busy')
        preview = store.run()
        self.assertEqual(preview.get('candidates'), 2, preview)
        self.assertTrue(all(path.exists() for path in files))
        self.assertEqual(store.run()['status'], 'waiting')
        store.save(dict(DEFAULTS, mode='auto'))
        result = store.run()
        self.assertEqual(result.get('deleted'), 2, result)
        self.assertEqual([path.exists() for path in files], [False, False, True, True, True])
        self.assertTrue(self.old.exists())
        self.assertEqual(self.library.items(), [self.item])
        self.assertEqual(store.status()['last'], result)

    def test_age_and_recovery_references_win_over_generation_count(self):
        store = Retention(self.db)
        paths = []
        for number, age in enumerate((100, 15, 10)):
            path = self.write(f'media_{number:032x}_000001.json', self.item)
            stamp = time.time() - age * 86400
            os.utime(path, (stamp, stamp))
            paths.append(path)
        from library import atomic_json
        atomic_json(self.db / 'recovery.json', {'path': paths[0].relative_to(self.db).as_posix()})
        store.save(dict(DEFAULTS, mode='auto', generations=1))
        result = store.run()
        self.assertEqual(result.get('candidates'), 0, result)
        self.assertTrue(all(path.exists() for path in paths))

    def test_form_and_validation(self):
        app = create_app(self.root, self.root, self.db)
        client = app.test_client()
        self.assertIn('retention-form', client.get('/').get_data(as_text=True))
        url = '/api/db-retention'
        self.assertEqual(client.get(url).json['policy'], DEFAULTS)
        headers = {'X-Photo-Browser': '1'}
        self.assertEqual(client.put(url, json=dict(DEFAULTS, days=0), headers=headers).status_code, 400)
        policy = dict(DEFAULTS, mode='preview', days=60)
        self.assertEqual(client.put(url, json=policy, headers=headers).status_code, 200)
        self.assertEqual(Retention(self.db).policy(), policy)
