import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import connection_status
import server_routing
from cloud_gcp.client import GoogleAIStudioClient


class ConnectionStatusTests(unittest.TestCase):
    def setUp(self):
        self.target = server_routing.LLMTarget(id='mac',name='Mac Qwen',host='127.0.0.1',port=26000,model='qwen3.8:27b-q4_K_M')
        self.data = {'/api/tags':{'models':[{'name':self.target.model}]}, '/health':{},
                     '/api/ps':{'models':[{'name':self.target.model,'size_vram':1024**3}]}}

    def probe(self, model=''):
        def request(url, **kwargs):
            self.assertEqual(kwargs['timeout'],2)
            return self.data[url.removeprefix(self.target.base_url)]
        return connection_status.probe_target(self.target,model,request,{})

    def test_selected_model_and_actual_gpu_allocation_go_green(self):
        result=self.probe()
        self.assertTrue(result['ok']); self.assertTrue(result['model_ok']); self.assertTrue(result['gpu_ok'])
        self.assertIn('1.00 GiB',result['gpu_message'])

    def test_auto_model_states_are_all_partial_and_failed(self):
        good = {'ok':True, 'model_ok':True, 'gpu_ok':True}
        bad = {'ok':False, 'model_ok':False, 'gpu_ok':None}
        for items, expected, connected in [([good,good],'all',2), ([good,bad],'partial',1), ([bad,bad],'failed',0)]:
            with self.subTest(expected=expected):
                result = connection_status.summarize_candidates(items)
                self.assertEqual(result['model_status'],expected)
                self.assertEqual(result['model_connected'],connected)
                self.assertEqual(result['total'],2)
                self.assertEqual(result['ok'],expected == 'all')

    def test_auto_gpu_unknown_is_separate_from_failed(self):
        def item(gpu): return {'ok':gpu is True, 'model_ok':True, 'gpu_ok':gpu}
        for gpus, status, counts in [([None,None],'unknown',(0,0,2)),
                                    ([True,None],'partial',(1,0,1)),
                                    ([False,None],'failed',(0,1,1)),
                                    ([True,False,None],'partial',(1,1,1))]:
            with self.subTest(gpus=gpus):
                result = connection_status.summarize_candidates([item(gpu) for gpu in gpus])
                self.assertEqual(result['model_status'],'all')
                self.assertEqual(result['gpu_status'],status)
                self.assertEqual(tuple(result[key] for key in ('gpu_connected','gpu_failed','gpu_unknown')),counts)
                self.assertFalse(result['ok'])

    def test_auto_with_no_candidates_is_not_healthy(self):
        with patch.object(server_routing,'load_targets',return_value=[]):
            result=server_routing.connection_status_payload({'kind':'prompt'})
        self.assertEqual(result['model_status'],'failed')
        self.assertEqual(result['gpu_status'],'unknown')
        self.assertFalse(result['ok'])
        self.assertFalse(result['model_ok'])

    def test_missing_model_cpu_only_and_unloaded_gpu_are_distinct(self):
        self.assertFalse(self.probe('missing:8b')['model_ok'])
        self.data['/api/ps']['models'][0]['size_vram']=0
        self.assertIs(self.probe()['gpu_ok'],False)
        self.data['/api/ps']['models']=[]
        result=self.probe()
        self.assertTrue(result['model_ok']); self.assertIsNone(result['gpu_ok']); self.assertFalse(result['ok'])

    def test_registered_gpu_text_does_not_count_as_hardware_evidence(self):
        self.target.gpu_info='M4 Max'
        self.data['/api/ps']={'models':[]}
        self.assertIsNone(self.probe()['gpu_ok'])
        self.data['/health']={'gpus':[{'index':'0','name':'GPU0','available':True}]}
        self.assertTrue(self.probe()['gpu_ok'])
        self.target.selected_gpu='1'
        self.assertFalse(self.probe()['gpu_ok'])

    def test_openai_server_without_gpu_telemetry_stays_unknown(self):
        self.target.api_type='vllm'
        self.data['/v1/models']={'data':[{'id':self.target.model}]}
        result=self.probe()
        self.assertTrue(result['model_ok']); self.assertIsNone(result['gpu_ok']); self.assertFalse(result['ok'])

    def test_image_probe_requires_prepared_model_and_reported_gpu(self):
        with patch.object(server_routing,'ImageGenerationClient') as client:
            client.return_value.health.return_value={'ok':True,'model_cache_prepared':True,'gpu':{'available':True,'message':'Metal OK'}}
            self.assertTrue(server_routing.connection_status_payload({'kind':'image'})['ok'])
            client.return_value.health.assert_called_with(timeout=3)
            client.return_value.health.return_value={'ok':True,'model_cache_prepared':False,'gpu':{'available':True}}
            self.assertFalse(server_routing.connection_status_payload({'kind':'image'})['ok'])

    def test_gcp_probe_uses_read_only_model_metadata_and_never_exposes_key(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'settings.json'
            path.write_text(json.dumps({'model_id':'gemma-4-31b-it','api_key':'private-test-key'}))
            client=GoogleAIStudioClient(path)
            class Response:
                def __enter__(self): return self
                def __exit__(self,*_args): pass
                def read(self): return b'{"name":"models/gemma-4-31b-it"}'
            with patch('urllib.request.urlopen',return_value=Response()) as call:
                result=client.probe_connection()
            request=call.call_args.args[0]
            self.assertEqual(request.get_method(),'GET')
            self.assertNotIn('generateContent',request.full_url)
            self.assertNotIn('private-test-key',request.full_url)
            self.assertTrue(result['ok']); self.assertTrue(result['gpu_managed']); self.assertIsNone(result['gpu_ok'])
            self.assertNotIn('private-test-key',json.dumps(result))

    def test_ui_status_refresh_can_skip_nonadaptive_backend_health_probes(self):
        handler=server_routing.RoutingHandler.__new__(server_routing.RoutingHandler)
        handler.path='/api/status?probe=0'
        with patch.object(handler,'is_authenticated',return_value=True), patch.object(handler,'write_json'), patch.object(server_routing,'status_payload',return_value={}) as status:
            handler.do_GET()
        status.assert_called_once_with(probe_health=False)


if __name__=='__main__': unittest.main()
