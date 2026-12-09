import copy
import contextlib
import io
from pathlib import Path
import unittest
from unittest.mock import patch

from db_prune import SliceExpired, plan_prune
import test_db_prune


class PruneSliceTests(unittest.TestCase):
    setUp = test_db_prune.DBPruneTests.setUp
    write = test_db_prune.DBPruneTests.write
    prepare = test_db_prune.DBPruneTests.prepare
    apply = test_db_prune.DBPruneTests.apply

    def prepare_slice(self, **kwargs):
        return plan_prune(self.db, self.plan, stopped=True, under=self.folder,
                          max_seconds=3600, **kwargs)

    def test_small_plan_apply_plan_apply_preserves_same_ledger_and_files(self):
        second = self.write('second.json', self.item)
        managed = Path(self.item['locations'][-1]['path'])
        before = managed.read_bytes()
        first = self.prepare_slice(max_files=1)
        self.assertEqual(first['status'], 'partial')
        self.assertIsNone(first['current_json_files'])
        self.assertFalse(first['slice_discovery_complete'])
        plan_id = first['plan_id']
        self.apply()
        next_plan = self.prepare_slice(resume=True, continue_plan=True)
        self.assertEqual(next_plan['plan_id'], plan_id)
        self.assertEqual(next_plan['counts']['pending']['files'], 1)
        result = self.apply()
        self.assertEqual(result['counts']['deleted']['files'], 2)
        self.assertFalse(second.exists())
        self.assertEqual(managed.read_bytes(), before)
        self.assertTrue((self.source / 'photo.jpg').exists())

    def test_continue_after_apply_requires_no_pending_or_deleting_candidates(self):
        self.write('second.json', self.item)
        self.prepare_slice()
        self.apply(max_files=1)
        with self.assertRaisesRegex(ValueError, '미처리 삭제 후보'):
            self.prepare_slice(resume=True, continue_plan=True)
        with self.assertRaisesRegex(ValueError, 'continue-plan'):
            self.prepare_slice(resume=True)

    def test_plan_time_limit_saves_checked_items_without_marking_unfinished_json(self):
        self.write('second.json', self.item)
        expired = [False]
        def check(budget):
            if expired[0]: raise SliceExpired
        def progress(phase, count, path):
            if phase == 'plan' and count == 1: expired[0] = True
        with patch('db_prune.SliceBudget.check', check):
            first = self.prepare_slice(progress=progress)
        self.assertEqual(first['status'], 'partial')
        self.assertEqual(first['last_plan_slice']['stop_reason'], 'time_limit')
        self.assertEqual(first['counts']['pending']['files'], 1)
        self.apply()
        second = self.prepare_slice(resume=True, continue_plan=True)
        self.assertEqual(second['counts']['pending']['files'], 1)

    def test_apply_time_limit_commits_one_and_resumes_reserved_batch(self):
        self.write('second.json', self.item)
        self.prepare_slice()
        expired = [False]
        def check(budget):
            if expired[0]: raise SliceExpired
        def progress(phase, count, path):
            if phase == 'delete' and count == 1: expired[0] = True
        with patch('db_prune.SliceBudget.check', check):
            first = self.apply(max_seconds=3600, progress=progress)
        self.assertEqual(first['status'], 'partial_apply')
        self.assertEqual(first['last_apply_run']['stop_reason'], 'time_limit')
        self.assertEqual(first['last_apply_run']['state'], 'limited')
        self.assertEqual(first['counts']['deleted']['files'], 1)
        second = self.apply(max_seconds=3600)
        self.assertEqual(second['counts']['deleted']['files'], 2)

    def test_budget_expiry_during_hash_does_not_keep_or_delete_unfinished_file(self):
        source = self.source / 'photo.jpg'
        def progress(phase, count, path):
            if phase == 'hash-bytes': raise SliceExpired
        result = self.prepare_slice(progress=progress)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['counts'], {})
        self.assertTrue(self.old.exists())
        self.assertTrue(source.exists())
        result = self.prepare_slice(resume=True)
        self.assertEqual(result['counts']['pending']['files'], 1)

    def test_completed_directories_are_not_walked_again(self):
        # One kept JSON in each directory, so completed directories remain on disk.
        other = copy.deepcopy(self.item)
        other['classification']['tags'] = ['historic-only']
        self.old.unlink()
        self.write('a/old.json', other)
        self.write('b/old.json', other)
        expired = [False]
        def check(budget):
            if expired[0]: raise SliceExpired
        def progress(phase, count, path):
            if phase == 'plan' and count == 2: expired[0] = True
        with patch('db_prune.SliceBudget.check', check):
            self.prepare_slice(progress=progress)
        # Folder a was exhausted before processing b and removed from frontier.
        original = __import__('os').scandir
        def scanning(path):
            if not isinstance(path, int):  # shutil.rmtree uses directory FDs on Linux.
                self.assertNotEqual(Path(path), self.db / self.folder / 'a')
            return original(path)
        with patch('db_prune.os.scandir', scanning):
            result = self.prepare_slice(resume=True)
        self.assertEqual(result['status'], 'ready')

    def test_fingerprint_change_still_blocks_continuation_after_apply(self):
        self.prepare_slice()
        self.apply()
        import json
        index = self.db / 'index.json'
        value = json.loads(index.read_bytes())
        value['changed'] = True
        index.write_text(json.dumps(value))
        with self.assertRaises(ValueError):
            self.prepare_slice(resume=True, continue_plan=True)

    def test_time_limit_during_preparation_creates_a_resumable_empty_plan(self):
        with patch('db_prune.SliceBudget.check', side_effect=SliceExpired):
            result = self.prepare_slice()
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['last_plan_slice']['processed_files'], 0)
        result = self.prepare_slice(resume=True)
        self.assertEqual(result['counts']['pending']['files'], 1)

    def test_cli_time_limit_returns_partial_and_preserves_the_candidate(self):
        from cli import main
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                patch('builtins.input', return_value='y'), \
                patch('refresh_history.history_path', return_value=self.root / 'review.sqlite'):
            code = main(['--db', str(self.db), 'db-prune-plan', '--plan', str(self.plan),
                         '--under', self.folder, '--server-stopped', '--max-seconds', '0.000001',
                         '--progress-display', 'plain', '--no-telegram-send'])
        self.assertEqual(code, 2)
        from db_prune import prune_status
        self.assertEqual(prune_status(self.plan)['last_plan_slice']['stop_reason'], 'time_limit')
        self.assertTrue(self.old.exists())


if __name__ == '__main__':
    unittest.main()
