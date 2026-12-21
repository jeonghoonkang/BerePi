import shutil
import unittest
from pathlib import Path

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
