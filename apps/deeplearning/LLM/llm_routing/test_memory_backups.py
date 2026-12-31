import io
import zipfile
import http.client
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import server_routing as routing
from photo_memory import PhotoMemory
from reliable_layer import memory_backups as backups, memory_versions, memory_layout
from reliable_layer.memory import ExplicitMemoryStore


class BackupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name).resolve()/'explicit_memory.sqlite3'
        self.store = ExplicitMemoryStore(self.source)
        self.root = self.store.root
        self.store.remember('a','처음')
        config = self.source.parent/'targets.json'
        config.write_text('{"targets": []}')
        config_patch = patch.object(routing,'CONFIG_PATH',config)
        config_patch.start()
        self.addCleanup(config_patch.stop)

    def test_roundtrip_all_owners_assets_settings_and_rollback(self):
        photos = PhotoMemory(self.source)
        image = photos.save_image('a',b'\xff\xd8\xfforiginal')
        photos.remember('a',image,'이름: 홍길동','기억해 명함')
        self.store.remember('b','y'*2200000,dict(category_path=['업무','출장']))
        self.store.save_category_limits(dict(category_path=['업무'],max_bytes=123,max_count=7))
        before = backups.create(self.source)
        self.store.clear_user('b')
        self.store.remember('a','최신')
        photos.delete_ocr('a', photos.search('a','명함')[0]['id'])
        self.store.save_category_limits(dict(category_path=['업무'],max_bytes=123,max_count=9))
        auto = backups.restore(self.source,before['id'])
        self.assertEqual(auto['kind'],'automatic')
        self.assertEqual(self.store.category_limits()['업무']['max_count'],7)
        self.assertEqual(len(self.store.list_for_user('b')[0]['content']),2200000)
        self.assertEqual(photos.path('a',image).read_bytes(),b'\xff\xd8\xfforiginal')
        self.assertEqual(photos.search('a','명함')[0]['metadata']['business_card']['name'],'홍길동')
        self.assertTrue(list(self.root.glob('명함/ocr/*/*.txt')))
        self.assertNotIn('최신',[row['content'] for row in self.store.list_for_user('a')])
        backups.restore(self.source,auto['id'])
        self.assertEqual(self.store.category_limits()['업무']['max_count'],9)
        self.assertEqual(self.store.list_for_user('b'),[])
        self.assertIn('최신',[row['content'] for row in self.store.list_for_user('a')])
        self.assertEqual(len(backups.listing(self.source)),3)
        self.assertEqual(memory_versions.history_page(self.root,event='restore')['total'],2)

    def test_reject_invalid_path_corruption_active_ocr_and_busy_store(self):
        row = backups.create(self.source)
        for identifier in ('../outside',None,'','/tmp'):
            with self.assertRaises(ValueError):
                backups.restore(self.source,identifier)
        with memory_layout.storage_lock(self.source):
            with self.assertRaisesRegex(ValueError,'사용 중'):
                backups.restore(self.source,row['id'])
        photos = PhotoMemory(self.source)
        image = photos.save_image('a',b'\xff\xd8\xfforiginal')
        with self.assertRaisesRegex(ValueError,'OCR'):
            backups.restore(self.source,row['id'])
        photos.discard('a',image)
        (Path(row['path'])/'memory/settings.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'무결성'):
            backups.restore(self.source,row['id'])
        self.assertEqual(self.store.list_for_user('a')[0]['content'],'처음')

    def test_backup_or_swap_failure_keeps_current_data(self):
        row = backups.create(self.source)
        self.store.remember('a','최신')
        for operation in ('_snapshot','_exchange'):
            with patch.object(backups,operation,side_effect=OSError('full')):
                with self.assertRaises(OSError):
                    backups.restore(self.source,row['id'])
            self.assertEqual(self.store.list_for_user('a')[0]['content'],'최신')

    def test_restore_original_migration_backup(self):
        source = self.source.parent/'legacy.db'
        with closing(sqlite3.connect(source)) as db, db:
            db.execute('CREATE TABLE explicit_memories(id,user_id,content,metadata_json,created_at,updated_at)')
            db.execute("INSERT INTO explicit_memories VALUES('m','x','old','{}',1,2)")
        store = ExplicitMemoryStore(source)
        store.clear_user('x')
        row, = backups.listing(source)
        self.assertEqual(row['kind'],'migration')
        backups.restore(source,row['id'])
        self.assertEqual(store.list_for_user('x')[0]['content'],'old')

    def test_http_requires_session_origin_confirmation_and_main_password(self):
        server = ThreadingHTTPServer(('127.0.0.1',0),routing.RoutingHandler)
        thread = threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def call(payload=None, suffix='',headers=None):
            with closing(http.client.HTTPConnection(*server.server_address,timeout=5)) as client:
                client.request('GET' if payload is None else 'POST','/api/memory-backups'+suffix,
                               None if payload is None else json.dumps(payload),headers or {})
                response = client.getresponse()
                if response.getheader('Content-Type') == 'application/zip':
                    return response.status,response.read()
                return response.status,json.loads(response.read())
        with patch.object(routing,'MEMORY_DB_PATH',self.source), patch.object(
                routing.RoutingHandler,'is_authenticated',return_value=False) as auth, patch.object(
                routing,'valid_admin_password',side_effect=lambda text:text=='secret'):
            self.assertEqual(call()[0],401)
            self.assertEqual(call(None,'/download?id=no')[0],401)
            self.assertEqual(call({})[0],401)
            auth.return_value=True
            row=call({})[1]['backup']
            payload=dict(id=row['id'],confirmed=True,password='secret')
            self.assertEqual(call(payload,'/restore',{'Origin':'https://other.example'})[0],403)
            self.assertEqual(call(dict(payload,password='bad'),'/restore')[0],403)
            self.assertEqual(call(dict(payload,confirmed=False),'/restore')[0],400)
            self.assertEqual(len(call()[1]['items']),1)
            self.assertEqual(call(payload,'/restore')[0],200)
            self.assertEqual(len(call()[1]['items']),2)

            self.assertEqual(call(None,'/download?id=../memory')[0],400)
            code,data=call(None,'/download?id='+row['id'])
            self.assertEqual(code,200)
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                self.assertIsNone(archive.testzip())
                self.assertIn(row['id']+'/snapshot.json',archive.namelist())
                self.assertIn(row['id']+'/routing/llm_targets.json',archive.namelist())
                self.assertIn(row['id']+'/'+memory_layout.root_for(self.source).name+'/index.sqlite3',archive.namelist())
            self.assertEqual(call(dict(payload,password='bad'),'/delete')[0],403)
            self.assertEqual(call(dict(payload,confirmed=False),'/delete')[0],400)
            self.assertEqual(call(dict(payload,id='../memory'),'/delete')[0],400)
            self.assertEqual(call(payload,'/delete',{'Origin':'https://other.example'})[0],403)
            with backups.download(self.source,row['id']):
                self.assertEqual(call(payload,'/delete')[0],400)
            self.store.remember('user','keep')
            self.assertEqual(call(payload,'/delete')[0],200)
            self.assertFalse(Path(row['path']).exists())
            self.assertEqual(self.store.list_for_user('user')[0]['content'],'keep')
            self.assertEqual(len(call()[1]['items']),1)
            self.assertEqual(call(payload,'/delete')[0],400)
