from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from app import create_app, network_password
from converter import Converter


class ConversionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.state = self.root / 'state.json'
        self.engine = Converter(self.root, self.state)
        self.client = create_app(self.engine).test_client()

    def run_job(self, source, output=''):
        self.engine.start(source, output)
        self.engine.worker.join(20)
        self.assertFalse(self.engine.worker.is_alive())
        return self.engine.data['history'][0]

    def test_external_auth(self):
        password = network_password(self.root)
        self.assertEqual(password, network_password(self.root))
        self.assertEqual((self.root / 'network-password').stat().st_mode & 0o077, 0)
        client = create_app(self.engine, password).test_client()
        peer = {'REMOTE_ADDR':'192.0.2.4'}
        for url in ['/', '/state', '/results', '/videos', '/browse']:
            self.assertEqual(client.get(url, environ_overrides=peer).status_code, 401)
            with client.get(url, environ_overrides=peer, auth=('berepi', password)) as response:
                self.assertEqual(response.status_code, 200)
        self.assertEqual(client.post('/trash-original', json={}, environ_overrides=peer,
                                     auth=('berepi', 'wrong')).status_code, 401)
        self.assertEqual(client.get('/', base_url='http://other').status_code, 401)

    def test_paths_and_history(self):
        self.assertEqual(self.client.get('/browse?path=..').status_code, 400)
        self.assertEqual(self.client.post('/start', json={}, headers={'Origin':'http://other'}).status_code, 403)
        for i in range(12):
            (self.root / f'{i}.AVI').touch()
            (self.root / f'{i}.mp4').write_bytes(b'preserve')
            self.assertEqual(self.run_job(f'{i}.AVI', '.')['skipped'], 1)
            self.assertEqual((self.root / f'{i}.mp4').read_bytes(), b'preserve')
        saved = Converter(self.root, self.state).data
        self.assertEqual(self.client.get('/results').json['rows'], [])
        self.assertEqual(len(saved['history']), 10)
        self.assertEqual(len(saved['inputs']), 10)
        self.assertEqual(saved['inputs'][-1], str(self.root / '2.AVI'))

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
    def test_resume_and_nested_output(self):
        folder = self.root / 'input' / '하위 폴더'
        folder.mkdir(parents=True)
        src = folder / 'test.MKV'
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=96x64:rate=24',
                        '-t','62','-c:v','libx264',str(src)], check=True)
        original = self.engine.command

        def interrupt(args, progress=None):
            if '-ss' in args and args[args.index('-ss')+1] == '30':
                self.engine.pause()
            return original(args, progress)

        with patch.object(self.engine, 'command', interrupt):
            self.assertEqual(self.run_job('input')['status'], 'paused')
        target = self.root / 'input/mp4/하위 폴더/test.mp4'
        self.assertFalse(target.exists())
        self.engine = Converter(self.root, self.state)
        job = self.run_job('input')
        self.assertEqual(job['status'], 'complete', job)
        self.assertEqual(job['resumed'], 30)
        frames = subprocess.check_output(['ffprobe','-v','error','-show_entries','stream=nb_frames',
                                          '-of','csv=p=0',str(target)])
        self.assertEqual(int(frames), 62*24)
        self.assertTrue(src.exists())
        self.assertEqual(self.run_job('input')['skipped'], 1)
        client = create_app(Converter(self.root, self.state)).test_client()
        row, = client.get('/results').json['rows']
        self.assertEqual((row['before'], row['after']), (src.stat().st_size, target.stat().st_size))
        self.assertTrue(row['source_ok'] and row['target_ok'])
        with patch('recycle.trash') as send:
            self.assertEqual(client.post('/trash-original', json={'id':'fake'}).status_code, 400)
            target.write_bytes(b'changed')
            self.assertEqual(client.post('/trash-original', json={'id':row['id']}).status_code, 400)
            self.assertFalse(client.get('/results').json['rows'][0]['target_ok'])
            send.assert_not_called()

    def test_mp4_selection(self):
        file = self.root / 'example.MP4'
        file.write_bytes(b'old')
        (self.root / 'link.mp4').symlink_to(file)
        (self.root / 'video.mov').touch()
        videos = self.client.get('/videos').json
        self.assertEqual(len(videos['files']), 1)
        item = videos['files'][0]
        self.assertEqual(item['size'], 3)
        file.write_bytes(b'changed')
        with patch('recycle.trash') as send:
            for name in ['example.MP4', '../example.MP4', 'video.mov', 'link.mp4']:
                response = self.client.post('/trash', json={**item,'folder':'.','name':name})
                self.assertEqual(response.status_code, 400)
            send.assert_not_called()

    @unittest.skipUnless(__import__('sys').platform == 'darwin', 'macOS Trash')
    def test_os_trash_and_restore(self):
        path = self.root / (self.root.name + ' 복원.mp4')
        path.write_bytes(b'original')
        item = self.client.get('/videos').json['files'][0]
        response = self.client.post('/trash', json={**item,'folder':'.'})
        self.assertEqual(response.status_code, 200, response.json)
        self.assertFalse(path.exists())
        client = create_app(Converter(self.root, self.state)).test_client()
        record = client.get('/videos').json['deleted'][0]
        path.write_bytes(b'collision')
        self.assertEqual(client.post('/restore', json={**record,'folder':'.'}).status_code, 400)
        self.assertEqual(path.read_bytes(), b'collision')
        path.unlink()
        response = client.post('/restore', json={**record,'folder':'.'})
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(path.read_bytes(), b'original')
        self.assertFalse(client.get('/videos').json['deleted'])
