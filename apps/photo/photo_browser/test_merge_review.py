import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from merge_review import MergeReview
from test_support import create_app


class MergeReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.managed = self.root / 'managed'
        app = create_app(self.root, self.root, self.root / 'db')
        self.client = app.test_client()
        self.library = app.extensions['photo_library']
        self.a = self.root / 'A' / '사진 1.jpg'
        self.b = self.root / 'B' / 'copy.jpg'
        self.a.parent.mkdir()
        self.b.parent.mkdir()
        Image.new('RGB', (10, 10), 'red').save(self.a)
        shutil.copy2(self.a, self.b)
        self.original = self.a.read_bytes()
        self.library.save_config(dict(managed_root=str(self.managed), scan_min_free_mb=32, sources=[
            dict(source_id=sid, root=str(self.root / sid), category=sid, owner_id='test', protocol='file')
            for sid in ('A', 'B')]))
        for sid in ('A', 'B'):
            self.library.scan(sid)

    def post(self, url, data):
        return self.client.post('/api/' + url, json=data, headers={'X-Photo-Browser': '1'})

    def job(self, url, data, expected='completed'):
        response = self.post(url, data)
        self.assertEqual(response.status_code, 202, response.json)
        for _ in range(500):
            job = self.client.get('/api/jobs/' + response.json['job_id']).json
            if job['status'] not in ('running', 'queued', 'stopping'):
                break
            time.sleep(.01)
        self.assertEqual(job['status'], expected, job.get('error'))
        return job.get('result', {})

    def page(self, view='groups'):
        return self.client.get('/api/merge-review?view=' + view).get_json()

    def merge(self, **options):
        return self.job('merge', dict(preview=False, **options))['post_merge']

    def legacy_copies(self):
        # Simulate two independently registered copies from an older library.
        self.library.merge()
        items = self.library.items()
        for item in items:
            target = self.library.merge_target(self.managed, item)
            loc = self.library.managed_location(item)
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(loc['path'], target)
                loc.update(path=str(target), uri=target.as_uri(), shared_managed=False)
        self.library.commit(items)
        review = self.merge()
        self.assertEqual(review['stage'], 'awaiting_choice', review)
        page = self.page()
        self.assertEqual(page['total'], 1)
        self.url = 'merge-review/' + review['review_id']
        copies = page['rows'][0]['copies']
        self.assertTrue(all(c['selectable'] for c in copies), copies)
        self.paths = [c['path'] for c in copies]
        self.assertEqual(len(self.paths), 2)
        self.assertTrue(all(Path(p).exists() for p in self.paths))

    def test_auto_verify_shared_copy_and_preview(self):
        self.assertNotIn('post_merge', self.job('merge', dict(preview=True)))
        self.assertEqual(self.page(), {})
        result = self.merge()
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['counts'], dict(verified=1, alternate=1, checked=2, missing=0,
                                                error=0, excluded=0, unscanned=0, ignored=0))
        self.assertEqual(self.page('alternate')['rows'][0]['destination'], self.page('verified')['rows'][0]['destination'])

    def test_scope_and_fresh_unscanned_files(self):
        self.b.unlink()
        (self.a.parent / 'new.jpg').write_bytes(b'unscanned')
        result = self.merge(source_id='A')
        self.assertEqual(result['sources'], ['A'])
        self.assertFalse(result['ok'])
        self.assertEqual(result['counts']['missing'], 1)
        self.assertEqual(result['counts']['error'], 0)
        self.assertEqual(self.page('unscanned')['rows'], self.page('missing')['rows'])

    def test_select_restore_and_reject_replay(self):
        self.legacy_copies()
        selected, retained = self.paths
        data = dict(action='trash', paths=[selected])
        self.assertEqual(self.post(self.url, data).status_code, 400)
        data.update(confirm_trash=True)
        for paths in (self.paths, [str(self.a)], [selected, str(self.b)]):
            self.job(self.url, dict(data, paths=paths), 'failed')
        self.assertTrue(all(Path(p).exists() for p in self.paths))
        result = self.job(self.url, data)['post_merge']
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['moved'], 1)
        self.assertEqual([c['path'] for c in self.page()['rows'][0]['copies'] if c['removed']], [selected])
        self.assertEqual(result['excluded_copies'], 1)
        self.assertEqual(result['counts']['excluded'], 1)
        self.assertEqual(self.page('excluded')['rows'][0]['destination'], retained)
        self.assertEqual(self.page('alternate')['total'], 1)
        self.assertFalse(Path(selected).exists())
        self.assertEqual([p.read_bytes() for p in (self.a, self.b, Path(retained))], [self.original] * 3)
        self.job(self.url, dict(action='exclude'), 'failed')
        self.library.restore(result['trash_id'])
        self.assertEqual(Path(selected).read_bytes(), self.original)

    def test_exclude_rechecks_original_bytes_and_reports_errors_separately(self):
        self.legacy_copies()
        self.a.write_bytes(b'X' * len(self.original))
        self.b.unlink()
        result = self.job(self.url, dict(action='exclude'))['post_merge']
        self.assertFalse(result['ok'])
        self.assertEqual(result['excluded_copies'], 2)
        self.assertEqual(result['counts']['missing'], 1)
        self.assertEqual(result['counts']['error'], 1)
        self.assertEqual(self.page('missing')['rows'][0]['path'], str(self.a))
        self.assertIn('copy.jpg', self.page('error')['rows'][0]['path'])
        self.assertTrue(all(Path(p).read_bytes() == self.original for p in self.paths))

    def test_stale_keeper_and_stale_token(self):
        self.legacy_copies()
        selected, keeper = self.paths
        Path(keeper).write_bytes(b'X' * len(self.original))
        self.job(self.url, dict(action='trash', confirm_trash=True, paths=[selected]), 'failed')
        self.assertEqual(Path(selected).read_bytes(), self.original)
        self.assertEqual(self.page()['review']['stage'], 'awaiting_choice')
        Path(keeper).write_bytes(self.original)
        self.merge()
        self.job(self.url, dict(action='exclude'), 'failed')

    def test_inventory_outside_catalog_and_scope_no_trash_or_symlinks(self):
        self.managed.mkdir(exist_ok=True)
        for name in ('v.mp4', 'other.mp4', '.trash/tmp.mp4'):
            path = self.managed / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b'video-test')
        (self.managed / 'link.mp4').symlink_to(self.managed / 'v.mp4')
        state = self.merge(source_id='A')
        self.assertEqual(state['copy_count'], 2)
        self.assertTrue(all(not c['selectable'] for c in self.page()['rows'][0]['copies']))
        url = 'merge-review/' + state['review_id']
        self.job(url, dict(action='trash', confirm_trash=True, paths=[str(self.managed / 'v.mp4')]), 'failed')
        self.assertTrue(self.job(url, dict(action='exclude'))['post_merge']['ok'])

    def test_stopped_and_read_error_do_not_claim_success(self):
        service = MergeReview(self.library)
        result = self.library.merge()
        state = service.after_merge(result, lambda p: None, lambda: True)['post_merge']
        self.assertEqual(state['stage'], 'stopped')
        with patch('merge_review.inspect', side_effect=OSError('test failure')):
            state = self.merge()
        self.assertFalse(state['ok'])
        self.assertEqual(self.page('error')['total'], 3)
        self.assertEqual(self.page('missing')['total'], 0)

    def test_inactive_missing_is_not_waived_and_ignored_files_are_separate(self):
        items = self.library.items()
        for item in items:
            item['lifecycle']['status'] = 'duplicate_archived'
        self.library.commit(items)
        (self.a.parent / 'notes.txt').write_text('not media')
        (self.b.parent / 'link.jpg').symlink_to(self.a)
        self.managed.mkdir(exist_ok=True)
        (self.managed / '.trash').mkdir()
        shutil.copy2(self.a, self.managed / '.trash' / self.a.name)
        result = self.merge()
        self.assertFalse(result['ok'], result)
        self.assertEqual(result['counts']['missing'], 2)
        self.assertEqual(result['counts']['excluded'], 2)
        self.assertEqual(result['counts']['ignored'], 2)
        self.assertEqual({row['reason'] for row in self.page('ignored')['rows']}, {'심볼릭 링크', '지원하지 않는 확장자'})
        self.assertEqual(self.page('excluded')['rows'], self.page('missing')['rows'])

    def test_failure_to_read_same_size_managed_is_not_a_proven_missing(self):
        from merge_review import inspect
        def read(path, tick):
            if path.is_relative_to(self.managed):
                raise PermissionError('unreadable')
            return inspect(path, tick)
        with patch('merge_review.inspect', side_effect=read):
            state = self.merge()
        self.assertFalse(state['ok'])
        self.assertEqual(state['counts']['error'], 3)
        self.assertEqual(state['counts']['missing'], 0)

    def test_folder_batch_waits_until_all_sources_complete(self):
        inbox = self.root / 'inbox'
        for name in ('X', 'Y'):
            (inbox / name).mkdir(parents=True)
            shutil.copy2(self.a, inbox / name / (name + '.jpg'))
        self.assertEqual(self.post('source-folders', dict(root=str(inbox))).status_code, 200)
        result = self.job('source-folders/sync', dict(root=str(inbox)))['post_merge']
        self.assertTrue(result['ok'], result)
        self.assertEqual(set(result['sources']), {'X', 'Y'})
        self.assertEqual(result['counts']['checked'], 2)

    def test_exclude_does_not_trust_pre_choice_managed_hash_or_trash(self):
        self.legacy_copies()
        for name in self.paths:
            path = Path(name)
            path.write_bytes(b'Z' * len(self.original))
        result = self.job(self.url, dict(action='exclude'))['post_merge']
        self.assertFalse(result['ok'])
        self.assertEqual(result['counts']['missing'], 2)
        self.assertEqual(result['counts']['alternate'], 0)

    def test_same_size_is_insufficient_and_paging_survives_reload(self):
        self.managed.mkdir(exist_ok=True)
        for n in range(26):
            (self.managed / f'{n}.mp4').write_bytes(bytes([n]) * 10)
        self.assertEqual(self.merge()['group_count'], 0)
        for n in range(26):
            shutil.copy2(self.managed / f'{n}.mp4', self.managed / f'copy{n}.mp4')
        review = self.merge()
        self.assertEqual(review['group_count'], 26)
        self.assertEqual(len(self.page()['rows']), 25)
        page = MergeReview(self.library).page('groups', 25)
        self.assertEqual(len(page['rows']), 1)
        self.assertEqual(page['review']['review_id'], review['review_id'])

    def test_registration_or_scope_change_invalidates_choice(self):
        self.legacy_copies()
        config = self.library.config()
        config['sources'][0]['category'] = 'new'
        self.library.save_config(config)
        self.job(self.url, dict(action='trash', confirm_trash=True, paths=self.paths[:1]), 'failed')
        self.assertTrue(all(Path(p).exists() for p in self.paths))
        self.assertFalse(self.library.trash_entries())
