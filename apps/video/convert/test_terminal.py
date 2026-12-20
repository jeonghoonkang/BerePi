from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import create_app
from converter import Converter
from ssh_terminal import command


class TerminalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        app = create_app(Converter(root, root / 'state.json'), 'test-password')
        self.pool = app.extensions['terminals']
        self.addCleanup(self.pool.shutdown)
        self.client = app.test_client()
        self.headers = {'Origin':'http://localhost'}
        self.body = dict(ip='127.0.0.1', port=22, user='tester')

    def test_validation(self):
        for invalid in [dict(ip='-o'), dict(ip='host.example'), dict(user='a b'),
                        dict(user='-v'), dict(port=65536), dict(port=0), dict(rows=-1)]:
            with patch('ssh_terminal.subprocess.Popen') as spawn:
                response = self.client.post('/ssh/open', json=self.body | invalid, headers=self.headers)
                self.assertEqual(response.status_code, 400, response.json)
                spawn.assert_not_called()
        with patch('ssh_terminal.shutil.which', return_value='/usr/bin/ssh'):
            args = command(self.body | {'ip':'::1'}, Path('/tmp/known_hosts'))
            self.assertEqual(args[-1], '::1')
            self.assertIn('StrictHostKeyChecking=ask', args)
            self.assertIn('IdentityAgent=none', args)

    @patch('ssh_terminal.Session')
    def test_local_and_remote_access(self, session):
        session.return_value.started = 123
        for origin in ({}, {'Origin':'http://elsewhere'}):
            self.assertEqual(self.client.post('/ssh/open', json=self.body, headers=origin).status_code, 403)
        peer = dict(environ_overrides={'REMOTE_ADDR':'192.0.2.8'}, json=self.body)
        auth = ('berepi','test-password')
        self.assertEqual(self.client.post('/ssh/open', **peer, auth=auth, headers=self.headers).status_code, 403)
        peer.update(base_url='https://video.test', headers={'Origin':'https://video.test'})
        self.assertEqual(self.client.post('/ssh/open', **peer).status_code, 401)
        session.assert_not_called()
        response = self.client.post('/ssh/open', **peer, auth=auth)
        self.assertEqual(response.json['started'], 123)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        token = response.json['token']
        self.assertEqual(self.client.post('/ssh/exchange', headers=self.headers,
                                         json={'token':'wrong'}).status_code, 400)
        self.assertEqual(self.client.post('/ssh/close', headers=self.headers,
                                         json={'token':token}).status_code, 200)
        session.return_value.close.assert_called_once()

    @patch('ssh_terminal.Session')
    def test_idle_cleanup(self, session):
        session.return_value.started = 123
        session.return_value.last_poll = session.return_value.last_input = -1000
        self.client.post('/ssh/open', json=self.body, headers=self.headers)
        self.pool.timer.cancel()
        self.pool.reap()
        self.assertFalse(self.pool.sessions)
        session.return_value.close.assert_called_once()
