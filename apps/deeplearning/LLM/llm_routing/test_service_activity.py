import http.client
import tempfile
from pathlib import Path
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

    def test_ranked_failover_changes_model_and_records_outcome(self):
        targets = [self.target] + [routing.LLMTarget(id=name, name=name, model=name,
                   host='example.org', port=80) for name in ('third','second')]
        with tempfile.TemporaryDirectory() as root, patch.object(routing, 'LOG_DIR', Path(root)), \
                patch.object(routing, 'load_targets', return_value=targets), \
                patch.object(routing, 'routing_priorities', return_value={'second':2,'third':3}), \
                patch.object(routing, 'choose_target', return_value=self.target), \
                patch.object(routing, 'dispatch_prompt_to_target', side_effect=[
                    routing.PromptDispatchError('private-secret timeout',1,self.target),
                    {'ok':False,'error':'backend error'}, {'ok':True,'model':'third','response':'done'}]) as dispatch:
            routing.route_prompt(Mock(headers={}), {'prompt':'question','model':'first'})
            self.assertEqual([call.args[1]['model'] for call in dispatch.call_args_list], ['first','second','third'])
            history = routing.failover_history()
            self.assertEqual([e['status'] for e in history], ['success','retry','retry'])
            self.assertEqual(len({e['request_id'] for e in history}),1)
            self.assertNotIn('private-secret',str(history))

    def test_manual_order_and_reset(self):
        other = routing.LLMTarget(id='other', name='Other', host='example.org', port=80, model='second')
        with tempfile.TemporaryDirectory() as root, patch.object(routing, 'CONFIG_PATH', Path(root)/'targets.json'), \
                patch.object(routing, 'load_targets', return_value=[self.target, other]), \
                patch.object(routing, 'scheduler_load', return_value=(0, 0, 0)):
            routing.save_routing_priorities({'gpu-one': None, 'other': 1})
            with self.assertRaises(ValueError):
                routing.save_routing_priorities({'gpu-one': 1, 'other': 1})
            self.assertIs(routing.least_loaded_target([self.target, other]), other)
            self.assertIs(routing.least_loaded_target([self.target]), self.target)
            routing.save_routing_priorities({'gpu-one': None, 'other': None})
            with patch.object(routing, 'scheduler_load', side_effect=lambda t: (1,1,1) if t is other else (0,0,0)):
                self.assertIs(routing.least_loaded_target([self.target, other]), self.target)

    def test_auto_skips_busy_rank_and_restores_it_after_completion(self):
        second = routing.LLMTarget(id='second', name='Second', host='other', port=80, model='b')
        first = self.target
        q = queue.Queue()
        metrics = {t.id:routing.TargetMetrics() for t in (first,second)}
        with patch.object(routing, 'TARGET_QUEUES', {first.id:q}), \
                patch.object(routing, 'metric_for', side_effect=metrics.get), \
                patch.object(routing, 'routing_priorities', return_value={first.id:1,second.id:2}):
            def choose():
                return routing.least_loaded_target([second, first])
            self.assertIs(choose(), first)
            q.put('work')
            self.assertIs(choose(), second)
            q.get()
            self.assertIs(choose(), second)
            q.task_done()
            metrics[first.id].active_requests = 1
            self.assertIs(choose(), second)
            metrics[second.id].active_requests = 1
            self.assertIs(choose(), first)
            q.put('waiting')
            self.assertIs(choose(), second)
            q.get()
            q.task_done()
            metrics[first.id].active_requests = 0
            self.assertIs(choose(), first)

    def test_priority_by_model_gpu_and_address(self):
        for model, gpu, port, duration, error in [
                ('a','A',80,1,None), ('a','A',80,3,None), ('a','A',80,20,'failed'),
                ('b','A',80,4,None), ('a','B',80,2,None), ('a','A',81,8,None)]:
            self.target.port = port
            self.activity.queue('id', self.target, {}, 'client', gpu)
            self.activity.start('id')
            with patch('service_activity.time.monotonic', side_effect=[100,100+duration]):
                self.activity.backend(model)
                self.activity.finish('id', error)
        rows = self.activity.snapshot()['priorities']
        self.assertEqual([(r['rank'],r['score']) for r in rows], [(1,100),(1,100),(3,50),(4,25)])
        self.assertEqual((rows[0]['count'], rows[0]['total_seconds']), (2,4))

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
