import json
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

from db_prune import Context
import test_db_prune


class PruneCacheTests(unittest.TestCase):
    setUp = test_db_prune.DBPruneTests.setUp
    write = test_db_prune.DBPruneTests.write
    prepare = test_db_prune.DBPruneTests.prepare
    apply = test_db_prune.DBPruneTests.apply

    def protected_reads(self, paths):
        original = Path.open
        paths = set(paths)
        def opening(path, mode='r', *args, **kwargs):
            if path in paths and 'r' in mode:
                raise AssertionError('Unnecessary content read: ' + str(path))
            return original(path, mode, *args, **kwargs)
        return patch.object(Path, 'open', opening)

    def physical_paths(self):
        return [Path(location['path']) for location in self.item['locations']]

    def test_unchanged_plan_reuses_json_and_both_media_hashes_without_reading_contents(self):
        report = self.prepare()
        with self.protected_reads([self.old, *self.physical_paths()]), \
                patch.object(Context, 'covered', side_effect=AssertionError('Repeated metadata comparison')):
            result = self.apply(report)
        self.assertFalse(self.old.exists())
        self.assertEqual(result['last_apply_verification'],
                         {'json_reused': 1, 'json_revalidated': 0, 'media_hash_reused': 2, 'media_rehashed': 0})

    def test_changed_media_is_rehashed_and_unchanged_media_is_reused(self):
        self.prepare()
        source, managed = self.physical_paths()
        info = source.stat()
        os.utime(source, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))
        with self.protected_reads([self.old, managed]):
            result = self.apply()
        self.assertFalse(self.old.exists())
        self.assertEqual(result['last_apply_verification']['media_rehashed'], 1)
        self.assertEqual(result['last_apply_verification']['media_hash_reused'], 1)

    def test_corrupted_managed_content_preserves_old_json(self):
        self.prepare()
        source, managed = self.physical_paths()
        managed.write_bytes(b'x' * managed.stat().st_size)
        with self.protected_reads([self.old, source]):
            result = self.apply()
        self.assertTrue(self.old.exists())
        self.assertEqual(result['reasons']['managed_not_verified'], 1)
        self.assertEqual(result['last_apply_verification']['media_rehashed'], 1)

    def test_replaced_source_with_restored_mtime_is_not_reused(self):
        self.prepare()
        source, managed = self.physical_paths()
        info = source.stat()
        replacement = source.with_name('replacement.jpg')
        replacement.write_bytes(b'x' * info.st_size)
        os.utime(replacement, ns=(info.st_atime_ns, info.st_mtime_ns))
        os.replace(replacement, source)
        with self.protected_reads([self.old, managed]):
            result = self.apply()
        self.assertTrue(self.old.exists())
        self.assertEqual(result['reasons']['source_not_verified'], 1)

    def test_unchanged_content_with_new_json_timestamp_is_fully_checked(self):
        self.prepare()
        info = self.old.stat()
        os.utime(self.old, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))
        with self.protected_reads(self.physical_paths()):
            result = self.apply()
        self.assertFalse(self.old.exists())
        self.assertEqual(result['last_apply_verification']['json_revalidated'], 1)
        self.assertEqual(result['last_apply_verification']['media_rehashed'], 0)

    def test_changed_json_is_retained(self):
        self.prepare()
        page = json.loads(self.old.read_bytes())
        page['items'][0]['classification']['tags'] = ['unique old annotation']
        self.old.write_text(json.dumps(page), encoding='utf-8')
        result = self.apply()
        self.assertTrue(self.old.exists())
        self.assertEqual(result['reasons']['json_changed_after_plan'], 1)
        self.assertEqual(result['last_apply_verification']['json_revalidated'], 1)

    def test_legacy_plan_without_evidence_falls_back_to_full_checks(self):
        self.prepare()
        with closing(sqlite3.connect(self.plan)) as connection:
            connection.executescript(
                'ALTER TABLE files RENAME TO files_new;'
                'CREATE TABLE files(path TEXT PRIMARY KEY,sha TEXT,size INTEGER,verdict TEXT,reason TEXT,state TEXT);'
                'INSERT INTO files SELECT path,sha,size,verdict,reason,state FROM files_new;'
                'DROP TABLE files_new; DROP TABLE physical_checks; DROP TABLE dependency_groups;')
        result = self.apply()
        self.assertFalse(self.old.exists())
        self.assertEqual(result['last_apply_verification']['json_revalidated'], 1)
        self.assertEqual(result['last_apply_verification']['media_rehashed'], 2)

    def test_resume_reuses_persisted_evidence_and_deduplicates_dependencies(self):
        second = self.write('second.json', self.item)
        self.prepare()
        first = self.apply(max_files=1)
        self.assertEqual(first['status'], 'partial_apply')
        with closing(sqlite3.connect(self.plan)) as connection:
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM dependency_groups').fetchone()[0], 1)
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM physical_checks').fetchone()[0], 2)
        remaining = [path for path in (self.old, second) if path.exists()]
        with self.protected_reads([*remaining, *self.physical_paths()]):
            result = self.apply()
        self.assertEqual(result['counts']['deleted']['files'], 2)
        self.assertEqual(result['last_apply_verification']['json_reused'], 1)
        self.assertEqual(result['last_apply_verification']['media_rehashed'], 0)

    def test_force_reverify_ignores_persisted_checks(self):
        self.prepare()
        result = self.apply(reverify_all=True)
        self.assertEqual(result['last_apply_verification']['json_revalidated'], 1)
        self.assertEqual(result['last_apply_verification']['media_rehashed'], 2)


if __name__ == '__main__':
    unittest.main()
