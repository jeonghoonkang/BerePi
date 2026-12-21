import shutil
import time
import unittest
from pathlib import Path

from PIL import Image

from similar_photos import SimilarPhotos
import test_photo_capacity


class ManagedDuplicatesTests(unittest.TestCase):
    setUp = test_photo_capacity.CapacityTests.setUp
    scan_both = test_photo_capacity.CapacityTests.scan_both
    url = '/api/managed-duplicates'

    def test_search_select_and_restore(self):
        original = self.scan_both()
        self.library.merge()
        client = self.app.test_client()
        def groups():
            return client.get(self.url).get_json()['groups']
        def remove(copies):
            return client.post(self.url + '/trash', json=dict(sha=group['sha'], copies=copies),
                               headers={'X-Photo-Browser': '1'})

        self.assertEqual(groups(), [])
        SimilarPhotos(self.library).scan(['A', 'B'], 100, lambda _: None, lambda: False)
        self.assertEqual(groups(), [])  # Two DB entries share one physical path.
        items = self.library.items()
        keep = Path(self.library.managed_location(items[0])['path'])
        other = keep.with_name('legacy.png')
        shutil.copy2(keep, other)
        self.library.managed_location(items[1])['path'] = str(other)
        self.library.commit(items)
        group, = groups()
        copies = group['copies']
        self.assertEqual({c['path'] for c in copies}, {str(keep), str(other)})
        selected = [c for c in copies if c['path'] == str(other)]
        self.assertEqual(remove(copies).status_code, 400)
        keep.write_bytes(b'x' * other.stat().st_size)
        self.assertEqual(remove(selected).status_code, 400)
        self.assertTrue(other.exists())
        shutil.copy2(other, keep)
        result = remove(selected)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.json['moved'], 1)
        self.assertFalse(other.exists())
        self.assertEqual(keep.read_bytes(), original.read_bytes())
        self.assertEqual(groups(), [])
        self.library.restore(result.json['trash_id'])
        self.assertEqual(groups(), [group])

    def test_folder_preview_revalidates_and_moves_only_matching_copies(self):
        second_image = self.a / 'second.png'
        Image.new('RGB', (40, 30), 'blue').save(second_image)
        shuffled_name = self.b / 'another-name.png'
        shutil.copy2(second_image, shuffled_name)
        unique_source = self.b / 'unique.png'
        Image.new('RGB', (40, 30), 'green').save(unique_source)
        original = self.scan_both()
        SimilarPhotos(self.library).scan(['A', 'B'], 100, lambda _: None, lambda: False)
        self.library.merge()

        keep_folder, remove_folder = self.managed / 'first', self.managed / 'second'
        items = self.library.items()
        managed_pairs = []
        unique_copy = None
        for item in items:
            if item['classification']['category_id'] != 'second':
                continue
            location = self.library.managed_location(item)
            path = Path(location['path'])
            if path.is_relative_to(remove_folder):
                unique_copy = path
                continue
            remove = (remove_folder / path.relative_to(keep_folder)).with_name('copy-' + path.name)
            remove.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, remove)
            location['path'] = str(remove)
            managed_pairs.append((path, remove))
        self.assertEqual(len(managed_pairs), 2)
        self.assertIsNotNone(unique_copy)
        self.library.commit(items)

        client = self.app.test_client()
        def post(endpoint, data):
            return client.post(self.url + endpoint, json=data, headers={'X-Photo-Browser': '1'})

        def apply(plan_id, expected_status):
            response = post('/folder-trash', dict(pair, plan_id=plan_id))
            self.assertEqual(response.status_code, 202, response.json)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                job = client.get('/api/jobs/' + response.json['job_id']).json
                if job['status'] in ('completed', 'failed'):
                    self.assertEqual(job['status'], expected_status, job)
                    return job
                time.sleep(.01)
            self.fail('일괄 이동 작업이 끝나지 않았습니다.')

        pair = dict(remove_folder=str(remove_folder), keep_folder=str(keep_folder))
        folders = client.get(self.url).json['folders']
        suggestion = next(folder for folder in folders if all(folder[key] == value for key, value in pair.items()))
        self.assertEqual((suggestion['files'], suggestion['groups']), (2, 2))
        self.assertEqual(suggestion['bytes'], sum(remove.stat().st_size for _, remove in managed_pairs))
        self.assertEqual(post('/folder-preview', dict(pair, keep_folder=str(self.a))).status_code, 400)
        preview = post('/folder-preview', pair)
        self.assertEqual(preview.status_code, 200, preview.json)
        self.assertEqual({row['remove']['path'] for row in preview.json['matches']},
                         {str(remove) for _, remove in managed_pairs})
        self.assertEqual({row['keep']['path'] for row in preview.json['matches']},
                         {str(keep) for keep, _ in managed_pairs})

        keep, remove = managed_pairs[0]
        keep.write_bytes(b'x' * remove.stat().st_size)
        failed = apply(preview.json['plan_id'], 'failed')
        self.assertIn('변경되었습니다', failed['error'])
        self.assertTrue(all(path.is_file() for _, path in managed_pairs))
        shutil.copy2(remove, keep)

        result = apply(preview.json['plan_id'], 'completed')['result']
        self.assertEqual(result['moved'], 2)
        for keep, remove in managed_pairs:
            self.assertTrue(keep.is_file())
            self.assertFalse(remove.exists())
        for path in (unique_copy, self.image, original, second_image, shuffled_name, unique_source):
            self.assertTrue(path.is_file())
        self.library.restore(result['trash_id'])
        self.assertTrue(all(keep.read_bytes() == remove.read_bytes() for keep, remove in managed_pairs))
