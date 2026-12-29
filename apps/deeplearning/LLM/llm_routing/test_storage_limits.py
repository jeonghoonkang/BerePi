import base64
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import ThreadingHTTPServer
from unittest.mock import Mock, patch
from reliable_layer.memory import ExplicitMemoryStore
from document_library import DocumentLibrary
import server_routing as routing


class StorageLimitsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def test_todo_limit_preserves_existing_tasks_excludes_photo_ocr_and_persists(self):
        path=self.root/'memory.sqlite3'
        store=ExplicitMemoryStore(path)
        first=store.remember('owner','1234')
        limits={'max_file_bytes':2*1024**2,'total_text_bytes':6}
        store.save_limits(limits)
        restarted=ExplicitMemoryStore(path)
        self.assertEqual(restarted.limits(),limits)
        restarted.remember('owner','OCR'*100,{'kind':'photo_ocr'})
        store.remember('other','12')  # A live instance also reloads the policy.
        with self.assertRaisesRegex(ValueError,'전체 보관 한도'):
            store.remember('owner','3')
        self.assertEqual(len(store.list_for_user('owner',None)),2)
        store.delete('owner',first)
        store.remember('owner','3')
        self.assertFalse((store.path.parent/(store.path.name+'.limits.json')).stat().st_mode&0o077)

    def test_lower_file_limit_does_not_break_existing_database(self):
        store=ExplicitMemoryStore(self.root/'memory.sqlite3')
        content='x'*100000
        store.remember('owner',content)
        with self.assertRaisesRegex(ValueError,'기존 기억 파일'):
            store.save_limits({'max_file_bytes':65536,'total_text_bytes':0})
        self.assertEqual(store.list_for_user('owner')[0]['content'],content)
        self.assertEqual(store.limits()['max_file_bytes'],2*1024**2)

    def test_document_limits_retain_ids_reshard_txt_prune_and_survive_restart(self):
        library=DocumentLibrary(self.root/'docs',Mock(return_value={'response':'한글 원문 결과입니다. '*5}))
        ids=[]
        for number in range(2):
            with patch.object(library,'_launch'):
                identifier=library.submit({'files':[{'name':f'{number}.txt','content_base64':base64.b64encode(b'original').decode()}]})['job']['id']
            library._run(identifier,{})
            ids.append(identifier)
        text=library.result(ids[1])['result']['text']
        limits={'result_limit':1,'chunk_bytes':8,'text_limit':1024,'upload_limit':100}
        library.save_limits(limits)
        restarted=DocumentLibrary(self.root/'docs',Mock())
        self.assertEqual(restarted.limits(),limits)
        self.assertEqual(restarted.result(ids[1])['result']['text'],text)
        self.assertEqual(restarted.page()['total_count'],1)
        self.assertTrue(all(path.stat().st_size<=8 for path in restarted.texts.glob('*.txt')))
        self.assertEqual(restarted.source(ids[1])['content'],b'original')

    def test_running_original_is_protected_from_limit_reduction(self):
        library=DocumentLibrary(self.root/'docs',Mock())
        with patch.object(library,'_launch'):
            library.submit({'files':[{'name':'active.txt','content_base64':base64.b64encode(b'active data').decode()}]})
        before=library.limits()
        with self.assertRaisesRegex(ValueError,'처리 중인 원본'):
            library.save_limits({**before,'upload_limit':1})
        self.assertEqual(library.limits(),before)

    def test_both_apis_require_session_and_fresh_main_password(self):
        library=DocumentLibrary(self.root/'docs',Mock())
        server=ThreadingHTTPServer(('127.0.0.1',0),routing.RoutingHandler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        def request(kind,method='GET',payload=None,headers=None):
            conn=http.client.HTTPConnection(*server.server_address,timeout=3)
            conn.request(method,'/api/storage-limits/'+kind,json.dumps(payload) if payload is not None else None,headers or {})
            response=conn.getresponse()
            result=response.status,json.loads(response.read())
            conn.close()
            return result
        try:
            with patch.object(routing,'MEMORY_DB_PATH',self.root/'memory.sqlite3'),patch.object(routing,'get_document_library',return_value=library),patch.object(routing,'valid_admin_password',side_effect=lambda value:value=='main-secret'):
                with patch.object(routing.RoutingHandler,'is_authenticated',return_value=False):
                    self.assertEqual(request('category-usage')[0],401)
                    self.assertEqual(request('db-history')[0],401)
                with patch.object(routing.RoutingHandler,'is_authenticated',return_value=True):
                    self.assertEqual(request('db-history')[1]['rows'],[])
                    self.assertFalse((self.root/'memory').exists())
                    self.assertEqual(request('category-usage')[1]['rows'][0]['category'],'')
                    self.assertEqual(request('db-history?event=create')[1]['rows'][0]['event'],'create')
                    self.assertEqual(request('db-history?event=unknown')[0],400)
                for kind in ('memory','documents','categories'):
                    with self.subTest(kind=kind):
                        with patch.object(routing.RoutingHandler,'is_authenticated',return_value=False):
                            self.assertEqual(request(kind)[0],401)
                            self.assertEqual(request(kind,'POST',{'password':'main-secret'})[0],401)
                        with patch.object(routing.RoutingHandler,'is_authenticated',return_value=True):
                            limits=request(kind)[1]['limits']
                            if kind=='categories':
                                limits=dict(category_path=['명함'],max_count=10,max_bytes=4096)
                            self.assertEqual(request(kind,'POST',limits)[0],403)
                            self.assertEqual(request(kind,'POST',{**limits,'password':'wrong'})[0],403)
                            self.assertEqual(request(kind,'POST',{**limits,'password':'main-secret'},{'Origin':'https://evil.example'})[0],403)
                            self.assertEqual(request(kind,'POST',{**limits,'password':'main-secret'})[0],200)
                            if kind=='categories':
                                limits={'명함':dict(max_count=10,max_bytes=4096)}
                            self.assertEqual(request(kind)[1]['limits'],limits)
                            self.assertNotIn('main-secret',json.dumps(request(kind)[1]))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
