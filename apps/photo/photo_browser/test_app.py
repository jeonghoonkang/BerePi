import os
import tempfile
import unittest
from pathlib import Path
from test_support import create_app


class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        (self.root / '하위 폴더').mkdir()
        (self.root / '사진.JPG').write_bytes(b'image')
        (self.root / '하위 폴더' / 'clip.mp4').write_bytes(b'0123456789')
        (self.root / 'private.txt').write_text('not media')
        os.utime(self.root / '사진.JPG', (1700000000, 1700000000))
        self.client = create_app(self.root, self.root, self.root / 'db').test_client()

    def tearDown(self):
        self.temp.cleanup()

    def test_photo_browser_license_in_guide(self):
        readme = self.client.get('/guide/README.md').get_data(as_text=True)
        self.assertIn('href="LICENSE"', readme)
        self.assertIn('href="LICENSE#photo-browser-personal-use-license"', readme)
        response = self.client.get('/guide/LICENSE')
        self.assertEqual(response.status_code, 200)
        text = response.get_data(as_text=True)
        self.assertIn('무료 개인 사용', text)
        self.assertIn('사전 서면 허가', text)
        self.assertIn('재배포', text)
        self.assertIn('id="photo-browser-personal-use-license"', text)
        self.assertIn('Free Personal Use', text)
        self.assertIn('prior written permission', text)
        self.assertIn('Redistribution', text)
        korean, english = text.split('id="photo-browser-personal-use-license"', 1)
        for version in (korean, english):
            self.assertIn('Adobe Photoshop', version)
            self.assertIn('Photo Browser API', version)
            self.assertIn('BSD 2-Clause', version)
        self.assertIn('이 라이선스에 동의한 이용자', korean)
        self.assertIn('직접 호출하여', korean)
        self.assertIn('소급 적용되지 않습니다', korean)
        self.assertIn('If you accept this license', english)
        self.assertIn('call it directly', english)
        self.assertIn('does not retroactively apply', english)
        self.assertEqual(self.client.get('/guide/app.py').status_code, 404)

    def test_navigation_and_recursive_scan(self):
        result = self.client.get('/api/browse', query_string={'path': str(self.root)}).json
        self.assertIsNone(result['parent'])
        self.assertIn('하위 폴더', [directory['name'] for directory in result['directories']])
        self.assertEqual(len(result['media']), 1)
        self.assertEqual(result['media'][0]['date'], __import__('datetime').datetime.fromtimestamp(1700000000).strftime('%Y-%m-%d'))
        result = self.client.get('/api/browse', query_string={'path': str(self.root), 'recursive': '1'}).json
        self.assertEqual(len(result['media']), 2)
        child = self.client.get('/api/browse', query_string={'path': str(self.root / '하위 폴더')}).json
        self.assertEqual(child['parent'], str(self.root))

    def test_all_formats_are_browsable_and_served(self):
        formats = {'jpg': False, 'jpeg': False, 'png': False, 'gif': False,
                   'webp': False, 'mov': True, 'avi': True, 'mp4': True}
        folder = self.root / 'formats'
        folder.mkdir()
        for extension in formats:
            (folder / f'file.{extension.upper()}').write_bytes(b'0123456789')
        result = self.client.get('/api/browse', query_string={'path': str(folder)}).json
        self.assertEqual(len(result['media']), len(formats))
        for item in result['media']:
            with self.subTest(name=item['name']):
                self.assertEqual(item['video'], formats[Path(item['name']).suffix[1:].lower()])
                with self.client.get('/media', query_string={'path': item['path']}, headers={'Range': 'bytes=2-5'}) as response:
                    self.assertEqual(response.status_code, 206)
                    self.assertEqual(response.data, b'2345')

    def test_scan_limit(self):
        for index in range(110):
            (self.root / '하위 폴더' / f'{index:03}.jpg').write_bytes(b'image')
        client = create_app(self.root, self.root, self.root / 'db', limit=100).test_client()
        result = client.get('/api/browse', query_string={'recursive': '1'}).json
        self.assertEqual(len(result['media']), 100)
        self.assertEqual(result['limit'], 100)
        self.assertTrue(result['truncated'])
        result = client.get('/api/browse').json
        self.assertEqual(len(result['media']), 1)
        self.assertFalse(result['truncated'])
        for invalid in (0, -1, 'abc'):
            with self.assertRaises(__import__('argparse').ArgumentTypeError):
                create_app(self.root, self.root, self.root / 'db', limit=invalid)

    def test_browse_batches_and_total_size(self):
        folder = self.root / 'batches'
        folder.mkdir()
        for index in range(7):
            (folder / f'{index}.jpg').write_bytes(b'x' * (index + 1))
        (folder / 'ignored.txt').write_bytes(b'ignored')
        client = create_app(self.root, self.root, self.root / 'db', limit=3).test_client()
        paths = []
        for offset, count, truncated in ((0, 3, True), (3, 3, True), (6, 1, False), (7, 0, False)):
            page = client.get('/api/browse', query_string={'path': str(folder), 'offset': offset}).json
            self.assertEqual(page['total'], 7)
            self.assertEqual(page['total_bytes'], 28)
            self.assertEqual(len(page['media']), count)
            self.assertEqual(page['truncated'], truncated)
            self.assertEqual(page['next_offset'], offset + count)
            paths.extend(item['path'] for item in page['media'])
        self.assertEqual(len(set(paths)), 7)
        for offset in ('-1', 'abc', '1.5'):
            self.assertEqual(client.get('/api/browse', query_string={'offset': offset}).status_code, 400)
        exact = client.get('/api/browse', query_string={'path': str(folder), 'offset': 4}).json
        self.assertFalse(exact['truncated'])
        empty = self.root / 'empty'
        empty.mkdir()
        page = client.get('/api/browse', query_string={'path': str(empty)}).json
        self.assertEqual((page['total'], page['total_bytes'], page['media']), (0, 0, []))

    def test_media_range_and_access_boundary(self):
        response = self.client.get('/media', query_string={'path': str(self.root / '하위 폴더' / 'clip.mp4')}, headers={'Range': 'bytes=2-5'})
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.data, b'2345')
        response.close()
        self.assertEqual(self.client.get('/media', query_string={'path': str(self.root / 'private.txt')}).status_code, 404)
        self.assertEqual(self.client.get('/api/browse', query_string={'path': '/'}).status_code, 403)
        try:
            (self.root / 'escape.jpg').symlink_to('/etc/passwd')
        except OSError:
            return  # Windows accounts without symlink privileges.
        self.assertEqual(self.client.get('/media', query_string={'path': str(self.root / 'escape.jpg')}).status_code, 403)

    def test_corrupt_job_history_is_preserved_and_does_not_block_startup(self):
        jobs = self.root / 'recovery' / 'db' / 'jobs'
        jobs.mkdir(parents=True)
        broken = b'{"job_id":"broken", "result": [1,2'
        (jobs / 'broken.json').write_bytes(broken)
        (jobs / 'invalid.json').write_text('[]')
        client = create_app(self.root, self.root, jobs.parent).test_client()
        response = client.get('/api/jobs')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['total'], 2)
        self.assertTrue(all(job['status'] == 'failed' for job in response.json['items']))
        backups = list((jobs / 'corrupt').glob('*.bak'))
        self.assertEqual(len(backups), 2)
        self.assertIn(broken, [p.read_bytes() for p in backups])
        self.assertEqual(client.get('/').status_code, 200)
        restarted = create_app(self.root, self.root, jobs.parent).test_client()
        self.assertEqual(restarted.get('/api/jobs').json['total'], 2)
        self.assertEqual(len(list((jobs / 'corrupt').glob('*.bak'))), 2)

    def test_page_and_missing_folder(self):
        self.assertEqual(self.client.get('/').status_code, 200)
        response = self.client.get('/static/app.js')
        self.assertEqual(response.status_code, 200)
        response.close()
        self.assertEqual(self.client.get('/api/browse', query_string={'path': str(self.root / 'missing')}).status_code, 404)


if __name__ == '__main__':
    unittest.main()
