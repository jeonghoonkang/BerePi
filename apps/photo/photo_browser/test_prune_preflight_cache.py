import contextlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
import db_prune
from db_prune import working_context, plan_prune, apply_prune, PruneAudit
from library import Library
from prune_refresh import refresh_prune
from prune_preflight_cache import PreflightCache


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        source = self.root / 'source'; source.mkdir()
        Image.new('RGB', (8, 8), 'red').save(source / 'photo.jpg')
        self.db = self.root / 'db'
        library = Library(self.db, self.root)
        library.save_config({'managed_root': str(self.root / 'managed'), 'scan_min_free_mb': 32,
                             'sources': [{'source_id': 'photos', 'protocol': 'file', 'root': str(source)}]})
        library.scan('photos'); library.merge()
        self.item = library.items()[0]
        self.current = json.loads((self.db / 'index.json').read_text())['chunks'][0]['path']
        self.reference = self.db / 'recovery.json'
        self.reference.write_text(json.dumps({'ref': 'media/history/a.json'}))

    def context(self, **options):
        return working_context(self.db, 64 * 1024 * 1024, options.pop('progress', None), 1, **options)

    def snapshot(self, **options):
        with self.context(**options) as context:
            return dict(fingerprint=context.fingerprint, stats=context.preflight_cache_stats,
                        protected=list(context.connection.execute('SELECT path FROM protected ORDER BY path')),
                        items=list(context.connection.execute('SELECT id,value FROM items ORDER BY id')))

    def test_warm_cache_avoids_json_reads_and_restores_identical_evidence(self):
        first = self.snapshot()
        original = PruneAudit.read_bytes
        def read(audit, relative, *args, **kwargs):
            if relative == self.current: raise AssertionError('warm current JSON must not be read')
            return original(audit, relative, *args, **kwargs)
        with patch('db_prune.strings', side_effect=AssertionError('warm references must not be read')), \
                patch.object(PruneAudit, 'read_bytes', read):
            second = self.snapshot()
        for key in ('fingerprint', 'protected', 'items'): self.assertEqual(first[key], second[key])
        self.assertEqual(second['stats']['rechecked'], 0)
        self.assertGreater(second['stats']['reused'], 0)

    def test_added_deleted_and_same_size_modified_references_replace_cached_links(self):
        first = self.snapshot()
        before = self.reference.stat()
        self.reference.write_text(json.dumps({'ref': 'media/history/b.json'}))
        os.utime(self.reference, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual(self.reference.stat().st_size, before.st_size)
        added = self.db / 'added.json'; added.write_text('{"ref":"media/history/c.json"}')
        second = self.snapshot()
        self.assertNotEqual(first['fingerprint'], second['fingerprint'])
        self.assertNotIn(('media/history/a.json',), second['protected'])
        self.assertIn(('media/history/b.json',), second['protected'])
        self.assertIn(('media/history/c.json',), second['protected'])
        self.reference.unlink(); added.unlink()
        third = self.snapshot()
        self.assertNotIn(('media/history/b.json',), third['protected'])
        with contextlib.closing(sqlite3.connect(self.db / '.prune-preflight.sqlite')) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM files WHERE path IN ('recovery.json','added.json')").fetchone()[0], 0)

    def test_current_changes_and_removed_chunks_do_not_leave_stale_photos(self):
        self.snapshot()
        page = json.loads((self.db / self.current).read_text())
        page['items'][0]['test_note'] = 'new'
        (self.db / self.current).write_text(json.dumps(page))
        second = self.snapshot()
        self.assertEqual(json.loads(second['items'][0][1])['test_note'], 'new')
        (self.db / 'index.json').write_text('{"chunks":[]}')
        third = self.snapshot()
        self.assertEqual(third['items'], [])
        with contextlib.closing(sqlite3.connect(self.db / '.prune-preflight.sqlite')) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM files WHERE role='current'").fetchone()[0], 0)

    def test_full_preflight_rebuilds_evidence_with_same_fingerprint(self):
        first = self.snapshot()
        with patch('db_prune.strings', wraps=db_prune.strings) as read:
            second = self.snapshot(full_preflight=True)
        self.assertGreater(read.call_count, 0)
        self.assertEqual(second['stats']['reused'], 0)
        self.assertEqual(first['fingerprint'], second['fingerprint'])
        self.assertEqual(first['items'], second['items'])

    def test_interrupted_file_update_rolls_back_then_rechecks_on_restart(self):
        self.snapshot()
        self.reference.write_text('{"ref":"media/history/changed.json"}')
        def interrupted(*args, **kwargs):
            yield 'media/history/partial.json'
            raise KeyboardInterrupt
        with patch('db_prune.strings', side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            self.snapshot()
        state = self.snapshot()
        self.assertIn(('media/history/changed.json',), state['protected'])
        self.assertNotIn(('media/history/partial.json',), state['protected'])

    def test_corrupt_database_and_payload_trigger_full_safe_rebuild(self):
        baseline = self.snapshot()
        filename = self.db / '.prune-preflight.sqlite'
        for corruption in ('payload', 'database', 'version'):
            if corruption == 'database': filename.write_bytes(b'not sqlite')
            else:
                with contextlib.closing(sqlite3.connect(filename)) as connection:
                    if corruption == 'payload': connection.execute("UPDATE payload SET key='media/fake.json' WHERE role='reference' AND path='recovery.json'")
                    else: connection.execute('UPDATE identity SET version=-1')
                    connection.commit()
            state = self.snapshot()
            self.assertEqual(state['fingerprint'], baseline['fingerprint'])
            self.assertEqual(state['protected'], baseline['protected'])
            self.assertGreater(state['stats']['rechecked'], 0)

    def test_duplicate_photo_ids_are_rejected_even_on_warm_cache(self):
        self.snapshot()
        extra = 'media/extra.json'
        (self.db / extra).write_bytes((self.db / self.current).read_bytes())
        (self.db / 'index.json').write_text(json.dumps({'chunks': [{'path': self.current}, {'path': extra}]}))
        with self.assertRaisesRegex(ValueError, '중복 media_id'): self.snapshot()

    def test_smaller_read_limit_does_not_bypass_validation(self):
        self.snapshot()
        # Changing the validation policy must not bypass its stricter bounds.
        with self.assertRaises(ValueError):
            with working_context(self.db, 1, None, 1):
                self.fail('unreadable index must not be accepted')

    def test_missing_inode_disables_reuse(self):
        from types import SimpleNamespace
        cache = PreflightCache(self.db, 64 * 1024 * 1024)
        try:
            info = SimpleNamespace(st_dev=1, st_ino=0, st_size=2, st_mtime_ns=1, st_ctime_ns=1)
            self.assertIsNone(cache.hit('reference', 'test.json', info))
            cache.begin('reference', 'test.json', info)
            cache.finish('reference', 'test.json', 'a' * 64)
            self.assertIsNone(cache.hit('reference', 'test.json', info))
        finally: cache.close()

    def test_changed_during_replay_is_rejected_before_context_is_usable(self):
        self.snapshot()
        original = PreflightCache.rows
        def replay(cache, role, path, verify=True):
            yield from original(cache, role, path, verify)
            if role == 'reference' and path == 'recovery.json' and verify:
                self.reference.write_text('{"ref":"media/history/race.json"}')
        with patch.object(PreflightCache, 'rows', replay), self.assertRaisesRegex(ValueError, '검사 중 변경'):
            self.snapshot()

    def test_refresh_then_apply_uses_cache_and_preserves_legacy_plan(self):
        old = self.db / 'media/history.json'; old.write_text(json.dumps({'items': [self.item]}))
        plan = self.root / 'old.sqlite'
        report = plan_prune(self.db, plan, stopped=True)
        # Emulate a real pre-cache plan using the raw-stream hash algorithm.
        with self.context(fingerprint_version=1) as context: legacy_hash = context.fingerprint
        with contextlib.closing(sqlite3.connect(plan)) as connection:
            connection.execute("UPDATE meta SET value=? WHERE key='fingerprint'", (json.dumps(legacy_hash),))
            connection.execute("DELETE FROM meta WHERE key='fingerprint_version'")
            connection.commit()
        legacy_bytes = plan.read_bytes()
        refreshed = self.root / 'refreshed.sqlite'
        result = refresh_prune(self.db, plan, refreshed, stopped=True)
        self.assertEqual(result['fingerprint_version'], 2)
        self.assertEqual(plan.read_bytes(), legacy_bytes)
        with patch('db_prune.strings', side_effect=AssertionError('apply must reuse cached refs')):
            applied = apply_prune(self.db, refreshed, result['plan_id'], stopped=True)
        self.assertGreaterEqual(applied['counts']['deleted']['files'], 1)
        self.assertFalse(old.exists())

    def test_legacy_apply_matches_raw_hash_and_forces_full_read(self):
        old = self.db / 'media/history.json'; old.write_text(json.dumps({'items': [self.item]}))
        plan = self.root / 'legacy.sqlite'
        report = plan_prune(self.db, plan, stopped=True)
        with self.context(fingerprint_version=1) as context: fingerprint = context.fingerprint
        with contextlib.closing(sqlite3.connect(plan)) as connection:
            connection.execute("UPDATE meta SET value=? WHERE key='fingerprint'", (json.dumps(fingerprint),))
            connection.execute("DELETE FROM meta WHERE key='fingerprint_version'"); connection.commit()
        with patch('db_prune.strings', wraps=db_prune.strings) as read:
            apply_prune(self.db, plan, report['plan_id'], stopped=True)
        self.assertGreater(read.call_count, 0)


if __name__ == '__main__': unittest.main()
