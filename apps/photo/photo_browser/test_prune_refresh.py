import contextlib
import copy
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from cli import main
from db_prune import plan_prune, apply_prune, prune_status
from library import Library
from prune_refresh import refresh_prune


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        source = self.root / 'source'; source.mkdir()
        Image.new('RGB', (8, 8), 'red').save(source / 'photo.jpg')
        self.db = self.root / 'db'
        self.library = Library(self.db, self.root)
        self.library.save_config({'managed_root': str(self.root / 'managed'), 'scan_min_free_mb': 32,
                                  'sources': [{'source_id': 'photos', 'protocol': 'file', 'root': str(source)}]})
        self.library.scan('photos'); self.library.merge()
        self.item = self.library.items()[0]
        self.folder = self.db / 'media' / 'refresh_test'; self.folder.mkdir()
        self.old = self.folder / 'old.json'
        self.old.write_text(json.dumps({'items': [self.item]}))
        unique = copy.deepcopy(self.item); unique['extra_history'] = 'preserve'
        self.kept = self.folder / 'kept.json'; self.kept.write_text(json.dumps({'items': [unique]}))
        self.source = self.root / 'original.sqlite'
        self.output = self.root / 'refreshed.sqlite'
        self.report = plan_prune(self.db, self.source, stopped=True, under='media/refresh_test')
        self.original_bytes = self.source.read_bytes()

    def refresh(self, **options):
        return refresh_prune(self.db, self.source, self.output, stopped=True, **options)

    def test_refresh_reuses_physical_cache_and_preserves_original_and_kept_rows(self):
        (self.db / 'new_reference.json').write_text('{}')
        # Newly created history is deliberately outside the old candidate list.
        new = self.folder / 'new.json'; new.write_bytes(self.old.read_bytes())
        events = []
        result = self.refresh(progress=lambda *args: events.append(args))
        self.assertNotEqual(result['plan_id'], self.report['plan_id'])
        self.assertEqual(result['refresh_source_plan_id'], self.report['plan_id'])
        self.assertEqual(result['last_refresh_verification']['media_rehashed'], 0)
        self.assertGreater(result['last_refresh_verification']['media_hash_reused'], 0)
        checked = [path for phase, count, path in events if phase == 'plan-check']
        self.assertEqual(checked, ['media/refresh_test/old.json'])
        self.assertEqual(result['refresh_processed_files'], 1)
        self.assertEqual(self.source.read_bytes(), self.original_bytes)
        self.assertEqual(result['counts']['kept']['files'], 1)
        apply_prune(self.db, self.output, result['plan_id'], stopped=True)
        self.assertFalse(self.old.exists())
        self.assertTrue(self.kept.exists())
        self.assertTrue(new.exists())
        self.assertEqual(self.source.read_bytes(), self.original_bytes)

    def test_metadata_loss_or_new_reference_never_promotes_old_candidate(self):
        for mode in ('metadata', 'reference', 'json', 'physical'):
            with self.subTest(mode=mode):
                self.output = self.root / (mode + '.sqlite')
                current = json.loads((self.db / 'index.json').read_text())['chunks'][0]['path']
                original = (self.db / current).read_bytes()
                history = self.old.read_bytes()
                managed = Path(self.item['locations'][-1]['path']); media = managed.read_bytes()
                if mode == 'metadata':
                    page = json.loads(original); page['items'][0]['locations'] = []
                    (self.db / current).write_text(json.dumps(page))
                elif mode == 'reference':
                    (self.db / 'new.json').write_text(json.dumps({'ref': 'media/refresh_test/old.json'}))
                elif mode == 'json': self.old.write_text('{"items":[]}')
                else: managed.write_bytes(b'x' * len(media))
                result = self.refresh()
                self.assertEqual(result['counts'].get('pending', {}).get('files', 0), 0)
                apply_prune(self.db, self.output, result['plan_id'], stopped=True)
                self.assertTrue(self.old.exists())
                self.assertTrue(self.kept.exists())
                (self.db / current).write_bytes(original)
                self.old.write_bytes(history); managed.write_bytes(media)
                (self.db / 'new.json').unlink(missing_ok=True)
        self.assertEqual(self.source.read_bytes(), self.original_bytes)

    def test_partial_refresh_blocks_apply_and_resumes_without_rechecking_finished_rows(self):
        second = self.folder / 'second.json'; second.write_bytes(self.old.read_bytes())
        self.source = self.root / 'two.sqlite'
        self.report = plan_prune(self.db, self.source, stopped=True, under='media/refresh_test')
        result = self.refresh(max_files=1)
        self.assertEqual(result['status'], 'partial_refresh')
        with self.assertRaisesRegex(ValueError, '갱신이 완료되지'):
            apply_prune(self.db, self.output, result['plan_id'], stopped=True)
        events = []
        resumed = self.refresh(resume=True, progress=lambda *args: events.append(args))
        self.assertEqual(resumed['plan_id'], result['plan_id'])
        self.assertEqual(resumed['refresh_processed_files'], 2)
        self.assertEqual([path for phase, count, path in events if phase == 'plan-check'], ['media/refresh_test/second.json'])
        self.assertEqual(resumed['status'], 'ready')

    def test_interrupt_saves_checkpoint_and_db_change_prevents_resume(self):
        def stop(phase, count, path):
            if phase == 'plan' and count == 1: raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt): self.refresh(progress=stop)
        status = prune_status(self.output)
        self.assertEqual(status['status'], 'partial_refresh')
        self.assertEqual(status['refresh_processed_files'], 1)
        (self.db / 'new.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, '갱신 시작 이후'):
            self.refresh(resume=True)
        self.assertTrue(self.old.exists())
        self.assertEqual(self.source.read_bytes(), self.original_bytes)

    def test_deleting_missing_and_already_completed_rows_are_preserved(self):
        with contextlib.closing(sqlite3.connect(self.source)) as connection:
            connection.execute("UPDATE files SET state='deleting' WHERE verdict='eligible'")
            connection.commit()
        self.old.unlink()
        result = self.refresh()
        self.assertEqual(result['counts']['recovered_deleted']['files'], 1)
        # A completed refreshed plan can itself be refreshed again.
        self.source, self.output = self.output, self.root / 'again.sqlite'
        result = self.refresh()
        self.assertEqual(result['refresh_total_files'], 0)
        self.assertEqual(result['counts']['recovered_deleted']['files'], 1)

    def test_missing_pending_candidate_is_recorded_without_deleting_other_files(self):
        self.old.unlink()
        result = self.refresh()
        self.assertEqual(result['counts']['already_missing']['files'], 1)
        self.assertTrue(self.kept.exists())

    def test_source_snapshot_is_optional_and_new_snapshot_is_captured_for_legacy_plan(self):
        with contextlib.closing(sqlite3.connect(self.source)) as connection:
            connection.execute('DROP TABLE reference_snapshot'); connection.commit()
        result = self.refresh()
        (self.db / 'later.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'later.json'):
            apply_prune(self.db, self.output, result['plan_id'], stopped=True)
        self.assertTrue(self.old.exists())

    def test_interrupted_copy_never_publishes_a_plan_with_the_old_id(self):
        def stop(phase, count, path):
            if phase == 'refresh-copy': raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt): self.refresh(progress=stop)
        self.assertFalse(self.output.exists())
        self.assertFalse(list(self.root.glob('*.refresh-*.tmp')))
        self.assertEqual(self.source.read_bytes(), self.original_bytes)

    def test_existing_output_and_same_file_are_rejected_before_preflight(self):
        with patch('db_prune.working_context', side_effect=AssertionError('must fail fast')):
            with self.assertRaisesRegex(ValueError, '서로 다른 파일'):
                refresh_prune(self.db, self.source, self.source, stopped=True)
            with self.assertRaisesRegex(ValueError, '계획 파일이 이미'):
                plan_prune(self.db, self.source, stopped=True)
        self.assertEqual(self.source.read_bytes(), self.original_bytes)

    def test_old_history_migrates_and_plan_and_apply_compare_independently(self):
        history = self.root / 'history.sqlite'
        with contextlib.closing(sqlite3.connect(history)) as db:
            db.execute('CREATE TABLE runs(id INTEGER PRIMARY KEY, started, db_path, settings, approved, outcome, finished)')
            db.execute("INSERT INTO runs VALUES (1,'before',?,'{}',1,'completed','before')", (str(self.db),))
            db.commit()
        def review(command, *options):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = main(['--db', str(self.db), command, '--plan', str(self.output),
                             '--server-stopped', '--no-telegram-send', *options])
            return code, err.getvalue()

        with patch('refresh_history.history_path', return_value=history), \
                patch('builtins.input', side_effect=['y', 'y', '', 'n']), \
                patch('cli.dispatch', return_value=0) as run:
            self.assertIn('처음 사용하는 DB', review('db-prune-plan')[1])
            self.assertIn('처음 사용하는 DB', review('db-prune-apply', '--confirm', 'old')[1])
            code, output = review('db-prune-apply', '--confirm', 'new')
            self.assertEqual(code, 130)
            self.assertIn('--confirm  "old" → "new"', output)
            self.assertIn('--under  "media" → "media/photos"', review('db-prune-plan', '--under', 'media/photos')[1])
            self.assertEqual(run.call_count, 2)
        with contextlib.closing(sqlite3.connect(history)) as db:
            self.assertEqual(db.execute('SELECT operation FROM runs WHERE id=1').fetchone()[0], 'db-prune-refresh')

    def test_refresh_review_tracks_changes_and_refuses_eof(self):
        history = self.root / 'history.sqlite'
        args = ['--db', str(self.db), 'db-prune-refresh', '--from-plan', str(self.source),
                '--plan', str(self.output), '--server-stopped', '--no-telegram-send']
        err = io.StringIO()
        with patch('refresh_history.history_path', return_value=history), contextlib.redirect_stderr(err), \
                patch('builtins.input', side_effect=['y', 'n', EOFError(), 'n']) as prompt, \
                patch('cli.dispatch', return_value=0) as run:
            self.assertEqual(main(args), 0)
            self.assertEqual(main(args + ['--max-files', '30']), 130)
            self.assertIn('--max-files  전체 → 30', err.getvalue())
            self.assertEqual(main(['--db', str(self.root / 'other'), *args[2:]]), 130)
            self.assertIn('DB 변경', err.getvalue())
            self.assertEqual(main(args), 130)
            self.assertIn('기존에 승인한 조건', err.getvalue())
            self.assertEqual(prompt.call_count, 4)
            run.assert_called_once()
        with contextlib.closing(sqlite3.connect(history)) as conn:
            self.assertEqual([r[0] for r in conn.execute('SELECT outcome FROM runs ORDER BY id')],
                             ['completed', 'cancelled', 'cancelled', 'cancelled'])
        self.assertFalse(self.output.exists())

    def test_cli_outputs_new_id_and_uses_refresh_progress_logs(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                patch('refresh_history.history_path', return_value=self.root / 'history.sqlite'), \
                patch('builtins.input', return_value='네') as prompt:
            code = main(['--db', str(self.db), 'db-prune-refresh', '--from-plan', str(self.source),
                         '--plan', str(self.output), '--server-stopped', '--no-telegram-send',
                         '--progress-display', 'plain'])
        prompt.assert_called_once()
        self.assertIn('처음 사용하는 DB', err.getvalue())
        self.assertEqual(code, 0, err.getvalue())
        result = json.loads(out.getvalue())
        self.assertIn('plan_id: ' + result['plan_id'], err.getvalue())
        log = json.loads(Path(result['progress_log']).read_text().splitlines()[-1])
        self.assertEqual(log['operation'], 'db-prune-refresh')
        self.assertEqual(log['processed'], 1)
        self.assertEqual(log['total'], 1)
        self.assertIn('RAM', out.getvalue() + err.getvalue())


if __name__ == '__main__': unittest.main()
