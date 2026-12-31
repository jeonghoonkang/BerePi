import http.client
import io
import json
import stat
import sqlite3
import sys
import tempfile
import threading
import unittest
import warnings
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import server_routing as routing
from reliable_layer import memory_backups as backups
from reliable_layer.memory import ExplicitMemoryStore
from photo_memory import PhotoMemory


class UploadedBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.source = Path(self.temp.name) / 'explicit_memory.sqlite3'
        self.store = ExplicitMemoryStore(self.source)
        self.store.remember('a', '백업 원문')
        self.config = Path(self.temp.name)/'custom_targets.json'
        self.config.write_text(json.dumps({'targets':[{'name':'test','password':'private'}],'target_history':[]}))
        config_patch = patch.object(routing,'CONFIG_PATH',self.config)
        config_patch.start()
        self.addCleanup(config_patch.stop)
        # Windows test hosts cannot exercise Linux renameat2. Only simulate
        # cutover inside this temporary fixture; production never uses this.
        if sys.platform == 'win32':
            def exchange(current, staged):
                held = current.with_name('test-exchange-held')
                current.rename(held)
                staged.rename(current)
                held.rename(staged)
            swap = patch.object(backups, '_exchange', side_effect=exchange)
            swap.start()
            self.addCleanup(swap.stop)

    def archive(self):
        info = backups.create(self.source)
        stream = io.BytesIO()
        with backups.download(self.source, info['id']) as send:
            send(stream)
        return stream.getvalue()

    def test_routing_files_backup_preview_integrity_and_current_config_preserved(self):
        priorities = self.config.with_suffix('.priorities.json')
        priorities.write_text('{"models": []}')
        saved = self.config.read_bytes()
        row = backups.create(self.source,config_path=self.config)
        folder = Path(row['path'])
        self.assertEqual((folder/'routing/llm_targets.json').read_bytes(),saved)
        self.assertEqual((folder/'routing/llm_targets.priorities.json').read_bytes(),priorities.read_bytes())
        self.assertTrue(row['server_list_included'])
        self.assertEqual(row['server_count'],1)
        with backups.download(self.source,row['id']) as send:
            stream = io.BytesIO()
            send(stream)
        uploaded = Path(self.temp.name)/'routing.zip'
        uploaded.write_bytes(stream.getvalue())
        preview = backups.restore_uploaded(self.source,uploaded,preview=True)
        self.assertEqual(preview['server_count'],1)
        self.assertNotIn('private',json.dumps(preview))
        current = '{"targets": []}'
        self.config.write_text(current)
        automatic = backups.restore_uploaded(self.source,uploaded,config_path=self.config)
        self.assertEqual(self.config.read_text(),current)
        self.assertEqual((Path(automatic['path'])/'routing/llm_targets.json').read_text(),current)
        (folder/'routing/llm_targets.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'무결성'):
            backups.preview_selected(self.source,folder)

    def test_invalid_routing_config_does_not_publish_backup(self):
        for content in ('invalid','{"targets": {}}'):
            self.config.write_text(content)
            with self.assertRaises(ValueError):
                backups.create(self.source,config_path=self.config)
            self.assertEqual(backups.listing(self.source),[])
        self.config.unlink()
        with self.assertRaises(ValueError):
            backups.create(self.source,config_path=self.config)
        self.assertEqual(backups.listing(self.source),[])

    def settings_archive(self):
        self.config.with_suffix('.priorities.json').write_text('{"old": 1}')
        row = backups.create(self.source,config_path=self.config)
        path = Path(self.temp.name)/'settings.zip'
        with backups.download(self.source,row['id']) as send, path.open('wb') as output:
            send(output)
        digest = backups.restore_uploaded(self.source,path,preview=True)['archive_digest']
        return path,digest

    def test_selected_settings_restore_preserves_db_and_backs_up_current_config(self):
        path,digest = self.settings_archive()
        current = '{"targets": []}'
        self.config.write_text(current)
        priorities = self.config.with_suffix('.priorities.json')
        priorities.write_text('{"new": 2}')
        self.store.remember('a','현재 메모')
        result = backups.restore_uploaded_settings(self.source,path,config_path=self.config,
            expected_digest=digest,servers=True)
        self.assertEqual(json.loads(self.config.read_text())['targets'][0]['name'],'test')
        self.assertEqual(priorities.read_text(),'{"new": 2}')
        self.assertEqual((Path(result['path'])/'routing/llm_targets.json').read_text(),current)
        self.assertEqual(self.store.list_for_user('a')[0]['content'],'현재 메모')
        backups.restore_uploaded_settings(self.source,path,config_path=self.config,
            expected_digest=digest,priorities=True)
        self.assertEqual(json.loads(priorities.read_text()),{'old':1})

    def test_settings_restore_rejects_missing_selection_wrong_digest_and_backup_failure(self):
        path,digest = self.settings_archive()
        original = self.config.read_bytes()
        for options in ({},{'servers':True,'expected_digest':'0'*64}):
            args = dict(config_path=self.config,expected_digest=digest) | options
            with self.assertRaises(ValueError):
                backups.restore_uploaded_settings(self.source,path,**args)
        with patch.object(backups,'_snapshot',side_effect=OSError('full')), self.assertRaises(OSError):
            backups.restore_uploaded_settings(self.source,path,config_path=self.config,
                expected_digest=digest,servers=True,priorities=True)
        self.assertEqual(self.config.read_bytes(),original)

    def test_settings_second_file_failure_rolls_back_first(self):
        path,digest = self.settings_archive()
        self.config.write_text('{"targets": []}')
        before = self.config.read_bytes()
        real_replace = backups.os.replace
        def fail_priorities(source,target):
            if Path(target)==self.config.with_suffix('.priorities.json'):
                raise OSError('write failed')
            return real_replace(source,target)
        with patch.object(backups.os,'replace',side_effect=fail_priorities),self.assertRaises(OSError):
            backups.restore_uploaded_settings(self.source,path,config_path=self.config,
                expected_digest=digest,servers=True,priorities=True)
        self.assertEqual(self.config.read_bytes(),before)

    def test_settings_restore_rejects_old_zip_without_settings(self):
        path = Path(self.temp.name)/'old.zip'
        path.write_bytes(self.archive())
        digest = backups.restore_uploaded(self.source,path,preview=True)['archive_digest']
        with self.assertRaisesRegex(ValueError,'없습니다'):
            backups.restore_uploaded_settings(self.source,path,config_path=self.config,
                expected_digest=digest,servers=True)
        self.assertFalse(any(row['kind']=='automatic' for row in backups.listing(self.source)))

    def upload(self, data):
        path = Path(self.temp.name) / 'upload.zip'
        path.write_bytes(data)
        return backups.restore_uploaded(self.source, path)

    def test_downloaded_zip_restores_and_automatic_backup_can_undo(self):
        photos = PhotoMemory(self.source)
        image = photos.save_image('a', b'\xff\xd8\xfforiginal')
        photos.remember('a', image, 'OCR 원문')
        self.store.save_category_limits(dict(category_path=['업무'],max_count=7,max_bytes=123))
        data = self.archive()
        self.store.remember('b', '복원 전 최신')
        self.store.save_category_limits(dict(category_path=['업무'],max_count=9,max_bytes=123))
        automatic = self.upload(data)
        self.assertEqual(automatic['kind'], 'automatic')
        self.assertEqual(self.store.list_for_user('b'), [])
        self.assertIn('백업 원문', [row['content'] for row in self.store.list_for_user('a')])
        self.assertTrue(photos.path('a',image).is_file())
        self.assertEqual(self.store.category_limits()['업무']['max_count'],7)
        backups.restore(self.source, automatic['id'])
        self.assertEqual(self.store.list_for_user('b')[0]['content'], '복원 전 최신')
        self.assertEqual(self.store.category_limits()['업무']['max_count'],9)
        self.assertEqual(list(Path(self.temp.name).glob('.upload-restore-*')), [])

    def test_preview_counts_all_memories_without_backup_or_live_changes(self):
        data = self.archive()
        self.store.remember('b','현재에만 있는 메모')
        path = Path(self.temp.name)/'preview.zip'
        path.write_bytes(data)
        before = len(backups.listing(self.source))
        preview = backups.restore_uploaded(self.source,path,preview=True)
        self.assertEqual(preview['memory_count'],1)
        self.assertEqual(preview['owner_count'],1)
        self.assertTrue(preview['created'])
        self.assertEqual(len(preview['archive_digest']),64)
        self.assertEqual(len(backups.listing(self.source)),before)
        self.assertEqual(self.store.list_for_user('b')[0]['content'],'현재에만 있는 메모')
        with self.assertRaises(ValueError):
            backups.restore_uploaded(self.source,path,expected_digest='0'*64)

    def test_corrupted_snapshot_does_not_change_live_or_create_automatic_backup(self):
        original = self.archive()
        stream = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(original)) as src, zipfile.ZipFile(stream, 'w') as dest:
            for entry in src.infolist():
                content = src.read(entry)
                if entry.filename.endswith('/snapshot.json'):
                    manifest = json.loads(content)
                    manifest['checksum'] = 'invalid'
                    content = json.dumps(manifest).encode()
                dest.writestr(entry, content)
        with self.assertRaises(ValueError):
            self.upload(stream.getvalue())
        stream = io.BytesIO()
        name = 'memory.backup-' + 'a'*32 + '/snapshot.json'
        with warnings.catch_warnings(), zipfile.ZipFile(stream, 'w') as archive:
            warnings.simplefilter('ignore', UserWarning)
            archive.writestr(name, '{}')
            archive.writestr(name, '{}')
        with self.assertRaises(ValueError):
            self.upload(stream.getvalue())
        self.assertEqual(self.store.list_for_user('a')[0]['content'], '백업 원문')
        self.assertFalse(any(item['kind']=='automatic' for item in backups.listing(self.source)))

    def test_reject_traversal_links_duplicate_paths_and_wrong_structure(self):
        for name in ('../outside', '/absolute', 'folder/../outside', 'C:/outside', 'folder\\outside'):
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, 'w') as archive:
                archive.writestr(name, b'data')
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.upload(stream.getvalue())
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            link = zipfile.ZipInfo('link')
            link.create_system = 3
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(link, '../outside')
        with self.assertRaises(ValueError):
            self.upload(stream.getvalue())
        with self.assertRaises(ValueError):
            self.upload(b'not a zip')
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            archive.writestr('not-a-backup/readme.txt', b'data')
        with self.assertRaises(ValueError):
            self.upload(stream.getvalue())
        self.assertFalse((self.source.parent.parent / 'outside').exists())

    def test_archive_limits_and_failed_automatic_snapshot_leave_live_unchanged(self):
        data = self.archive()
        for limit in ('MAX_UPLOAD_BYTES', 'MAX_EXPANDED_BYTES', 'MAX_ARCHIVE_ENTRIES'):
            with self.subTest(limit=limit), patch.object(backups, limit, 1), self.assertRaises(ValueError):
                self.upload(data)
        with patch.object(backups, '_snapshot', side_effect=OSError('disk full')), self.assertRaises(OSError):
            self.upload(data)
        self.assertEqual(self.store.list_for_user('a')[0]['content'], '백업 원문')

    def test_swap_failure_keeps_live_data_and_preserves_automatic_backup(self):
        data = self.archive()
        self.store.remember('b', '보호할 현재 메모')
        with patch.object(backups, '_exchange', side_effect=OSError('swap failed')), self.assertRaises(OSError):
            self.upload(data)
        self.assertEqual(self.store.list_for_user('b')[0]['content'], '보호할 현재 메모')
        self.assertTrue(any(row['kind']=='automatic' for row in backups.listing(self.source)))

    def test_uploaded_legacy_migration_download_is_supported(self):
        folder = Path(self.temp.name) / 'legacy-test'
        folder.mkdir()
        source = folder / 'explicit_memory.sqlite3'
        with closing(sqlite3.connect(source)) as db, db:
            db.execute('CREATE TABLE explicit_memories(id,user_id,content,metadata_json,created_at,updated_at)')
            db.execute("INSERT INTO explicit_memories VALUES('m','x','old','{}',1,2)")
        store = ExplicitMemoryStore(source)
        store.clear_user('x')
        row, = backups.listing(source)
        self.assertEqual(row['kind'], 'migration')
        stream = io.BytesIO()
        with backups.download(source, row['id']) as send:
            send(stream)
        archive = folder/'legacy.zip'
        archive.write_bytes(stream.getvalue())
        backups.restore_uploaded(source, archive)
        self.assertEqual(store.list_for_user('x')[0]['content'],'old')

    def test_http_auth_password_origin_confirmation_and_streamed_zip(self):
        server = routing.ThreadingHTTPServer(('127.0.0.1', 0), routing.RoutingHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def call(headers=None, data=b'zip bytes', endpoint='upload-restore', send_body=False):
            with closing(http.client.HTTPConnection(*server.server_address, timeout=5)) as client:
                # Rejected headers need no body. Sending it after the server closes
                # an unauthorized connection can cause a Windows TCP reset.
                client.putrequest('POST','/api/memory-backups/'+endpoint)
                for key,value in {'Content-Type':'application/zip','Content-Length':str(len(data)),
                    'X-Memory-Restore-Password':'secret','X-Memory-Restore-Confirmed':'true',
                    'X-Memory-Archive-Digest':'a'*64,**(headers or {})}.items():
                    client.putheader(key,value)
                client.endheaders()
                if send_body:
                    client.send(data)
                response = client.getresponse()
                return response.status, json.loads(response.read())
        with patch.object(routing,'MEMORY_DB_PATH',self.source), patch.object(
                routing.RoutingHandler,'is_authenticated',return_value=False) as auth, patch.object(
                routing,'valid_admin_password',side_effect=lambda value:value=='secret'), patch.object(
                backups,'restore_uploaded',return_value={'path':'automatic-backup','id':'auto'}) as restore:
            self.assertEqual(call()[0],401)
            auth.return_value=True
            self.assertEqual(call({'Origin':'https://other.example'})[0],403)
            self.assertEqual(call({'X-Memory-Restore-Password':'bad'})[0],403)
            self.assertEqual(call({'X-Memory-Restore-Confirmed':'false'})[0],400)
            self.assertEqual(call({'X-Memory-Archive-Digest':''})[0],400)
            self.assertEqual(call({'Content-Length':str(backups.MAX_UPLOAD_BYTES+1)})[0],413)
            self.assertEqual(call({'Content-Type':'text/plain'})[0],400)
            restore.assert_not_called()
            def inspect(source, archive, **options):
                self.assertEqual(Path(archive).read_bytes(), b'zip bytes')
                if options['preview']:
                    return {'memory_count':7,'created':'2026-01-01T00:00:00Z','archive_digest':'a'*64}
                self.assertEqual(options['expected_digest'],'a'*64)
                return {'path':'automatic-backup','id':'auto'}
            restore.side_effect=inspect
            status, result = call(send_body=True)
            self.assertEqual(status,200)
            self.assertEqual(result['backup']['path'],'automatic-backup')
            status, result = call(endpoint='upload-preview',send_body=True)
            self.assertEqual(status,200)
            self.assertEqual(result['preview']['memory_count'],7)
            with patch.object(backups,'restore_uploaded_settings',return_value={'path':'settings-auto','id':'auto'}) as settings:
                self.assertEqual(call({'X-Memory-Restore-Password':'bad'},endpoint='upload-settings')[0],403)
                self.assertEqual(call({'Origin':'https://other.example'},endpoint='upload-settings')[0],403)
                self.assertEqual(call({'X-Memory-Restore-Confirmed':'false'},endpoint='upload-settings')[0],400)
                self.assertEqual(call({'X-Memory-Archive-Digest':''},endpoint='upload-settings')[0],400)
                settings.assert_not_called()
                self.assertEqual(call({'X-Restore-Servers':'true'},endpoint='upload-settings',send_body=True)[0],200)
                self.assertTrue(settings.call_args.kwargs['servers'])
                self.assertFalse(settings.call_args.kwargs['priorities'])
            self.assertEqual(list(self.source.parent.glob('.memory-upload-*')),[])


if __name__ == '__main__':
    unittest.main()
