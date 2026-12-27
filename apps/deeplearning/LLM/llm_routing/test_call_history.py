import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

import call_history as history
from service_activity import activity_payload


class CallHistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/'calls.sqlite3'
        self.target = SimpleNamespace(name='server', model='model', api_type='ollama', password='secret-value')

    def test_filter_redaction_and_paging(self):
        payload = activity_payload({'prompt':'사진', 'files':['private data']}, feature='image_ocr')
        history.record(self.path,self.target,payload,'telegram:42',{'response':'문자'})
        for index in range(25):
            history.record(self.path,self.target,{'prompt':str(index)},'web-ui',{},'secret-value','api')
        self.assertEqual(history.page(self.path,'',2)['items'][0]['response'],'문자')
        self.assertEqual(history.page(self.path,'telegram',1)['total_count'],1)
        self.assertEqual(history.page(self.path,'image_ocr',1)['total_count'],1)
        self.assertEqual(history.page(self.path,'api',1)['total_count'],25)
        self.assertNotIn('secret-value',str(history.page(self.path,'api',1)))
        self.assertNotIn('private data',str(history.page(self.path,'telegram',1)))

    def test_proxy_stream_and_retention(self):
        with patch.object(history,'LIMIT',1):
            history.record(self.path,self.target,{'prompt':'old'},'web-ui',{})
            history.proxy(self.path,self.target,'/api/chat',b'{"messages":[{"role":"user","content":"hello"}]}',
                          b'{"message":{"content":"a"}}\n{"message":{"content":"b"}}')
        page = history.page(self.path,'',1)
        self.assertEqual(page['total_count'],1)
        self.assertEqual(page['items'][0]['prompt'],'hello')
        self.assertEqual(page['items'][0]['response'],'ab')
