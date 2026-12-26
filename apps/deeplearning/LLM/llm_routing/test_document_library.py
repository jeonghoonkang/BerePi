import base64
import http.client
import json
import tempfile
import time
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch
from document_library import DocumentLibrary
import server_routing as routing


def payload(text=b'original text', **extras):
    return {'files': [{'name': 'document.txt', 'content_base64': base64.b64encode(text).decode()}], **extras}


class DocumentLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.route = Mock(return_value={'response': '요약 결과🙂', 'model': 'test-model'})
        self.library = DocumentLibrary(self.root, self.route, result_limit=2, chunk_bytes=32, text_limit=200, upload_limit=100)

    def submit(self, data=None):
        with patch.object(self.library, '_launch'):
            return self.library.submit(data or payload())['job']['id']

    def finish(self, text='요약 결과🙂', data=None):
        self.route.return_value = {'response': text, 'model': 'test-model'}
        identifier = self.submit(data)
        self.library._run(identifier, {'timeout': 180})
        self.assertEqual(self.library.job(identifier)['job']['status'], 'done')
        return identifier

    def test_measured_output_tokens_persist_in_result_job_and_list(self):
        for raw, expected in (({'usage':{'completion_tokens':1234}},1234),
                              ({'eval_count':0},0), ({'usage':{'output_tokens':31}},31), ({},None)):
            with self.subTest(raw=raw):
                self.route.return_value = {'response':'answer', 'raw':raw}
                identifier = self.submit()
                self.library._run(identifier, {})
                restarted = DocumentLibrary(self.root, Mock())
                self.assertEqual(restarted.result(identifier)['result']['output_tokens'],expected)
                self.assertEqual(restarted.job(identifier)['job']['output_tokens'],expected)
                self.assertEqual(next(row for row in restarted.page()['items'] if row['id']==identifier)['output_tokens'],expected)

    def test_extraction_progress_and_restart(self):
        def route(body):
            self.assertFalse(body['use_memory'])
            self.assertIn('금액', body['prompt'])
            self.assertIn('정보 추출', body['system'])
            body.progress('20/45페이지')
            self.assertEqual(self.library.job(identifier)['job']['progress'], '20/45페이지')
            return {'response': '금액: 10000원', 'model': 'vision'}
        identifier = self.submit(payload(task='extract', instruction='금액과 날짜 추출'))
        self.route.side_effect = route
        self.library._run(identifier, {'timeout': 180})
        restarted = DocumentLibrary(self.root, Mock())
        self.assertEqual(restarted.result(identifier)['result']['text'], '금액: 10000원')
        self.assertEqual(restarted.source(identifier)['content'], b'original text')
        self.assertTrue(all(path.stat().st_mode & 0o077 == 0 for path in self.library.texts.iterdir()))

    def test_execution_times_and_multiple_model_gpu_pairs_persist(self):
        def route(body):
            first = {'model':'model-a', 'gpu':'GPU 0: 5090', 'gpu_basis':'configured', 'host':'192.0.2.1', 'port':8082}
            second = {'model':'model-b', 'gpu':'GPU 1: 4090', 'gpu_basis':'configured', 'host':'192.0.2.2', 'port':8082}
            body.execution_observer(first)
            body.execution_observer(second)
            body.execution_observer(first)
            return {'response':'final result', 'model':'model-b'}
        self.route.side_effect = route
        identifier = self.submit()
        self.library._run(identifier, {})
        row = DocumentLibrary(self.root, Mock()).result(identifier)['result']
        self.assertGreater(row['started_at'], 0)
        self.assertGreaterEqual(row['finished_at'], row['started_at'])
        self.assertGreaterEqual(row['duration_seconds'], 0)
        self.assertEqual([item['model'] for item in row['model_usage']], ['model-a','model-b'])
        self.assertEqual(row['model_usage'][1]['gpu'], 'GPU 1: 4090')

    def test_utf8_split_and_reconstruction(self):
        text = '한글🙂\n' * 15
        row = self.library.result(self.finish(text))['result']
        self.assertGreater(len(row['chunks']), 1)
        self.assertEqual(row['text'], text.strip())
        for name in row['chunks']:
            content = (self.library.texts/name).read_bytes()
            self.assertLessEqual(len(content), 32)
            content.decode('utf-8')

    def test_count_limit_preserves_originals(self):
        ids = [self.finish('result '+str(index)) for index in range(3)]
        self.assertEqual(self.library.page()['total_count'], 2)
        self.assertEqual(self.library.page()['pruned_results'], 1)
        with self.assertRaises(ValueError): self.library.result(ids[0])
        self.assertTrue(self.library.source(ids[0])['content'])
        self.assertEqual(len(list(self.library.texts.iterdir())), 2)

    def test_text_byte_limit_removes_oldest_whole_result(self):
        self.library.text_limit = 50
        old = self.finish('a'*30)
        new = self.finish('b'*30)
        self.assertEqual(self.library.page()['text_bytes'], 30)
        with self.assertRaises(ValueError): self.library.result(old)
        self.assertEqual(self.library.result(new)['result']['text'], 'b'*30)

    def test_upload_quota_keeps_text_when_old_source_removed(self):
        self.library.upload_limit = 10
        old = self.finish('old result', payload(b'123456'))
        new = self.finish('new result', payload(b'abcdef'))
        self.assertFalse((self.library.sources/(old+'.bin')).exists())
        self.assertEqual(self.library.result(old)['result']['text'], 'old result')
        self.assertFalse(self.library.result(old)['result']['source_available'])
        self.assertTrue(self.library.result(new)['result']['source_available'])
        self.assertLessEqual(self.library.page()['upload_bytes'], 10)

    def test_active_upload_pinned_and_single_oversized_upload_rejected(self):
        self.library.upload_limit = 10
        old = self.submit(payload(b'123456'))
        with self.assertRaises(ValueError): self.submit(payload(b'abcdef'))
        self.assertTrue(self.library.source(old)['content'])
        with self.assertRaises(ValueError): self.submit(payload(b'01234567890'))

    def test_error_partial_and_invalid_inputs(self):
        identifier = self.submit()
        self.route.side_effect = TimeoutError('model timeout')
        self.library._run(identifier, {})
        self.assertEqual(self.library.job(identifier)['job']['status'], 'error')
        self.route.side_effect = None
        self.route.return_value = {'response': '구간 결과', 'pdf_summary': {'complete': False}}
        partial = self.submit()
        self.library._run(partial, {})
        self.assertEqual(self.library.job(partial)['job']['status'], 'partial')
        self.assertTrue(self.library.result(partial)['result']['partial'])
        for data in (payload(task='extract'), payload(task='unknown'), payload(b''), {'files': []}, payload(timeout=1)):
            with self.assertRaises(ValueError): self.submit(data)
        with self.assertRaises(ValueError): self.library.source('../secret')

    def test_failed_index_commit_preserves_old_data_and_cleans_orphan_txt(self):
        old = self.finish('existing')
        new = self.submit()
        with patch.object(self.library, '_save', side_effect=OSError('disk error')):
            with self.assertRaises(OSError): self.library._store_result(new, 'new result', {})
        self.assertEqual(self.library.result(old)['result']['text'], 'existing')
        self.assertFalse(list(self.library.texts.glob(new+'*.txt')))

    def test_output_over_total_limit_is_an_error(self):
        identifier = self.submit()
        self.route.return_value = {'response': 'x'*201}
        self.library._run(identifier, {})
        self.assertEqual(self.library.job(identifier)['job']['status'], 'error')
        self.assertEqual(list(self.library.texts.iterdir()), [])

    def test_real_background_job_finishes_and_saves_text(self):
        identifier = self.library.submit(payload())['job']['id']
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if self.library.job(identifier)['job']['status'] not in {'queued', 'running'}:
                break
            time.sleep(0.01)
        self.assertEqual(self.library.job(identifier)['job']['status'], 'done')
        self.assertIn('요약 결과', self.library.result(identifier)['result']['text'])

    def test_delete_requires_confirmation_and_removes_only_selected_files(self):
        old = self.finish('old result')
        keep = self.finish('keep result')
        with self.assertRaises(ValueError): self.library.delete(old)
        self.assertEqual(self.library.result(old)['result']['text'], 'old result')
        self.library.delete(old, confirmed=True)
        self.assertFalse((self.library.sources/(old+'.bin')).exists())
        self.assertFalse(list(self.library.texts.glob(old+'*.txt')))
        self.assertEqual(self.library.result(keep)['result']['text'], 'keep result')
        self.assertTrue(self.library.source(keep)['content'])
        with self.assertRaises(ValueError): self.library.result(old)
        self.assertEqual(self.library.page()['total_count'], 1)

    def test_source_only_delete_keeps_text_instruction_job_and_download(self):
        identifier = self.finish('preserved answer', payload(task='summary', instruction='preserved prompt'))
        before = self.library.page()['text_bytes']
        self.library.delete(identifier, confirmed=True, mode='source')
        result = self.library.result(identifier)['result']
        self.assertEqual(result['text'], 'preserved answer')
        self.assertEqual(result['instruction'], 'preserved prompt')
        self.assertFalse(result['source_available'])
        self.assertEqual(self.library.page()['text_bytes'], before)
        self.assertEqual(self.library.page()['upload_bytes'], 0)
        self.assertEqual(self.library.job(identifier)['job']['status'], 'done')
        with self.assertRaises(ValueError): self.library.source(identifier)
        with self.assertRaises(ValueError): self.library.delete(identifier, confirmed=True, mode='bad')

    def test_delete_handles_pruned_original_and_protects_active_source(self):
        self.library.upload_limit = 20
        old = self.finish('old result')
        new = self.finish('new result')
        self.assertFalse(self.library.result(old)['result']['source_available'])
        self.library.delete(old, confirmed=True)
        with self.library._guard():
            data = self.library._load()
            next(job for job in data['jobs'] if job['id']==new)['status'] = 'running'
            self.library._save(data)
        with self.assertRaisesRegex(ValueError, '처리 중'):
            self.library.delete(new, confirmed=True)
        self.assertTrue(self.library.source(new)['content'])

    def test_failed_delete_commit_keeps_existing_data(self):
        identifier = self.finish('existing')
        with patch.object(self.library, '_save', side_effect=OSError('disk error')):
            with self.assertRaises(OSError): self.library.delete(identifier, confirmed=True)
        self.assertEqual(self.library.result(identifier)['result']['text'], 'existing')
        self.assertTrue(self.library.source(identifier)['content'])

    def test_filename_reuse_unicode_duplicates_and_removed_original(self):
        import unicodedata
        name='출장보고서.hwpx'
        first=self.finish('first', {'files':[{'name':unicodedata.normalize('NFD',name),'content_base64':base64.b64encode(b'one').decode()}]})
        prompt=name+' 내용을 추출해 주세요'
        files, ids=self.library.reuse(prompt)
        self.assertEqual(ids,[first])
        self.assertEqual(base64.b64decode(files[0]['content_base64']),b'one')
        second=self.finish('second', {'files':[{'name':name,'content_base64':base64.b64encode(b'two').decode()}]})
        with self.assertRaisesRegex(ValueError,'여러 개'): self.library.reuse(prompt)
        self.assertEqual(self.library.reuse(prompt,[second])[1],[second])
        self.library.delete(first,confirmed=True,mode='source')
        self.library.delete(second,confirmed=True,mode='source')
        with self.assertRaisesRegex(ValueError,'재.*업로드|다시 업로드'): self.library.reuse(prompt)

    def test_admin_prompt_reuses_original_but_api_request_does_not(self):
        self.finish('saved')
        target=routing.LLMTarget(id='test',name='test',host='localhost',port=1)
        handler=type('Handler',(),{'headers':{},'client_address':('test',0),'is_authenticated':lambda self:True})()
        with patch.object(routing,'get_document_library',return_value=self.library), patch.object(routing,'choose_target',return_value=target), patch.object(routing,'prompt_failover_targets',return_value=[target]), patch.object(routing,'with_memory_context',side_effect=lambda body,path:body), patch.object(routing,'dispatch_prompt_to_target',return_value={'response':'done'}) as dispatch:
            routing.route_prompt(handler,{'prompt':'document.txt의 내용을 추출'})
            self.assertEqual(base64.b64decode(dispatch.call_args.args[1]['files'][0]['content_base64']),b'original text')
            handler.is_authenticated=lambda:False
            routing.route_prompt(handler,{'prompt':'document.txt 내용을 추출'})
            self.assertNotIn('files',dispatch.call_args.args[1])
        with self.assertRaisesRegex(ValueError,'업로드'): self.library.reuse('missing.txt 내용을 요약')

    def test_reprocess_by_name_reuses_same_original_without_duplicate_upload(self):
        first=self.finish('first')
        identifier=self.submit({'instruction':'document.txt 다시 요약해 주세요','task':'summary'})
        self.library._run(identifier,{'timeout':180})
        self.assertEqual(self.library.page()['upload_count'],1)
        self.assertEqual(self.library.result(identifier)['result']['source_id'],first)

    def test_interrupted_job_and_default_limits(self):
        identifier = self.submit()
        with patch('document_library.os.kill', side_effect=ProcessLookupError):
            self.assertEqual(self.library.job(identifier)['job']['status'], 'error')
        library = DocumentLibrary(self.root/'defaults', self.route)
        self.assertEqual((library.result_limit, library.chunk_bytes, library.text_limit, library.upload_limit),
                         (1000, 2*1024*1024, 500*1024*1024, 10*1024**3))


class DocumentAPITests(unittest.TestCase):
    def test_authenticated_upload_download_and_origin_check(self):
        with tempfile.TemporaryDirectory() as directory:
            library = DocumentLibrary(directory, Mock(return_value={'response': 'saved summary'}))
            server = ThreadingHTTPServer(('127.0.0.1', 0), routing.RoutingHandler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            def request(method, path, data=None, headers=None):
                conn = http.client.HTTPConnection(*server.server_address, timeout=3)
                conn.request(method, path, json.dumps(data) if data else None, headers or {})
                response = conn.getresponse()
                result = (response.status, response.read())
                conn.close()
                return result
            try:
                with patch.object(routing, 'get_document_library', return_value=library):
                    with patch.object(routing.RoutingHandler, 'is_authenticated', return_value=False):
                        self.assertEqual(request('GET', '/api/documents')[0], 401)
                        self.assertEqual(request('POST', '/api/documents/jobs', payload())[0], 401)
                    with patch.object(routing.RoutingHandler, 'is_authenticated', return_value=True):
                        with patch.object(library, '_launch'):
                            status, body = request('POST', '/api/documents/jobs', payload(), {'Content-Type':'application/json'})
                        self.assertEqual(status, 202)
                        identifier = json.loads(body)['job']['id']
                        library._run(identifier, {})
                        self.assertEqual(json.loads(request('GET', '/api/documents')[1])['total_count'], 1)
                        self.assertEqual(request('GET', '/api/documents/results/'+identifier+'/download')[1], b'saved summary')
                        self.assertEqual(request('GET', '/api/documents/uploads/'+identifier)[1], b'original text')
                        self.assertEqual(request('POST', '/api/documents/jobs', payload(), {'Origin':'https://evil.example'})[0], 403)
                        endpoint = '/api/documents/results/'+identifier+'/delete'
                        self.assertEqual(request('POST', endpoint, {'confirmed':False})[0], 400)
                        self.assertEqual(request('POST', endpoint, {'confirmed':True}, {'Origin':'https://evil.example'})[0], 403)
                        self.assertEqual(request('POST', endpoint, {'confirmed':True})[0], 200)
                        self.assertEqual(request('GET', '/api/documents/results/'+identifier)[0], 400)

            finally:
                server.shutdown()
                server.server_close()
                thread.join()
