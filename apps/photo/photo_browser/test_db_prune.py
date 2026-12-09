import contextlib
import copy
import io
import json
import os
from pathlib import Path
from unittest.mock import patch
import tempfile
import unittest

from PIL import Image

from cli import main
from db_locks import exclusive_file_lock
from db_prune import plan_prune, apply_prune, prune_status, strings
from library import Library


class DBPruneTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / 'source'
        self.source.mkdir()
        Image.new('RGB', (8, 8), 'red').save(self.source / 'photo.jpg')
        self.db = self.root / 'db'
        self.library = Library(self.db, self.root)
        self.library.save_config({'managed_root': str(self.root / 'managed'), 'scan_min_free_mb': 32,
                                  'sources': [{'source_id': 'photos', 'protocol': 'file', 'root': str(self.source)}]})
        self.library.scan('photos')
        self.library.merge()
        self.item = self.library.items()[0]
        self.folder = 'media/prune_test'
        self.old = self.write('old.json', self.item)
        self.plan = self.root / 'prune.sqlite'

    def write(self, name, item):
        path = self.db / self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'items': [item]}), encoding='utf-8')
        return path

    def prepare(self, **kwargs):
        return plan_prune(self.db, self.plan, stopped=True, under=self.folder, **kwargs)

    def apply(self, report=None, **kwargs):
        return apply_prune(self.db, self.plan, (report or prune_status(self.plan))['plan_id'], stopped=True, **kwargs)

    def test_reference_snapshot_hashes_and_mismatch_report_preserve_plan_and_candidates(self):
        import hashlib
        import sqlite3
        ref = self.db / 'diagnostic.json'
        ref.write_text('{"value":1}')
        removed = self.db / 'removed.json'; removed.write_text('{}')
        report = self.prepare()
        with contextlib.closing(sqlite3.connect(self.plan)) as connection, connection:
            rows = connection.execute('SELECT role,path,size,sha256 FROM reference_snapshot').fetchall()
        self.assertTrue(any(role == 'current' for role, *_ in rows))
        for role, path, size, sha in rows:
            data = (self.db / path).read_bytes()
            self.assertEqual(size, len(data))
            self.assertEqual(sha, hashlib.sha256(data).hexdigest())
        ref.write_text('{"value":2}')  # Same size: SHA must detect the change.
        removed.unlink()
        added = self.db / 'added.json'; added.write_text('{}')
        current = next(path for role, path, *_ in rows if role == 'current')
        page = json.loads((self.db / current).read_text())
        page['diagnostic_note'] = 'changed'
        (self.db / current).write_text(json.dumps(page))
        from prune_diagnostics import ReferenceMismatch
        with self.assertRaises(ReferenceMismatch) as error:
            self.apply(report)
        diagnostics = error.exception.reference_diagnostics
        changes = [json.loads(line) for line in Path(diagnostics['report']).read_text().splitlines()]
        actual = {(row['path'], row['reason']) for row in changes}
        for expected in [('diagnostic.json', 'content_changed'), ('removed.json', 'removed'),
                         ('added.json', 'added'), (current, 'content_changed')]:
            self.assertIn(expected, actual)
        changed = next(row for row in changes if row['path'] == 'diagnostic.json')
        self.assertEqual(changed['before']['size'], changed['after']['size'])
        self.assertNotEqual(changed['before']['sha256'], changed['after']['sha256'])
        self.assertTrue(self.old.exists())
        self.assertEqual(prune_status(self.plan)['counts']['pending']['files'], 1)
        self.assertIn('전체 변경 내역(JSONL):', str(error.exception))
        with self.assertRaises(ReferenceMismatch):
            self.prepare(resume=True)
        with contextlib.closing(sqlite3.connect(self.plan)) as connection, connection:
            self.assertEqual(connection.execute('SELECT role,path,size,sha256 FROM reference_snapshot').fetchall(), rows)

    def test_legacy_plan_mismatch_explains_unavailable_snapshot(self):
        import sqlite3
        report = self.prepare()
        with contextlib.closing(sqlite3.connect(self.plan)) as connection, connection:
            connection.execute('DROP TABLE reference_snapshot')
        # Matching legacy plans remain usable.
        self.prepare(resume=True)
        (self.db / 'added.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, '파일별 검증 정보가 없어'):
            self.apply(report)
        self.assertTrue(self.old.exists())
        self.assertFalse(list(self.root.glob('*.changes-*.jsonl')))

    def test_cli_mismatch_persists_diagnostic_path_and_prints_completion(self):
        self.prepare()
        (self.db / 'added.json').write_text('{}')
        plan_id = prune_status(self.plan)['plan_id']
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with patch('builtins.input', return_value='y'), patch('refresh_history.history_path', return_value=self.root / 'review.sqlite'):
                code = main(['--db', str(self.db), 'db-prune-apply', '--plan', str(self.plan),
                             '--confirm', plan_id, '--server-stopped', '--no-telegram-send',
                             '--progress-display', 'plain'])
        self.assertEqual(code, 1)
        self.assertIn('added.json', err.getvalue())
        self.assertIn('변경 진단 보고서:', err.getvalue())
        log = next(self.root.glob('*.progress.log'))
        state = json.loads(log.read_text().splitlines()[-1])
        diagnostics = state['reference_diagnostics']
        self.assertTrue(Path(diagnostics['report']).is_file())
        self.assertEqual(diagnostics['counts']['added'], 1)
        self.assertTrue(self.old.exists())

    def test_verified_deletion_only_removes_old_json_and_prints_commands(self):
        original = (self.source / 'photo.jpg').read_bytes()
        managed = Path(self.item['locations'][-1]['path'])
        before = managed.read_bytes()
        index = (self.db / 'index.json').read_bytes()
        report = self.prepare()
        self.assertTrue(self.old.exists())
        self.assertEqual(report['counts']['pending']['files'], 1)
        self.assertIn('--confirm', report['apply_command_posix'])
        self.assertIn(report['plan_id'], report['apply_command_powershell'])
        result = self.apply(report)
        self.assertEqual(result['counts']['deleted']['files'], 1)
        self.assertFalse(self.old.exists())
        self.assertEqual(managed.read_bytes(), before)
        self.assertEqual((self.source / 'photo.jpg').read_bytes(), original)
        self.assertEqual((self.db / 'index.json').read_bytes(), index)
        self.assertEqual(self.apply()['counts']['deleted']['files'], 1)

    def test_current_and_recovery_referenced_files_are_kept(self):
        current = json.loads((self.db / 'index.json').read_bytes())['chunks'][0]['path']
        recovery = self.db / 'category_merges' / 'recovery.json'
        recovery.parent.mkdir(exist_ok=True)
        recovery.write_text(json.dumps({'before_chunk': self.old.relative_to(self.db).as_posix()}))
        report = plan_prune(self.db, self.plan, stopped=True)
        self.assertGreaterEqual(report['reasons']['protected_reference'], 2)
        self.apply(report)
        self.assertTrue(self.old.exists())
        self.assertTrue((self.db / current).exists())
        self.assertTrue(recovery.exists())

    def test_unique_historical_metadata_missing_id_and_remote_are_not_eligible(self):
        old = copy.deepcopy(self.item)
        old['classification']['tags'] = ['only-in-history']
        self.write('unique.json', old)
        old = copy.deepcopy(self.item)
        old['media_id'] = 'lost-item'
        self.write('missing.json', old)
        report = self.prepare()
        self.assertEqual(report['reasons']['historical_metadata_not_covered'], 1)
        self.assertEqual(report['reasons']['missing_current_item'], 1)
        self.apply(report)
        self.assertTrue((self.old.parent / 'unique.json').exists())
        self.assertTrue((self.old.parent / 'missing.json').exists())

    def test_missing_or_changed_photos_never_allow_deletion(self):
        report = self.prepare()
        path = Path(self.item['locations'][-1]['path'])
        content = path.read_bytes()
        path.write_bytes(b'x' * len(content))
        result = self.apply(report)
        self.assertEqual(result['counts']['kept_after_change']['files'], 1)
        self.assertTrue(self.old.exists())
        self.assertIn('managed_not_verified', result['reasons'])

    def test_source_is_required_even_when_managed_is_valid(self):
        (self.source / 'photo.jpg').unlink()
        result = self.prepare()
        self.assertEqual(result['reasons']['source_not_verified'], 1)
        self.apply(result)
        self.assertTrue(self.old.exists())

    def test_remote_sources_are_kept_without_network_access(self):
        current = copy.deepcopy(self.item)
        current['locations'][0].update(protocol='http', uri='https://example.invalid/photo.jpg')
        current['locations'][0].pop('path')
        self.library.commit([current])
        self.write('old.json', current)
        result = self.prepare()
        self.assertEqual(result['reasons']['source_not_verified'], 1)

    def test_crash_after_unlink_is_reconciled_without_repeating_deletes(self):
        report = self.prepare()
        unlink = Path.unlink
        def interrupted(path, *args, **kwargs):
            result = unlink(path, *args, **kwargs)
            if path == self.old:
                raise KeyboardInterrupt
            return result
        with patch.object(Path, 'unlink', interrupted):
            result = self.apply(report)
        self.assertEqual(result['status'], 'partial_apply')
        self.assertEqual(result['counts']['deleting']['files'], 1)
        result = self.apply()
        self.assertEqual(result['counts']['recovered_deleted']['files'], 1)

    def test_sigint_sigterm_save_current_batch_and_resume_skips_completed_files(self):
        for code in (130, 143):
            self.old = self.write('old.json', self.item)
            second = self.write('second.json', self.item)
            self.plan = self.root / f'signal-{code}.sqlite'
            report = self.prepare()
            calls = []
            unlink = Path.unlink
            def track(path, *args, **kwargs):
                if path in {self.old, second}: calls.append(path)
                return unlink(path, *args, **kwargs)
            def stop(phase, count, path):
                if phase == 'delete' and count == 1: raise SystemExit(code)
            with patch.object(Path, 'unlink', track):
                with self.assertRaises(SystemExit) as interrupted:
                    self.apply(report, progress=stop)
                self.assertEqual(interrupted.exception.code, code)
                stopped = prune_status(self.plan)
                self.assertEqual(stopped['status'], 'partial_apply')
                self.assertEqual(stopped['counts']['deleted']['files'], 1)
                self.assertEqual(stopped['last_apply_run']['processed_files'], 1)
                self.assertEqual(stopped['last_apply_run']['state'], 'interrupted')
                from prune_progress import PruneProgress
                monitor = PruneProgress(self.db, self.plan, 'db-prune-apply')
                result = self.apply(report, progress=monitor)
                state = monitor.snapshot()
            self.assertEqual(state['apply_previous_processed_files'], 1)
            self.assertEqual(state['apply_previous_run_files'], 1)
            self.assertEqual(state['apply_previous_inflight_files'], 1)
            self.assertTrue(state['apply_resuming'])
            self.assertEqual(state['apply_cumulative_processed_files'], 2)
            self.assertEqual(result['last_apply_run']['state'], 'completed')
            self.assertEqual(result['counts']['deleted']['files'], 2)
            self.assertEqual(calls.count(self.old), 1)
            self.assertEqual(calls.count(second), 1)

    def test_abrupt_process_exit_recovers_uncertain_batch_without_deleting_twice(self):
        import subprocess
        import sys
        second = self.write('second.json', self.item)
        report = self.prepare()
        scratch = self.root / 'crash-scratch'; scratch.mkdir()
        script = (
            'import os, sys\nfrom db_prune import apply_prune\n'
            'def progress(phase, count, path):\n'
            '    if phase == "delete" and count == 1: os._exit(77)\n'
            'apply_prune(sys.argv[1], sys.argv[2], sys.argv[3], stopped=True, progress=progress)\n')
        child = subprocess.run([sys.executable, '-c', script, str(self.db), str(self.plan), report['plan_id']],
                               cwd=Path(__file__).resolve().parent, capture_output=True, text=True,
                               env=dict(os.environ, TMPDIR=str(scratch), TEMP=str(scratch), TMP=str(scratch)), timeout=30)
        self.assertEqual(child.returncode, 77, child.stderr)
        self.assertEqual(sum(path.exists() for path in (self.old, second)), 1)
        events = []
        result = self.apply(report, progress=lambda *args: events.append(args))
        self.assertIn(('apply-previous-total', 0, str(self.plan)), events)
        self.assertIn(('apply-previous-inflight', 2, str(self.plan)), events)
        self.assertIn(('apply-resuming', 1, str(self.plan)), events)
        self.assertEqual(result['counts']['recovered_deleted']['files'], 1)
        self.assertEqual(result['counts']['deleted']['files'], 1)
        self.assertEqual(result['last_apply_run']['cumulative_processed_files'], 2)
        self.assertFalse(self.old.exists())
        self.assertFalse(second.exists())

    def test_changed_index_or_plan_confirmation_blocks_apply(self):
        report = self.prepare()
        with self.assertRaises(ValueError):
            apply_prune(self.db, self.plan, 'wrong', stopped=True)
        current = json.loads((self.db / 'index.json').read_bytes())
        current['changed'] = True
        (self.db / 'index.json').write_text(json.dumps(current))
        with self.assertRaisesRegex(ValueError, '변경'):
            self.apply(report)
        self.assertTrue(self.old.exists())

    def test_ack_locks_pending_jobs_and_dangerous_paths(self):
        with self.assertRaises(ValueError): plan_prune(self.db, self.plan)
        with exclusive_file_lock(self.db / '.server.lock'):
            with self.assertRaises(ValueError): self.prepare()
        with self.library.writing():
            with self.assertRaises(ValueError): self.prepare()
        jobs = self.db / 'jobs'
        jobs.mkdir(exist_ok=True)
        (jobs / 'running.json').write_text('{"status":"running"}')
        with self.assertRaisesRegex(ValueError, '작업 기록'): self.prepare()
        (jobs / 'running.json').unlink()
        for plan, under in ((self.db / 'bad.sqlite', self.folder), (self.plan, '../source'),
                            (self.root / 'managed' / 'bad.sqlite', self.folder)):
            with self.assertRaises(ValueError): plan_prune(self.db, plan, stopped=True, under=under)

    def test_partial_plan_resume_and_interrupted_apply_resume(self):
        self.write('second.json', self.item)
        report = self.prepare(max_files=1)
        self.assertEqual(report['status'], 'partial')
        self.assertEqual(report['initial_json_files'], 2)
        from prune_progress import PruneProgress
        monitor = PruneProgress(self.db, self.plan, 'db-prune-plan')
        self.write('third.json', self.item)
        self.prepare(resume=True, max_files=1, progress=monitor)
        state = monitor.snapshot()
        self.assertEqual(state['initial_json_files'], 2)
        self.assertEqual(state['current_json_files'], 3)
        self.assertEqual(state['previous_json_files'], 1)
        self.assertEqual(state['cumulative_json_files'], 2)
        self.assertEqual(state['remaining_json_files'], 1)
        self.assertEqual(state['overall_percent'], 66.67)

    def test_interrupted_apply_resume(self):
        self.write('second.json', self.item)
        report = self.prepare()
        self.assertEqual(report['counts']['pending']['files'], 2)
        def interrupt(phase, count, path):
            if phase == 'delete': raise KeyboardInterrupt
        result = self.apply(report, progress=interrupt)
        self.assertEqual(result['status'], 'partial_apply')
        self.assertEqual(result['counts']['deleted']['files'], 1)
        result = self.apply()
        self.assertEqual(result['counts']['deleted']['files'], 2)

    def test_string_scanner_unicode_and_chunk_boundary(self):
        path = self.root / 'strings.json'
        values = {'prefix': 'x' * (1024 * 1024 - 14), 'reference': 'media/with space/old.json', 'unicode': '가족', 'escaped': 'x\\"y'}
        path.write_text(json.dumps(values, ensure_ascii=True), encoding='utf-8')
        result = list(strings(path, 2 * 1024 * 1024))
        self.assertIn('media/with space/old.json', result)
        self.assertIn('가족', result)
        self.assertIn('x\\"y', result)
        with self.assertRaises(ValueError): list(strings(path, 10))

    def test_recovery_reference_with_spaces_and_escaped_unicode_is_preserved(self):
        old = self.write('한 글.json', self.item)
        recovery = self.db / 'reports' / 'reference.jsonl'
        recovery.parent.mkdir(exist_ok=True)
        recovery.write_text(json.dumps({'path': str(old)}, ensure_ascii=True) + '\n')
        report = self.prepare()
        self.assertEqual(report['reasons']['protected_reference'], 1)
        self.apply(report)
        self.assertTrue(old.exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows case-insensitive path protection')
    def test_current_reference_with_different_filename_case_is_protected(self):
        index = json.loads((self.db / 'index.json').read_bytes())
        current = index['chunks'][0]['path']
        index['chunks'][0]['path'] = current.upper()
        (self.db / 'index.json').write_text(json.dumps(index))
        report = plan_prune(self.db, self.plan, stopped=True)
        self.apply(report)
        self.assertTrue((self.db / current).exists())

    def test_symlink_json_and_malformed_json_are_not_deleted(self):
        (self.old.parent / 'broken.json').write_text('{broken')
        try:
            (self.old.parent / 'linked.json').symlink_to(self.old)
        except OSError:
            pass
        report = self.prepare()
        self.assertEqual(report['reasons']['unreadable_or_invalid_json'], 1)
        self.apply(report)
        self.assertTrue((self.old.parent / 'broken.json').exists())

    def test_preparation_reports_work_totals_and_large_reference_blocks(self):
        large = self.db / 'duplicates' / 'large.json'
        large.parent.mkdir(exist_ok=True)
        large.write_text(json.dumps({'description': 'x' * (2 * 1024 * 1024 + 123)}))
        references = [path for path in self.db.rglob('*') if path.is_file() and
                      path.relative_to(self.db).parts[0] != 'media' and path.suffix.lower() in {'.json', '.jsonl'}]
        chunks = [self.db / entry['path'] for entry in json.loads((self.db / 'index.json').read_bytes())['chunks']]
        total_bytes = sum(path.stat().st_size for path in references + chunks)
        events = []
        self.prepare(progress=lambda *args: events.append(args))
        self.assertIn(('prep-total-files', len(references) + len(chunks), str(self.db)), events)
        self.assertIn(('prep-total-bytes', total_bytes, str(self.db)), events)
        from prune_capacity import allocated_size
        allocated = sum(allocated_size(path.stat())[0] for path in references + chunks)
        duplicates = [path for path in references if path.relative_to(self.db).parts[0] == 'duplicates']
        self.assertIn(('prep-total-allocated', allocated, str(self.db)), events)
        self.assertIn(('prep-duplicates-files', len(duplicates), str(self.db)), events)
        self.assertIn(('prep-duplicates-allocated', sum(allocated_size(path.stat())[0] for path in duplicates), str(self.db)), events)
        self.assertIn(('prep-file-bytes', large.stat().st_size, 'duplicates/large.json'), events)
        work = [count for phase, count, _ in events if phase == 'prep-work']
        self.assertEqual(work, sorted(work))
        self.assertEqual(work[-1], total_bytes)
        blocks = [count for phase, count, path in events if phase == 'prep-work' and path == 'duplicates/large.json']
        self.assertGreaterEqual(len(blocks), 3)
        self.assertEqual(events[-1][0], 'summary')
        self.assertTrue(any(phase == 'prep-complete' for phase, _, _ in events))

    def test_sqlite_indexes_and_low_budget_keep_deletion_and_fingerprint_semantics(self):
        import hashlib
        from db_prune import working_context, signature
        expected = hashlib.sha256()
        for path in sorted(path for path in self.db.rglob('*') if path.is_file() and
                           path.relative_to(self.db).parts[0] != 'media' and path.suffix.lower() in {'.json', '.jsonl'}):
            relative = path.relative_to(self.db).as_posix()
            expected.update(relative.encode())
            expected.update(b'\0' + str(signature(path.stat())[2]).encode() + b'\0')
            expected.update(path.read_bytes())
        for chunk in sorted(json.loads((self.db / 'index.json').read_bytes())['chunks'], key=lambda c: c['path']):
            expected.update(chunk['path'].encode())
            expected.update(hashlib.sha256((self.db / chunk['path']).read_bytes()).digest())
        with working_context(self.db, 64 * 1024 * 1024, None, 1, fingerprint_version=1) as context:
            self.assertEqual(context.fingerprint, expected.hexdigest())
            self.assertNotIsInstance(context.items, dict)
            self.assertNotIsInstance(context.protected, set)
            self.assertIsNone(context.audit.manifest)
            self.assertEqual(context.items[self.item['media_id']], self.item)
            self.assertEqual(context.connection.execute('SELECT COUNT(*) FROM items').fetchone()[0], 1)
            self.assertEqual(context.memory.snapshot()['cache_used_bytes'], 0)
            scratch = Path(context.connection.execute('PRAGMA database_list').fetchone()[2])
        self.assertFalse(scratch.exists())
        report = self.prepare(memory_budget_mib=1)
        self.assertEqual(report['counts']['pending']['files'], 1)
        self.apply(report, memory_budget_mib=1)
        self.assertFalse(self.old.exists())

    def test_large_current_metadata_is_retained_on_disk_not_python_heap(self):
        import gc
        import tracemalloc
        from db_prune import working_context
        chunks = []
        # 16 MiB of metadata, with only one 200 KiB page live at a time.
        for page in range(80):
            relative = f'media/bounded/page-{page:03}.json'
            path = self.db / relative
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps({'items': [{'media_id': f'{page}-{i}', 'description': 'x' * 2048}
                                                 for i in range(100)]}))
            chunks.append({'path': relative})
        (self.db / 'index.json').write_text(json.dumps({'chunks': chunks}))
        gc.collect()
        tracemalloc.start()
        try:
            with working_context(self.db, 64 * 1024 * 1024, None, 1) as context:
                gc.collect()
                retained, peak = tracemalloc.get_traced_memory()
                self.assertEqual(len(context.items), 8000)
                self.assertLess(retained, 3 * 1024 * 1024)
                self.assertLess(peak, 8 * 1024 * 1024)
                self.assertEqual(context.items['79-99']['description'], 'x' * 2048)
        finally:
            tracemalloc.stop()

    def test_memory_exhaustion_preserves_plan_and_can_resume(self):
        from prune_memory import AdaptiveMemory, MemoryBudgetError
        original = AdaptiveMemory.check
        def check(manager):
            if self.plan.exists(): raise MemoryBudgetError('test pressure')
            return original(manager)
        with patch.object(AdaptiveMemory, 'check', check), self.assertRaises(MemoryBudgetError):
            self.prepare()
        self.assertTrue(self.old.exists())
        report = self.prepare(resume=True)
        self.assertEqual(report['counts']['pending']['files'], 1)
        self.apply(report)
        self.assertFalse(self.old.exists())

    def test_count_only_without_plan_never_stops_server_or_reads_json_contents(self):
        (self.old.parent / 'broken.JSON').write_text('{broken')
        (self.old.parent / 'not-json.txt').write_text('text')
        try: (self.old.parent / 'link.json').symlink_to(self.old)
        except OSError: pass
        before = {path.relative_to(self.db).as_posix(): path.read_bytes() for path in self.db.rglob('*') if path.is_file()}
        out, err = io.StringIO(), io.StringIO()
        with patch('db_prune.offline', side_effect=AssertionError('must not stop server')), \
             patch('db_prune.working_context', side_effect=AssertionError('must not load metadata')), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with patch('builtins.input', return_value='y'), patch('refresh_history.history_path', return_value=self.root / 'review.sqlite'):
                code = main(['--db', str(self.db), 'db-prune-plan', '--count-only', '--under', self.folder, '--max-files', '1'])
        self.assertEqual(code, 0, err.getvalue())
        report = json.loads(out.getvalue())
        self.assertEqual(report['total_json_files'], 2)
        self.assertEqual(report['invocation_json_files'], 1)
        self.assertTrue(report['read_only'])
        self.assertFalse(self.plan.exists())
        after = {path.relative_to(self.db).as_posix(): path.read_bytes() for path in self.db.rglob('*') if path.is_file()}
        self.assertEqual(before, after)
        state = json.loads(Path(report['progress_log']).read_text().splitlines()[-1])
        self.assertEqual(state['progress_percent'], 100)
        self.assertIn('memory', state)

    def test_count_resume_counts_remaining_without_modifying_plan(self):
        from db_prune import count_prune_json
        self.prepare(max_files=1)
        self.write('another.json', self.item)
        before = self.plan.read_bytes()
        report = count_prune_json(self.db, self.folder, self.plan, resume=True)
        self.assertEqual(report['total_json_files'], 2)
        self.assertEqual(report['already_planned_json_files'], 1)
        self.assertEqual(report['remaining_json_files'], 1)
        self.assertEqual(self.plan.read_bytes(), before)
        with self.assertRaises(ValueError): count_prune_json(self.db, '../source')
        with self.assertRaises(ValueError): count_prune_json(self.db, 'media', self.plan, resume=True)

    def test_automatic_preservation_advances_progress_and_does_not_claim_deleted_bytes(self):
        report = self.prepare()
        self.old.write_text(self.old.read_text() + ' ')
        events = []
        result = self.apply(report, automatic=True, progress=lambda *args: events.append(args))
        self.assertTrue(self.old.exists())
        self.assertEqual(result['counts']['kept_after_change']['files'], 1)
        self.assertEqual(result['deletion']['deleted_bytes'], 0)
        self.assertIn(('delete', 1, self.old.relative_to(self.db).as_posix()), events)

    def test_apply_limit_reports_this_run_capacity_and_reuses_summary_baseline(self):
        self.write('second.json', self.item)
        one_size = self.old.stat().st_size
        report = self.prepare()
        events = []
        result = self.apply(report, max_files=1, progress=lambda *args: events.append(args))
        self.assertEqual(result['status'], 'partial_apply')
        self.assertIn(('apply-scope-total', 2, str(self.plan)), events)
        self.assertIn(('apply-run-total', 1, str(self.plan)), events)
        self.assertIn(('apply-run-bytes', one_size, str(self.plan)), events)
        self.assertEqual(result['deletion']['pending_files'], 1)
        self.assertEqual(result['deletion']['pending_bytes'], one_size)
        events.clear()
        result = self.apply(report, progress=lambda *args: events.append(args))
        self.assertTrue(any(phase == 'apply-finalize-history' for phase, _, _ in events))
        self.assertEqual(result['deletion']['pending_bytes'], 0)

    def test_apply_reports_targets_before_loading_context_and_streams_final_summary(self):
        second = self.write('second.json', self.item)
        expected_bytes = self.old.stat().st_size + second.stat().st_size
        report = self.prepare()
        self.assertEqual(report['deletion']['pending_files'], 2)
        self.assertEqual(report['deletion']['pending_bytes'], expected_bytes)
        events = []
        result = self.apply(report, progress=lambda *args: events.append(args))
        phases = [phase for phase, _, _ in events]
        self.assertLess(phases.index('apply-run-total'), phases.index('initializing'))
        self.assertIn(('apply-run-bytes', expected_bytes, str(self.plan)), events)
        self.assertIn('apply-summary-total', phases)
        self.assertIn('apply-summary-records', phases)
        self.assertEqual(result['deletion']['pending_bytes'], 0)
        self.assertEqual(result['deletion']['deleted_files'], 2)
        self.assertEqual(result['deletion']['deleted_bytes'], expected_bytes)
        self.assertGreaterEqual(result['last_apply_summary_seconds'], 0)

    def test_cli_plan_status_apply(self):
        def run(args):
            out, error = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(error):
                with patch('builtins.input', return_value='y'), patch('refresh_history.history_path', return_value=self.root / 'review.sqlite'):
                    code = main(['--db', str(self.db), *args])
            self.assertEqual(code, 0, error.getvalue())
            return json.loads(out.getvalue())
        report = run(['db-prune-plan', '--plan', str(self.plan), '--server-stopped', '--under', self.folder])
        self.assertEqual(run(['db-prune-status', '--plan', str(self.plan)])['plan_id'], report['plan_id'])
        run(['db-prune-apply', '--plan', str(self.plan), '--server-stopped', '--confirm', report['plan_id']])
        self.assertFalse(self.old.exists())

    def test_cli_over_1000_files_automatically_persists_bounded_progress(self):
        for i in range(1000):
            self.write(f'extra-{i}.json', self.item)
        out, error = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(error):
            with patch('builtins.input', return_value='y'), patch('refresh_history.history_path', return_value=self.root / 'review.sqlite'):
                code = main(['--db', str(self.db), 'db-prune-plan', '--plan', str(self.plan),
                             '--server-stopped', '--under', self.folder, '--max-files', '1000', '--progress-log-files', '1'])
        self.assertEqual(code, 2, error.getvalue())
        report = json.loads(out.getvalue())
        log = Path(report['progress_log'])
        data = json.loads(log.read_text(encoding='utf-8'))
        self.assertIn('memory', data)
        self.assertIn('rss_bytes', data['memory'])
        self.assertIn('cache_evictions', data['memory'])
        self.assertIn('RAM RSS', error.getvalue())
        self.assertEqual(data['total'], 1000)
        self.assertEqual(data['processed'], 1000)
        self.assertEqual(data['progress_percent'], 100)
        self.assertEqual(data['status'], 'partial')
        self.assertEqual(report['counts']['pending']['files'], 1000)
        self.assertTrue(self.old.exists())
        self.assertFalse(any(Path(f'{log}.{i}').exists() for i in range(1, 5)))


if __name__ == '__main__':
    unittest.main()
