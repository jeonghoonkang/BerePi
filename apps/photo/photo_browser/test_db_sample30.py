"""Run with python3 test_db_sample30.py [--source PHOTO_FOLDER]."""
import argparse
import hashlib
import os
from pathlib import Path
import random
import shutil
import tempfile
import time
import unittest

from PIL import Image

from library import EXTENSIONS, Library, atomic_json, read_json
from retention import DEFAULTS, Retention
from storage_usage import StorageUsage

LIMIT = 30


def sample_files(root):
    """Seeded reservoir sample with at most 30 paths held in memory."""
    rng = random.Random(30)
    selected = []
    count = 0
    for folder, directories, names in os.walk(root):
        directories[:] = sorted(d for d in directories if not d.startswith('.'))
        for name in sorted(names):
            path = Path(folder) / name
            if name.startswith('.') or path.suffix.lower() not in EXTENSIONS or path.is_symlink() or not path.is_file():
                continue
            count += 1
            if count <= LIMIT:
                selected.append(path)
            else:
                index = rng.randrange(count)
                if index < LIMIT:
                    selected[index] = path
    if count < LIMIT:
        raise ValueError(f'지원되는 미디어 파일이 {count}개입니다. 30개 이상인 폴더를 지정하세요.')
    return selected


def checksum(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


class SampleTest(unittest.TestCase):
    source = None

    def test_five_features(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            source = root / 'source'
            source.mkdir()
            if self.source:
                for i, path in enumerate(sample_files(self.source)):
                    shutil.copy2(path, source / f'{i:02d}{path.suffix}')
            else:
                for i in range(LIMIT):
                    Image.new('RGB', (12, 12), (i * 8, 20, 40)).save(source / f'{i:02d}.png')
            self.check_library(root, source)

    def check_library(self, root, source):
        db = root / 'db'
        library = Library(db, root)
        library.save_config({'managed_root': str(root / 'managed'), 'scan_min_free_mb': 32,
                             'sources': [{'source_id': 'sample', 'root': str(source), 'protocol': 'file'}]})
        library.scan('sample')
        self.assertEqual(len(library.items()), LIMIT)
        self.assertEqual(library.merge()['status'], 'completed')
        items = library.items()
        media = {Path(loc['path']): item['sha256'] for item in items for loc in item['locations']}
        self.assertTrue(all(any(loc['role'] == 'managed' for loc in item['locations']) for item in items))
        # Create two groups even when all photos share one capture month.
        items[0]['classification']['category_id'] = 'sample_group'
        library.commit(items)
        index = db / 'index.json'
        before = read_json(index)
        items[0]['classification']['tags'] = ['sample']
        library.commit(items)
        current = read_json(index)
        paths = {entry['path'] for entry in current['chunks']}
        self.assertGreaterEqual(len(paths), 2)
        self.assertEqual(len(paths - {entry['path'] for entry in before['chunks']}), 1)
        self.assertEqual(before['duplicates'], current['duplicates'])
        library.commit(library.items())
        self.assertEqual(read_json(index), current)

        usage = StorageUsage(db, root)
        initial = usage.measure()
        store = Retention(db)
        self.assertEqual(store.run()['status'], 'off')
        # Only synthetic historical JSON is eligible for removal in this sandbox.
        old = []
        for i, age in enumerate((100, 90, 80, 70, 60, 5)):
            path = db / 'media' / 'fixture' / f'media_{i:032x}_000001.json'
            atomic_json(path, {'items': library.items()})
            stamp = time.time() - age * 86400
            os.utime(path, (stamp, stamp))
            old.append(path)
        atomic_json(db / 'recovery.json', {'path': old[0].relative_to(db).as_posix()})
        measured = usage.measure()
        self.assertGreater(measured['db_growth']['today'], 0)
        self.assertGreater(measured['db_breakdown']['unreferenced'], initial['db_breakdown']['unreferenced'])
        store.save(dict(DEFAULTS, mode='preview'))
        preview = store.run()
        self.assertEqual(preview.get('candidates'), 2, preview)
        self.assertTrue(all(path.exists() for path in old))
        store.save(dict(DEFAULTS, mode='auto'))
        result = store.run()
        self.assertEqual(result.get('deleted'), 2, result)
        self.assertEqual([path.exists() for path in old], [True, False, False, True, True, True])
        self.assertEqual(store.run()['status'], 'waiting')
        self.assertEqual(store.run(force=True)['deleted'], 0)
        self.assertEqual(read_json(index), current)
        self.assertEqual(len(library.items()), LIMIT)
        for path, expected in media.items():
            self.assertEqual(checksum(path), expected)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, help='30개를 추출할 원본 미디어 폴더')
    SampleTest.source = parser.parse_args().source
    unittest.main(argv=[__file__], verbosity=2)
