import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from cli import main
from library import read_json
from photo_capacity import MIB, PhotoSizes, estimate, load_profile, normalize, profile_path
from similar_photos import SimilarPhotos
from storage_usage import StorageUsage
from test_support import create_app


class CapacityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db = self.root / 'db'
        self.app = create_app(self.root, self.root, self.db)
        self.library = self.app.extensions['photo_library']
        self.managed = self.root / 'managed'
        self.a, self.b = self.root / 'a', self.root / 'b'
        for path in (self.a, self.b):
            path.mkdir()
        self.library.save_config(dict(managed_root=str(self.managed), scan_min_free_mb=32, sources=[
            dict(source_id='A', root=str(self.a), category='first'),
            dict(source_id='B', root=str(self.b), category='second')]))
        self.image = self.a / 'first.png'
        Image.new('RGB', (40, 30), 'red').save(self.image, compress_level=0)

    def baseline(self):
        self.library.scan('A')
        return Path(self.library.merge(source_id='A')['operations'][0]['destination'])

    def test_reuse_renamed_source_across_categories_and_repeat(self):
        target = self.baseline()
        shutil.copy2(self.image, self.b / 'different.png')
        self.library.scan('B')
        self.assertEqual(self.library.merge(source_id='B', preview=True)['operations'][0]['destination'], str(target))
        result = self.library.merge(source_id='B')
        self.assertEqual(result['disk_space']['copy_bytes'], 0)
        self.assertEqual(result['operations'][0]['status'], 'reused')
        self.assertEqual(result['operations'][0]['destination'], str(target))
        self.assertEqual(self.app.extensions['photo_workflow'].catalog(self.managed)['copied'], 2)
        chunks = list((self.db / 'media').rglob('*.json'))
        self.library.scan('B')
        with patch('library.digest', side_effect=AssertionError('repeat should be stat only')):
            repeat = self.library.merge(source_id='B')
        self.assertTrue(repeat['unchanged_merge'])
        self.assertEqual(chunks, list((self.db / 'media').rglob('*.json')))
        self.assertEqual(list(self.managed.rglob('*.png')), [target])
        self.assertEqual(read_json(Path(repeat['history_report']['files']['json']))['operations'], [])
        self.assertEqual(load_profile(self.db)['count'], 1)

    def test_no_change_summaries_have_bounded_paths(self):
        target = self.baseline()
        original = target.stat()
        def repeat():
            scan = self.library.scan('A')
            merge = self.library.merge(source_id='A')
            self.assertEqual(merge['disk_space']['copy_bytes'], 0)
            self.assertEqual(merge['summary_slot'], scan['summary_slot'])
            return {p for p in self.db.rglob('*') if p.is_file()}
        paths = repeat()
        self.assertEqual(repeat(), paths)
        self.assertEqual(target.stat().st_mtime_ns, original.st_mtime_ns)
        self.assertEqual(load_profile(self.db)['count'], 1)

    def test_corrupted_managed_copy_is_not_shared(self):
        target = self.baseline()
        target.write_bytes(b'x' * target.stat().st_size)
        shutil.copy2(self.image, self.b / 'different.png')
        self.library.scan('B')
        result = self.library.merge(source_id='B')
        self.assertEqual(result['operations'][0]['status'], 'copied')
        self.assertNotEqual(result['operations'][0]['destination'], str(target))

    def test_similar_managed_is_read_only_no_extra_exact_copy(self):
        target = self.baseline()
        store = SimilarPhotos(self.library)
        new = self.b / 'new.png'
        shutil.copy2(self.image, new)
        def scan():
            return store.scan(['B'], 50000, lambda _: None, lambda: False)
        self.assertEqual(scan()['managed'], 1)
        managed, source = store.page([], 0, False)['groups'][0]['items']
        self.assertTrue(managed['managed'])
        self.assertFalse(source['managed'])
        self.assertFalse(list(store.copies.iterdir()))
        self.assertEqual(scan()['processed'], 0)
        with self.app.test_client().get('/api/similar/' + managed['id'] + '/file?thumb=1') as preview:
            self.assertEqual(preview.mimetype, 'image/jpeg')
        with self.assertRaises(ValueError):
            store.remove(dict(source_ids=['B'], id=managed['id'], keep=source['id'], confirm_path=str(target)))
        self.assertTrue(target.exists())
        Image.new('RGB', (40, 30), (250, 0, 0)).save(new, compress_level=0)
        self.assertEqual(scan()['matched'], 1)
        self.assertEqual(len(list(store.copies.iterdir())), 1)
        self.assertEqual(scan()['processed'], 0)
        self.assertEqual(len(list(store.copies.iterdir())), 1)
        self.library.scan('B')
        self.assertEqual(self.library.merge(source_id='B')['operations'][0]['status'], 'copied')

    def test_recompare_when_baseline_changes(self):
        target = self.baseline()
        new = self.b / 'new.png'
        shutil.copy2(self.image, new)
        store = SimilarPhotos(self.library)
        def scan():
            return store.scan(['B'], 50000, lambda _: None, lambda: False)
        self.assertEqual(scan()['matched'], 1)
        Image.new('RGB', (40, 30), 'blue').save(target, compress_level=0)
        self.assertEqual(scan()['matched'], 0)
        self.assertEqual(store.page([], 0, False)['total'], 0)

    def test_distribution_and_portable_free_space(self):
        for name, size in [('one.jpg', 1), ('two.png', 2), ('big.webp', 12), ('film.mp4', 20), ('.trash/skip.jpg', 6)]:
            path = self.managed / name
            path.parent.mkdir(exist_ok=True)
            with path.open('wb') as f:
                f.truncate(size * MIB)
        usage = StorageUsage(self.db, self.root)
        usage.measure()
        profile = load_profile(self.db)
        self.assertEqual(profile['count'], 3)
        self.assertEqual(profile['average_bytes'], 5 * MIB)
        self.assertEqual(profile['max_bytes'], 12 * MIB)
        self.assertEqual(profile['counts'], [0, 1, 1, 0, 1, 0, 0])
        self.assertEqual(profile['distribution'][1]['percent'], 33.33)
        self.assertNotIn(str(self.root), json.dumps(profile))
        empty = self.root / 'clean' / 'db'
        export = self.root / 'transfer.json'
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main(['--db', str(self.db), 'storage-usage', '--export-profile', str(export)]), 0)
            self.assertEqual(main(['--db', str(empty), 'storage-usage', '--import-profile', str(export)]), 0)
        self.assertEqual(load_profile(empty), profile)
        with patch('photo_capacity.shutil.disk_usage', return_value=SimpleNamespace(free=572 * MIB)):
            capacity = estimate(empty, self.root)
            self.assertEqual((capacity['estimated_count'], capacity['max_size_count']), (12, 5))
        with patch('photo_capacity.shutil.disk_usage', return_value=SimpleNamespace(free=1)):
            self.assertEqual(estimate(empty, self.root)['estimated_count'], 0)

    def test_web_profile_import_and_empty_system(self):
        client = self.app.test_client()
        self.assertEqual(client.get('/api/storage-usage').json['photo_capacity']['assumed_bytes'], 5*MIB)
        samples = PhotoSizes()
        samples.add(self.image, 4*MIB)
        data = samples.profile('managed')
        with self.assertRaises(ValueError):
            normalize(dict(data, total_bytes=1))
        headers = {'X-Photo-Browser': '1'}
        self.assertEqual(client.post('/api/photo-profile', headers=headers, json={}).status_code, 400)
        self.assertEqual(client.post('/api/photo-profile', headers=headers, json=data).status_code, 200)
        self.assertEqual(client.get('/api/photo-profile').json, data)
        self.assertTrue(profile_path(self.db).is_file())
        self.app.extensions['storage_usage'].worker.join(3)
