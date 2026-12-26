import http.client
import json
import queue
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import Mock, patch
from types import SimpleNamespace

import server_routing as routing
from service_activity import ServiceActivity, activity_payload
from attachment_inputs import PreparedAttachments
from pdf_summary import RoutingRequest


class ServiceActivityTests(unittest.TestCase):
    def setUp(self):
        self.activity = ServiceActivity()
        self.target = routing.LLMTarget(id='gpu-one', name='GPU Server', host='192.0.2.1', port=8082,
            model='default-model', selected_gpu='0', selected_gpu_label='GPU 0: RTX 5090', password='private-secret')

    def test_lifecycle_real_model_start_and_monotonic_elapsed(self):
        body = activity_payload({'prompt':'latest question', 'model':'requested'}, feature='document_extract', stage='21–40페이지')
        with patch('service_activity.time.monotonic', return_value=10):
            self.activity.queue('one', self.target, body, 'document-library', 'GPU 0: RTX 5090')
        with patch('service_activity.time.monotonic', return_value=11): self.activity.start('one')
        with patch('service_activity.time.monotonic', return_value=12): self.activity.backend('resolved-model')
        with patch('service_activity.time.monotonic', return_value=15):
            row = self.activity.snapshot()['requests'][0]
        self.assertEqual(row['elapsed_seconds'], 3)
        self.assertEqual(row['queue_wait_seconds'], 1)
        self.assertEqual(row['model'], 'resolved-model')
        self.assertEqual(row['feature'], 'document_extract')
        self.assertEqual(row['gpu_basis'], 'configured')
        self.assertIsNotNone(row['model_started_at'])
        with patch('service_activity.time.monotonic', return_value=20): self.activity.finish('one', RuntimeError('failed private-secret'))
        result = self.activity.snapshot()
        self.assertEqual(result['requests'], [])
        self.assertEqual(result['recent'][0]['duration_seconds'], 8)
        self.assertNotIn('private-secret', json.dumps(result))
        self.assertFalse(any(key.startswith('_') for key in result['recent'][0]))

    def test_prompt_uses_latest_user_text_and_redacts_secrets(self):
        body = {'messages':[{'role':'system','content':'hidden system'}, {'role':'user','content':'old'},
            {'role':'user','content':[{'type':'text','text':'private-secret latest'},
                                     {'type':'image_url','image_url':{'url':'data:image/png;base64,private-image'}}]}]}
        self.activity.queue('one', self.target, body, 'telegram:bot:user:chat:0', 'GPU 0')
        text = json.dumps(self.activity.snapshot())
        self.assertNotIn('hidden system', text)
        self.assertNotIn('private-image', text)
        self.assertNotIn('private-secret', text)
        self.assertIn('latest', text)

    def test_context_preserves_internal_pdf_and_attachment_controls(self):
        body = PreparedAttachments({'prompt':'PDF page'})
        body.pdf_final = True
        prepared = activity_payload(body, feature='pdf_summary', stage='final 2/3')
        self.assertIsInstance(prepared, PreparedAttachments)
        self.assertTrue(prepared.pdf_final)
        body = RoutingRequest({'prompt':'PDF original'})
        body.pdf_final = True
        self.assertTrue(activity_payload(body, feature='pdf_summary').pdf_final)

    def test_recent_list_is_bounded_and_long_prompts_are_labelled(self):
        for index in range(60):
            key = str(index)
            self.activity.queue(key, self.target, {'prompt':'x'*9000}, 'client', 'GPU 0')
            self.activity.start(key)
            self.activity.backend('model')
            self.activity.finish(key)
        data = self.activity.snapshot()
        self.assertEqual(len(data['recent']), 50)
        self.assertEqual(len(data['recent'][0]['prompt']), 8000)
        self.assertTrue(data['recent'][0]['prompt_truncated'])

    def test_queue_rejection_does_not_leave_phantom_request(self):
        q = queue.Queue(maxsize=1)
        q.put('occupied')
        handler = SimpleNamespace(headers={}, client_address=('client', 0))
        with patch.object(routing, 'SERVICE_ACTIVITY', self.activity), patch.object(routing, 'target_queue', return_value=q), \
                patch.object(routing, 'load_targets', return_value=[]), patch.object(routing, 'sync_queue_metric'), \
                patch.object(routing, 'dispatch_target_fields', return_value={}), patch.object(routing, 'dispatch_info_fields', return_value={}):
            with self.assertRaises(routing.QueueFullError): routing.dispatch_prompt_to_target(handler, {'prompt':'queued question'}, self.target)
        self.assertEqual(self.activity.snapshot()['requests'], [])

    def test_actual_worker_reports_running_and_completion(self):
        entered, release = threading.Event(), threading.Event()
        job = routing.PromptJob(self.target, {'prompt':'worker test'}, 'client')
        self.activity.queue(job.activity_id, self.target, job.payload, job.client, 'GPU 0')
        q = Mock()
        q.get.side_effect = [job, SystemExit]
        def execute(*args):
            self.activity.backend('actual-backend-model')
            entered.set()
            release.wait(2)
            return {'response':'done'}
        with patch.object(routing, 'SERVICE_ACTIVITY', self.activity), patch.object(routing, 'execute_prompt', side_effect=execute), patch.object(routing, 'sync_queue_metric'):
            thread = threading.Thread(target=routing.target_worker, args=(self.target.id, q))
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.activity.snapshot()['requests'][0]['model'], 'actual-backend-model')
                self.assertEqual(self.activity.snapshot()['requests'][0]['status'], 'running')
            finally:
                release.set()
                thread.join(3)
        self.assertTrue(job.done.is_set())
        self.assertEqual(self.activity.snapshot()['recent'][0]['status'], 'done')

    def test_worker_tracks_model_resolved_by_real_backend_dispatch(self):
        body = activity_payload({'prompt':'test', 'model':'actual-model'})
        body.execution_observer = Mock()
        job = routing.PromptJob(self.target, body, 'client')
        self.activity.queue(job.activity_id, self.target, job.payload, job.client, 'GPU 0')
        q = Mock()
        q.get.side_effect = [job, SystemExit]
        def backend(*args, **kwargs):
            row = self.activity.snapshot()['requests'][0]
            self.assertEqual(row['model'], 'actual-model')
            self.assertEqual(row['status'], 'running')
            return {'response':'done', 'model':'actual-model'}
        with patch.object(routing, 'SERVICE_ACTIVITY', self.activity), patch.object(routing, 'cached_target_models', return_value=['actual-model']), \
                patch.object(routing, 'request_json', side_effect=backend), patch.object(routing, 'sync_queue_metric'), \
                patch.object(routing, 'record_access'), patch.object(routing, 'update_client_stats'):
            with self.assertRaises(SystemExit): routing.target_worker(self.target.id, q)
        self.assertIsNone(job.error)
        self.assertEqual(self.activity.snapshot()['recent'][0]['model'], 'actual-model')
        body.execution_observer.assert_called_once()
        self.assertEqual(body.execution_observer.call_args.args[0]['model'], 'actual-model')
        self.assertEqual(body.execution_observer.call_args.args[0]['gpu_basis'], 'configured')

    def test_activity_endpoint_requires_admin_even_with_api_auth(self):
        server = ThreadingHTTPServer(('127.0.0.1',0), routing.RoutingHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def request():
            conn = http.client.HTTPConnection(*server.server_address, timeout=3)
            conn.request('GET','/api/service/activity')
            response = conn.getresponse()
            result = response.status, json.loads(response.read())
            conn.close()
            return result
        try:
            with patch.object(routing, 'SERVICE_ACTIVITY', self.activity), patch.object(routing, 'prompt_api_authenticated', return_value=True):
                with patch.object(routing.RoutingHandler, 'is_authenticated', return_value=False):
                    self.assertEqual(request()[0], 401)
                with patch.object(routing.RoutingHandler, 'is_authenticated', return_value=True):
                    status, data = request()
                    self.assertEqual(status, 200)
                    self.assertIn('features',data)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
