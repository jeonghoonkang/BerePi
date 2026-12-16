"""Integration coverage for report, verified retirement and delayed backup disposal."""
import copy
from contextlib import closing, redirect_stdout, redirect_stderr
from datetime import datetime, timezone, timedelta
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from cli import main
from db_prune import plan_prune
from library import Library
from prune_metadata import (review_metadata, apply_metadata, purge_backups, differences,
                            open_review, metadata)


class MetadataReviewTests(unittest.TestCase):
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
        self.folder = self.db / 'media' / 'historical_test'
        self.folder.mkdir()
        self.old = self.write('old.json', self.old_item())
        self.plan = self.root / 'prune.sqlite'
        self.report = self.root / 'review.sqlite'
        self.backups = self.root / 'backups'

    def old_item(self):
        item = copy.deepcopy(self.item)
        item['classification']['category_id'] = 'historical_family'
        item['classification']['tags'] = ['historical_memory']
        return item

    def write(self, name, *items):
        path = self.folder / name
        path.write_text(json.dumps({'items': items}), encoding='utf-8')
        return path

    def review(self, **kwargs):
        if not self.plan.exists():
            plan_prune(self.db, self.plan, stopped=True, under='media/historical_test')
        return review_metadata(self.db, self.plan, self.report, stopped=True, **kwargs)

    def apply(self, result, **kwargs):
        kwargs.setdefault('backup_dir', self.backups)
        return apply_metadata(self.db, self.report, result['report_id'], stopped=True,
                              accept_metadata_loss=True, **kwargs)

    def test_report_counts_and_examples_no_deletion_and_source_plan_untouched(self):
        self.write('second.json', self.old_item())
        result = self.review()
        original_plan = self.plan.read_bytes()
        report = json.loads(Path(result['json_report']).read_text(encoding='utf-8'))
        category = next(row for row in report['differences'] if row['field'] == 'classification.category_id')
        self.assertEqual(category['json_files'], 2)
        self.assertEqual(category['occurrences'], 2)
        self.assertEqual(category['examples'][0]['old'], 'historical_family')
        self.assertEqual(category['examples'][0]['current'], self.item['classification']['category_id'])
        self.assertEqual(result['counts']['pending']['files'], 2)
        self.assertTrue(self.old.exists())
        review_metadata(self.db, self.plan, self.report, stopped=True, resume=True)
        self.assertEqual(original_plan, self.plan.read_bytes())
        report2 = json.loads(Path(result['json_report']).read_text(encoding='utf-8'))
        self.assertEqual(report['differences'], report2['differences'])

    def test_resume_small_batches_matches_single_count_and_current_unchanged(self):
        self.write('second.json', self.old_item())
        index = (self.db / 'index.json').read_bytes()
        first = self.review(max_files=1)
        self.assertFalse(first['complete'])
        second = review_metadata(self.db, self.plan, self.report, stopped=True, resume=True)
        self.assertTrue(second['complete'])
        self.assertEqual(second['counts']['pending']['files'], 2)
        self.assertEqual(index, (self.db / 'index.json').read_bytes())

    def test_backup_then_age_preview_and_delete_only_manifest_files(self):
        result = self.review()
        old = self.old.read_bytes()
        media = (self.source / 'photo.jpg').read_bytes()
        current = (self.db / 'index.json').read_bytes()
        applied = self.apply(result)
        backup = Path(applied['backup_root']) / self.old.relative_to(self.db)
        self.assertEqual(backup.read_bytes(), old)
        self.assertFalse(self.old.exists())
        self.assertEqual(media, (self.source / 'photo.jpg').read_bytes())
        self.assertEqual(current, (self.db / 'index.json').read_bytes())
        self.assertEqual(purge_backups(self.db, self.report)['files'], 0)
        self.assertEqual(purge_backups(self.db, self.report, confirm=result['report_id'], stopped=True)['files'], 0)
        self.assertTrue(backup.exists())
        unrelated = backup.parent / 'unrelated.json'
        unrelated.write_text('{}')
        with closing(open_review(self.report)) as conn, conn:
            conn.execute('UPDATE entries SET archived_at=?',
                         ((datetime.now(timezone.utc) - timedelta(days=40)).isoformat(),))
        preview = purge_backups(self.db, self.report, older_than_days=30)
        self.assertTrue(preview['preview'])
        self.assertEqual(preview['files'], 1)
        self.assertTrue(backup.exists())
        purged = purge_backups(self.db, self.report, older_than_days=30, confirm=result['report_id'], stopped=True)
        self.assertEqual(purged['files'], 1)
        self.assertFalse(backup.exists())
        self.assertTrue(unrelated.exists())
        self.assertEqual(purge_backups(self.db, self.report, confirm=result['report_id'], stopped=True)['files'], 0)

    def test_delete_mode_requires_separate_metadata_loss_acknowledgement(self):
        result = self.review()
        with self.assertRaisesRegex(ValueError, 'accept-metadata-loss'):
            apply_metadata(self.db, self.report, result['report_id'], stopped=True, mode='delete')
        self.assertTrue(self.old.exists())
        applied = apply_metadata(self.db, self.report, result['report_id'], stopped=True,
                                 mode='delete', accept_metadata_loss=True)
        self.assertEqual(applied['counts']['deleted']['files'], 1)
        self.assertFalse(self.backups.exists())

    def test_one_mismatching_item_keeps_entire_chunk(self):
        changed = self.old_item()
        changed['size_bytes'] += 1
        mixed = self.write('mixed.json', self.old_item(), changed)
        result = self.review()
        self.assertEqual(result['reasons']['core_mismatch'], 1)
        self.apply(result)
        self.assertTrue(mixed.exists())

    def test_missing_current_item_is_kept(self):
        old = self.old_item()
        old['media_id'] = 'no-current-id'
        # A mixed chunk still has the metadata mismatch that made prune retain it.
        mixed = self.write('mixed.json', self.old_item(), old)
        result = self.review()
        self.assertEqual(result['reasons']['missing_current_item'], 1)
        self.apply(result)
        self.assertTrue(mixed.exists())

    def test_changed_historical_json_or_media_prevents_removal(self):
        result = self.review()
        original = self.old.read_bytes()
        self.old.write_bytes(original + b' ')
        with self.assertRaisesRegex(ValueError, 'JSON.*변경'):
            self.apply(result)
        self.assertTrue(self.old.exists())
        self.old.write_bytes(original)
        (self.source / 'photo.jpg').write_bytes(b'broken source')
        with self.assertRaisesRegex(ValueError, 'source_not_verified'):
            self.apply(result)
        self.assertTrue(self.old.exists())

    def test_changed_current_reference_rejects_stale_report(self):
        result = self.review()
        (self.db / 'new-reference.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, '현재 DB.*변경'):
            self.apply(result)
        self.assertTrue(self.old.exists())

    def test_current_or_recovery_referenced_file_never_removed(self):
        result = self.review()
        from prune_metadata import checked_data
        from db_prune import working_context, reference_key
        with working_context(self.db, 64 * 1024 * 1024, None, None) as context:
            relative = self.old.relative_to(self.db).as_posix()
            context.protected.add(reference_key(relative))
            with self.assertRaisesRegex(ValueError, '보호'):
                checked_data(context, relative, hashlib.sha256(self.old.read_bytes()).hexdigest())
        self.assertTrue(self.old.exists())

    def test_backup_failure_keeps_original_and_resume_reconciles_post_unlink_crash(self):
        result = self.review()
        with patch('prune_metadata.save_backup', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.apply(result)
        self.assertTrue(self.old.exists())
        # Simulate a crash exactly after unlink, before recording completion.
        original_unlink = Path.unlink
        def unlink_then_fail(path, *args, **kwargs):
            original_unlink(path, *args, **kwargs)
            if path == self.old:
                raise OSError('crash after unlink')
        with patch.object(Path, 'unlink', unlink_then_fail):
            with self.assertRaises(OSError):
                self.apply(result)
        self.assertFalse(self.old.exists())
        with closing(open_review(self.report, readonly=True)) as conn:
            self.assertEqual(conn.execute('SELECT state FROM entries').fetchone()[0], 'archiving')
        applied = self.apply(result)
        self.assertEqual(applied['counts']['archived']['files'], 1)
        self.assertTrue(Path(applied['backup_root']).is_dir())

    def test_confirmation_and_unsafe_paths(self):
        result = self.review()
        with self.assertRaisesRegex(ValueError, 'report_id'):
            apply_metadata(self.db, self.report, 'wrong', stopped=True, accept_metadata_loss=True,
                           backup_dir=self.backups)
        for folder in (self.db, self.source, self.root / 'managed'):
            with self.assertRaisesRegex(ValueError, '겹치'):
                self.apply(result, backup_dir=folder / 'backup')
        self.assertTrue(self.old.exists())

    def test_backup_content_changes_are_not_purged(self):
        result = self.review()
        applied = self.apply(result)
        backup = Path(applied['backup_root']) / self.old.relative_to(self.db)
        backup.write_text('{}')
        with closing(open_review(self.report)) as conn, conn:
            conn.execute('UPDATE entries SET archived_at=?',
                         ((datetime.now(timezone.utc) - timedelta(days=40)).isoformat(),))
        with self.assertRaisesRegex(ValueError, '백업 내용'):
            purge_backups(self.db, self.report, confirm=result['report_id'], stopped=True)
        self.assertTrue(backup.exists())

    def test_success_records_retained_chunk_and_photo_match_evidence(self):
        result = self.apply(self.review())
        proof = result['match_examples'][0]
        self.assertEqual(proof['matched_items'], 1)
        self.assertEqual(proof['index_sha256'], hashlib.sha256((self.db / 'index.json').read_bytes()).hexdigest())
        self.assertEqual(len(proof['match_sha256']), 64)
        current = {chunk['path'] for chunk in json.loads((self.db / 'index.json').read_text())['chunks']}
        for chunk in proof['retained_chunks']:
            self.assertIn(chunk['path'], current)
            self.assertEqual(hashlib.sha256((self.db / chunk['path']).read_bytes()).hexdigest(), chunk['sha256'])

    def test_current_chunk_changed_during_backup_prevents_unlink(self):
        result = self.review()
        from prune_metadata import save_backup
        current = self.db / json.loads((self.db / 'index.json').read_text())['chunks'][0]['path']
        def changed(*args):
            save_backup(*args)
            page = json.loads(current.read_text())
            page['items'][0]['classification']['tags'] = ['changed-during-apply']
            current.write_text(json.dumps(page))
        with patch('prune_metadata.save_backup', side_effect=changed):
            with self.assertRaisesRegex(ValueError, '현재 JSON.*변경'):
                self.apply(result)
        self.assertTrue(self.old.exists())
        with closing(open_review(self.report, readonly=True)) as conn:
            self.assertIn('현재 JSON', metadata(conn)['last_match_failure']['error'])

    def test_current_index_changed_during_backup_prevents_unlink(self):
        result = self.review()
        from prune_metadata import save_backup
        def changed(*args):
            save_backup(*args)
            index = self.db / 'index.json'
            index.write_bytes(index.read_bytes() + b' ')
        with patch('prune_metadata.save_backup', side_effect=changed):
            with self.assertRaisesRegex(ValueError, '현재 JSON.*변경'):
                self.apply(result)
        self.assertTrue(self.old.exists())

    def test_same_size_different_managed_bytes_prevent_json_removal(self):
        result = self.review()
        location = next(loc for loc in self.item['locations'] if loc['role'] == 'managed')
        path = Path(location['path'])
        original = path.read_bytes()
        path.write_bytes(bytes([original[0] ^ 1]) + original[1:])
        with self.assertRaisesRegex(ValueError, 'managed_not_verified'):
            self.apply(result)
        self.assertTrue(self.old.exists())

    def test_media_changed_after_hash_before_match_finalization_prevents_unlink(self):
        result = self.review()
        from prune_metadata import CurrentMatch
        stable = CurrentMatch.stable
        def changed(guard, chunks):
            path = self.source / 'photo.jpg'
            path.write_bytes(path.read_bytes() + b'changed-after-hash')
            return stable(guard, chunks)
        with patch.object(CurrentMatch, 'stable', changed):
            with self.assertRaisesRegex(ValueError, '사진 파일.*변경'):
                self.apply(result)
        self.assertTrue(self.old.exists())

    def test_purge_requires_current_photo_match_and_offline_lock(self):
        result = self.apply(self.review())
        backup = Path(result['backup_root']) / self.old.relative_to(self.db)
        with closing(open_review(self.report)) as conn, conn:
            conn.execute('UPDATE entries SET archived_at=?',
                         ((datetime.now(timezone.utc) - timedelta(days=40)).isoformat(),))
        with self.assertRaisesRegex(ValueError, 'server-stopped'):
            purge_backups(self.db, self.report, confirm=result['report_id'])
        (self.source / 'photo.jpg').unlink()
        with self.assertRaisesRegex(ValueError, 'source_not_verified'):
            purge_backups(self.db, self.report, confirm=result['report_id'], stopped=True)
        self.assertTrue(backup.is_file())

    def test_purge_rechecks_new_current_metadata_instead_of_old_report_fingerprint(self):
        result = self.apply(self.review())
        with closing(open_review(self.report)) as conn, conn:
            conn.execute('UPDATE entries SET archived_at=?',
                         ((datetime.now(timezone.utc) - timedelta(days=40)).isoformat(),))
        chunk = self.db / json.loads((self.db / 'index.json').read_text())['chunks'][0]['path']
        page = json.loads(chunk.read_text())
        page['items'][0]['classification']['tags'] = ['newer-tags']
        chunk.write_text(json.dumps(page))
        purged = purge_backups(self.db, self.report, confirm=result['report_id'], stopped=True)
        self.assertEqual(purged['files'], 1)

    def test_apply_small_batches_reuses_same_backup_and_leaves_current_media(self):
        self.write('second.json', self.old_item())
        result = self.review()
        first = self.apply(result, max_files=1)
        self.assertEqual(first['counts']['pending']['files'], 1)
        second = self.apply(result, max_files=1)
        self.assertEqual(second['counts']['archived']['files'], 2)
        self.assertNotIn('pending', second['counts'])
        third = self.apply(result)
        self.assertEqual(third['counts']['archived']['files'], 2)
        for item in self.library.items():
            for location in item['locations']:
                if location['role'] == 'managed':
                    self.assertTrue(Path(location['path']).is_file())

    def test_time_limit_keeps_progress_resumable(self):
        from db_prune import SliceExpired
        self.write('second.json', self.old_item())
        plan_prune(self.db, self.plan, stopped=True, under='media/historical_test')
        with patch('prune_metadata.SliceBudget.check', side_effect=[None, SliceExpired()]):
            result = self.review()
        self.assertEqual(result['last_stop'], 'time_limit')
        self.assertEqual(result['counts']['pending']['files'], 1)
        result = review_metadata(self.db, self.plan, self.report, stopped=True, resume=True)
        self.assertEqual(result['counts']['pending']['files'], 2)

    def test_report_and_backup_symlinks_are_rejected(self):
        result = self.review()
        destination = self.root / 'outside'
        destination.mkdir()
        alias = self.root / 'alias'
        try:
            alias.symlink_to(destination, target_is_directory=True)
        except OSError:
            self.skipTest('symlink creation unavailable')
        with self.assertRaisesRegex(ValueError, '링크'):
            self.apply(result, backup_dir=alias)
        self.assertTrue(self.old.exists())

    def test_live_server_lock_prevents_review(self):
        from db_locks import exclusive_file_lock
        plan_prune(self.db, self.plan, stopped=True, under='media/historical_test')
        with exclusive_file_lock(self.db / '.server.lock'), patch('server_control.ensure_server_stopped'):
            with self.assertRaises(ValueError):
                review_metadata(self.db, self.plan, self.report, stopped=True)
        self.assertTrue(self.old.exists())

    def test_cli_commands_share_report_and_default_purge_is_preview(self):
        self.review()
        with closing(open_review(self.report, readonly=True)) as conn:
            report_id = metadata(conn)['report_id']
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = main(['--db', str(self.db), 'db-metadata-apply', '--report', str(self.report),
                         '--confirm', report_id, '--accept-metadata-loss', '--server-stopped',
                         '--backup-dir', str(self.backups)])
        self.assertEqual(code, 0, out.getvalue())
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = main(['--db', str(self.db), 'db-metadata-backup-purge', '--report', str(self.report)])
        self.assertEqual(code, 0)


class DifferenceTests(unittest.TestCase):
    def test_lists_are_unordered_and_new_current_values_do_not_count(self):
        self.assertEqual(list(differences({'tags': ['a', 'b']}, {'tags': ['b', 'c', 'a']})), [])
        self.assertEqual(list(differences({'tags': ['lost']}, {'tags': ['new']})),
                         [('tags[]', 'historical_list_member_missing', 'lost', ['new'])])

    def test_nested_types_missing_and_empty_follow_coverage_semantics(self):
        changes = list(differences({'exif': {'latitude': 1}, 'old': None}, {'exif': {'latitude': '1'}}))
        self.assertIn(('exif.latitude', 'type_changed', 1, '1'), changes)
        self.assertIn(('old', 'missing_field', None, None), changes)
        self.assertEqual(list(differences({'old': ''}, {'old': 'new'})), [])

    def test_locations_show_actual_changed_path_when_role_is_unique(self):
        changes = list(differences({'locations': [{'role': 'source', 'path': '/old'}]},
                                   {'locations': [{'role': 'source', 'path': '/new'},
                                                  {'role': 'managed', 'path': '/managed'}]}))
        self.assertIn(('locations[].path', 'value_changed', '/old', '/new'), changes)


if __name__ == '__main__':
    unittest.main()
