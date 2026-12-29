import re
import tempfile
import unittest
from pathlib import Path
from photo_memory import PhotoMemory, search_query
from reliable_layer.memory import ExplicitMemoryStore
from memory_commands import handle_memory_command

IMAGE = b'\xff\xd8\xfforiginal'


class PhotoMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/'memory.sqlite3'
        self.photos = PhotoMemory(self.path, chunk_bytes=8)

    def remember(self, text='영수증 금액 1000', owner='owner'):
        image = self.photos.save_image(owner,IMAGE)
        memory = self.photos.remember(owner,image,text,'영수증')
        return image,memory

    def test_limits_persist_and_apply_to_existing_results_and_txt(self):
        image,_=self.remember('123456789012')
        self.remember('second')
        limits={'result_limit':1,'chunk_bytes':4,'text_limit':100,'upload_limit':100}
        self.assertEqual(self.photos.save_limits(limits),limits)
        self.assertEqual(PhotoMemory(self.path).limits(),limits)
        self.assertFalse(self.photos.path('owner',image).exists())
        self.assertTrue(all(path.stat().st_size<=4 for path in self.photos.root.glob('**/ocr/*/*.txt')))
        with self.assertRaises(ValueError):
            self.photos.save_limits({**limits,'result_limit':0})
        self.assertEqual(PhotoMemory(self.path).limits(),limits)

    def test_image_and_utf8_txt_are_separate_private_and_restart_searchable(self):
        image,_ = self.remember()
        path = self.photos.path('owner',image)
        texts = sorted((path.parents[2]/'ocr'/path.parent.name).glob(image+'.*.txt'))
        self.assertEqual(b''.join(p.read_bytes() for p in texts).decode(),'영수증 금액 1000')
        self.assertTrue(all(p.stat().st_size<=8 and p.stat().st_mode&0o077==0 for p in texts))
        self.assertEqual(path.read_bytes(),IMAGE)
        restarted = PhotoMemory(self.path)
        self.assertEqual(len(restarted.search('owner','1000')),1)
        self.assertEqual(restarted.search('other','1000'),[])
        self.assertEqual(search_query('기억사진'),'')
        self.assertEqual(search_query('기억사진 영수증'),'영수증')

    def test_oldest_result_retention_removes_original_txt_and_memory(self):
        self.photos.result_limit=1
        first,_=self.remember('first')
        second,_=self.remember('second')
        self.assertFalse(self.photos.path('owner',first).exists())
        self.assertFalse(list(self.photos.root.glob('**/ocr/*/'+first+'.*.txt')))
        self.assertEqual([i['content'] for i in self.photos.search('owner','')],['second'])
        self.assertTrue(self.photos.path('owner',second).exists())

    def test_total_txt_quota_prunes_oldest_result(self):
        self.photos.text_limit=10
        self.remember('first!')
        self.remember('second')
        self.assertEqual([i['content'] for i in self.photos.search('owner','')],['second'])

    def test_original_quota_keeps_ocr_and_active_upload_is_protected(self):
        self.photos.upload_limit=len(IMAGE)
        first,_=self.remember('first')
        second=self.photos.save_image('owner',IMAGE)
        self.assertFalse(self.photos.path('owner',first).exists())
        self.assertEqual(len(self.photos.search('owner','first')),1)
        with self.assertRaises(ValueError):
            self.photos.save_image('other',IMAGE)
        self.assertTrue(self.photos.path('owner',second).exists())

    def test_source_only_and_full_deletion_require_owner_scoped_confirmation(self):
        image,_=self.remember()
        response=self.photos.deletion_command('owner','기억사진 원본삭제 영수증')
        token=re.search(r'삭제확인 ([0-9a-f]{32})',response)[1]
        self.assertTrue(self.photos.path('owner',image).exists())
        with self.assertRaises(ValueError):
            self.photos.deletion_command('other','기억사진 삭제확인 '+token)
        self.photos.deletion_command('owner','기억사진 삭제확인 '+token)
        self.assertFalse(self.photos.path('owner',image).exists())
        self.assertEqual(len(self.photos.search('owner','1000')),1)
        self.assertTrue(list(self.photos.root.glob('**/ocr/*/*.txt')))
        response=self.photos.deletion_command('owner','기억사진 삭제 전체')
        token=re.search(r'삭제확인 ([0-9a-f]{32})',response)[1]
        self.photos.deletion_command('owner','기억사진 삭제확인 '+token)
        self.assertEqual(self.photos.search('owner',''),[])
        self.assertFalse(list(self.photos.root.glob('**/ocr/*/*.txt')))

    def test_existing_memory_deletion_removes_associated_photo_and_txt(self):
        image,_=self.remember()
        preview=handle_memory_command({'user_id':'owner','prompt':'기억킬 영수증'},self.path)
        handle_memory_command({'user_id':'owner','prompt':'기억킬 확인 '+preview['memory']['confirmation_token']},self.path)
        self.assertFalse(self.photos.path('owner',image).exists())
        self.assertFalse(list(self.photos.root.glob('**/ocr/*/*.txt')))

    def test_legacy_photo_memories_migrate_without_duplicate_memory(self):
        image=self.photos.save_image('owner',IMAGE)
        memory=ExplicitMemoryStore(self.path).remember('owner','old OCR',{'kind':'photo_ocr','image_id':image})
        items=self.photos.search('owner','old')
        self.assertEqual([item['id'] for item in items],[memory])
        self.assertTrue(list(self.photos.root.glob('**/ocr/*/*.txt')))


class PhotoLimitsAPITests(unittest.TestCase):
    def test_session_and_main_password_required_and_never_persisted(self):
        import http.client
        import json
        import threading
        from http.server import ThreadingHTTPServer
        from unittest.mock import Mock, patch
        import server_routing as routing
        with tempfile.TemporaryDirectory() as directory:
            photos=PhotoMemory(Path(directory)/'memory.sqlite3')
            server=ThreadingHTTPServer(('127.0.0.1',0),routing.RoutingHandler)
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            def request(method, payload=None, headers=None):
                conn=http.client.HTTPConnection(*server.server_address,timeout=3)
                conn.request(method,'/api/telegram/photo-limits',json.dumps(payload) if payload is not None else None,headers or {})
                response=conn.getresponse()
                result=response.status,json.loads(response.read())
                conn.close()
                return result
            try:
                with patch.object(routing,'get_telegram_bridge',return_value=Mock(photo_memory=photos)), patch.object(routing,'valid_admin_password',side_effect=lambda value:value=='main-secret'):
                    with patch.object(routing.RoutingHandler,'is_authenticated',return_value=False):
                        self.assertEqual(request('GET')[0],401)
                        self.assertEqual(request('POST',{'password':'main-secret'})[0],401)
                    with patch.object(routing.RoutingHandler,'is_authenticated',return_value=True):
                        original=request('GET')[1]['limits']
                        changed={**original,'result_limit':7}
                        self.assertEqual(request('POST',changed)[0],403)
                        self.assertEqual(request('POST',{**changed,'password':'wrong'})[0],403)
                        self.assertEqual(request('GET')[1]['limits'],original)
                        self.assertEqual(request('POST',{**changed,'password':'main-secret'},{'Origin':'https://evil.example'})[0],403)
                        status,data=request('POST',{**changed,'password':'main-secret'})
                        self.assertEqual(status,200)
                        self.assertEqual(data['limits'],changed)
                        self.assertNotIn('main-secret',(photos.root/'limits.json').read_text())
                        self.assertEqual(request('POST',{**changed,'result_limit':0,'password':'main-secret'})[0],400)
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
