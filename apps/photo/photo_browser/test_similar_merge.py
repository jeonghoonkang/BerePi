import os
import shutil
import unittest
from pathlib import Path

from PIL import Image

from library import read_json
from similar_photos import SimilarPhotos
import test_photo_capacity


class SimilarMergeTests(unittest.TestCase):
    setUp = test_photo_capacity.CapacityTests.setUp
    scan_both = test_photo_capacity.CapacityTests.scan_both

    def search(self, ids=('A',), limit=50000, stopped=False):
        return SimilarPhotos(self.library).scan(list(ids), limit, lambda _: None, lambda: stopped)

    def local_pair(self):
        other = self.a / 'extra.png'
        shutil.copy2(self.image, other)
        self.library.scan('A')
        return other

    def test_same_source_preview_copy_and_repeat_use_latest_run(self):
        other = self.local_pair()
        preview = self.library.merge(source_id='A', preview=True)
        self.assertEqual(preview['similar_db']['status'], 'missing')
        self.assertEqual(preview['destination_count'], 1)
        store = SimilarPhotos(self.library)
        self.assertFalse(store.root.exists())
        self.search()
        self.search()
        before = store.db.read_bytes()
        preview = self.library.merge(source_id='A', preview=True)
        self.assertEqual(preview['destination_count'], 1)
        self.assertFalse(list(self.managed.rglob('*.png')))
        self.assertEqual(preview['renamed_count'], 0)
        result = self.library.merge(source_id='A')
        self.assertEqual(result['similar_db'], preview['similar_db'])
        self.assertEqual(result['similar_db']['runs'], [dict(run_id=2, result_version=1)])
        self.assertEqual(result['similar_db']['matched_files'], 2)
        self.assertEqual(result['disk_space']['copy_files'], 1)
        self.assertEqual(result['disk_space']['copy_bytes'], other.stat().st_size)
        self.assertEqual([op['status'] for op in result['operations']], ['copied', 'reused'])
        self.assertEqual({op['similar_match']['run_id'] for op in result['operations']}, {2})
        self.assertEqual(len(list(self.managed.rglob('*.png'))), 1)
        self.assertEqual(self.image.read_bytes(), other.read_bytes())
        files = result['history_report']['files']
        self.assertEqual(read_json(Path(files['json']))['similar_db'], result['similar_db'])
        self.assertIn('#2 v1', Path(files['html']).read_text())
        self.assertEqual(self.library.merge(source_id='A')['fast_skipped_count'], 2)
        self.assertEqual(store.db.read_bytes(), before)
        self.assertFalse(store.copies.exists())

    def test_scoped_merge_uses_verified_peer_without_merging_other_sources(self):
        self.scan_both()
        self.search(['A', 'B'])
        first = self.library.merge(source_id='A')
        self.assertEqual(len(first['operations']), 1)
        self.assertEqual(first['operations'][0]['status'], 'copied')
        second = self.library.merge(source_id='B')
        self.assertEqual(second['similar_db']['matched_files'], 1)
        self.assertEqual(second['operations'][0]['status'], 'reused')
        self.assertEqual(second['operations'][0]['destination'], first['operations'][0]['destination'])
        self.assertEqual(second['disk_space']['copy_bytes'], 0)

    def test_new_identical_files_share_without_claiming_search_membership(self):
        self.local_pair()
        self.search()
        shutil.copy2(self.image, self.a / 'new.png')
        self.library.scan('A')
        result = self.library.merge()
        self.assertEqual(result['similar_db']['matched_files'], 2)
        self.assertEqual(result['disk_space']['copy_files'], 1)
        self.assertEqual(len(list(self.managed.rglob('*.png'))), 1)
        self.assertEqual(sum('similar_match' in op for op in result['operations']), 2)

    def test_stale_signature_and_changed_catalog_do_not_certify_a_match(self):
        other = self.local_pair()
        self.search()
        os.utime(other, ns=(other.stat().st_atime_ns, other.stat().st_mtime_ns + 10**9))
        stale = self.library.merge(preview=True)
        self.assertEqual(stale['similar_db']['skipped'], 1)
        self.assertEqual(stale['destination_count'], 1)
        self.assertEqual(stale['similar_db']['matched_files'], 0)
        self.search()
        with SimilarPhotos(self.library).connect() as db:
            db.execute("UPDATE photos SET sha=?", ('0'*64,))
        self.assertEqual(self.library.merge(preview=True)['similar_db']['matched_files'], 0)

    def test_source_changed_after_preflight_is_not_silently_shared(self):
        self.local_pair()
        self.search()
        source = Path(self.library.items()[-1]['locations'][0]['path'])
        def edit(state):
            if state.get('current_action') == 'copied' and state.get('processed') == 1:
                source.write_bytes(b'external change')
        result = self.library.merge(progress=edit)
        self.assertEqual([op['status'] for op in result['operations']], ['copied', 'error'])
        self.assertIn('원본이 변경', result['operations'][1]['error'])

    def test_incomplete_or_stopped_run_never_falls_back_to_old_memberships(self):
        self.local_pair()
        self.search()
        self.search(stopped=True)
        preview = self.library.merge(preview=True)
        self.assertEqual(preview['similar_db']['matched_files'], 0)
        self.assertEqual(preview['destination_count'], 1)
        for name in ('x.png', 'y.png'):
            shutil.copy2(self.image, self.a / name)
        result = self.search(limit=1)
        self.assertEqual(result['remaining'], 1)
        self.assertEqual(self.library.merge(preview=True)['similar_db']['matched_files'], 0)
        self.search()
        self.assertEqual(self.library.merge(preview=True)['destination_count'], 1)

    def test_restart_revalidates_managed_target(self):
        self.local_pair()
        self.search()
        stop = []
        def pause(state):
            if state.get('processed') == 1:
                stop.append(True)
        first = self.library.merge(source_id='A', progress=pause, stopped=lambda: bool(stop))
        self.assertEqual(first['status'], 'stopped')
        resumed = self.library.merge(resume=first['merge_id'])
        self.assertEqual(resumed['disk_space']['copy_files'], 0)
        self.assertEqual([op['status'] for op in resumed['operations']], ['copied', 'reused'])

    def test_corrupt_managed_file_is_never_trusted(self):
        self.scan_both()
        self.search(['A', 'B'])
        first = self.library.merge(source_id='A')
        target = Path(first['operations'][0]['destination'])
        target.write_bytes(b'X' * target.stat().st_size)
        second = self.library.merge(source_id='B')
        self.assertEqual(second['operations'][0]['status'], 'copied')
        self.assertNotEqual(second['operations'][0]['destination'], str(target))

    def test_unreadable_db_falls_back_without_initializing_or_repairing_it(self):
        self.local_pair()
        store = SimilarPhotos(self.library)
        store.db.parent.mkdir(parents=True)
        store.db.write_bytes(b'invalid')
        result = self.library.merge()
        self.assertEqual(result['similar_db']['status'], 'unavailable')
        self.assertEqual(result['disk_space']['copy_files'], 1)
        self.assertEqual(store.db.read_bytes(), b'invalid')

    def test_similar_but_different_and_deleted_files_are_excluded(self):
        other = self.local_pair()
        Image.new('RGB', (40, 30), (251, 1, 1)).save(other, compress_level=0)
        self.library.scan('A', full=True)
        self.search()
        result = self.library.merge(preview=True)
        self.assertEqual(result['similar_db']['matched_files'], 0)
        self.assertEqual(result['destination_count'], 2)
        shutil.copy2(self.image, other)
        self.library.scan('A', full=True)
        self.search()
        store = SimilarPhotos(self.library)
        item, = store.suggestions(['A'], False)
        store.remove(dict(item, source_ids=['A']))
        self.assertEqual(self.library.merge(preview=True)['similar_db']['matched_files'], 0)
