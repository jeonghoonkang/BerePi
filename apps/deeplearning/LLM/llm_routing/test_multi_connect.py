"""Exercise two independent routers and a local HTTP model server."""
import importlib.util
import json
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import server_routing


class ModelServer(BaseHTTPRequestHandler):
    def reply(self, data):
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.reply({"models": [{"name": "vision"}]})

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, self.headers, data))
        if hasattr(self.server, "both_active"):
            self.server.started.set()
            self.server.both_active.wait(timeout=4)
        self.reply({"response": "테스트 응답", "model": data["model"]})

    def log_message(self, *args):
        pass


class MultiConnectTests(unittest.TestCase):
    def listen(self, handler):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True).start()
        return server

    def router(self, name):
        spec = importlib.util.spec_from_file_location(name, server_routing.__file__)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        self.addCleanup(sys.modules.pop, name)
        spec.loader.exec_module(module)
        folder = self.root / name
        module.CONFIG_PATH = folder / "targets.json"
        module.MEMORY_DB_PATH = folder / "memory.sqlite3"
        module.LOG_DIR = folder / "logs"
        module.ACCESS_LOG_PATH = module.LOG_DIR / "access.jsonl"
        module.ADMIN_PASSWORD_PATH = folder / "admin.conf"
        folder.mkdir(parents=True, exist_ok=True)
        module.ADMIN_PASSWORD_PATH.write_text(name + "-secret")
        module.PORT = self.listen(module.RoutingHandler).server_port
        return module

    def setUp(self):
        env = patch.dict(server_routing.os.environ, LLM_ROUTING_ADMIN_PASSWORD="")
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.gpu = self.listen(ModelServer)
        self.gpu.calls = []
        self.first = self.router("router1")
        self.second = self.router("router2")
        self.direct = self.first.LLMTarget("gpu", "GPU", "127.0.0.1", self.gpu.server_port,
                                           model="vision", api_number=8)
        self.first.save_targets([self.direct])
        self.peer = self.second.LLMTarget("peer", "Router 1", "127.0.0.1", self.first.PORT,
                                         api_type="llm_routing", api_number=3, model="auto",
                                         password="router1-secret")
        self.second.save_targets([self.peer])

    def test_relay_credentials_rotation_and_scope(self):
        server = self.first
        url = f"http://127.0.0.1:{server.PORT}"
        headers = {"Cookie": f"{server.SESSION_COOKIE_NAME}={server.create_session()}"}
        payload = dict(kind="relay", login="peer-a", current_password="router1-secret",
                       new_password="new-test-secret", confirm_password="new-test-secret")
        with self.assertRaises(server.BackendAuthenticationError):
            server.request_json(url + "/api/credentials", payload)
        with self.assertRaises(server.BackendAuthenticationError):
            server.request_json(url + "/api/credentials", payload, headers=dict(headers, Origin="https://other.invalid"))
        server.request_json(url + "/api/credentials", payload, headers=headers)
        self.assertNotIn(payload["new_password"], server.relay_path().read_text())
        self.assertEqual(server.relay_path().stat().st_mode & 0o777, 0o600)
        with self.assertRaises(self.second.BackendAuthenticationError):
            self.second.fetch_target_models(self.peer)
        self.peer.password = payload["new_password"]
        self.peer.access_id = "wrong"
        with self.assertRaises(self.second.BackendAuthenticationError):
            self.second.fetch_target_models(self.peer)
        self.peer.access_id = payload["login"]
        handler = self.second.RoutingHandler.__new__(self.second.RoutingHandler)
        handler.upsert_target(vars(self.peer).copy())
        self.assertEqual(self.second.target_by_id("peer").access_id, "peer-a")
        self.assertIn("vision", self.second.fetch_target_models(self.peer))
        inventory = self.second.remote_gpu_inventory("peer")
        self.assertEqual(inventory["targets"][0]["id"], "gpu")
        self.assertNotIn("password", json.dumps(inventory))
        relay = self.second.target_auth_headers(self.peer)
        with self.assertRaises(server.BackendAuthenticationError):
            server.request_json(url + "/api/credentials", headers=relay)
        with self.assertRaises(server.BackendAuthenticationError):
            server.request_json(url + "/api/login", {"password": self.peer.password})
        result = server.request_json(url + "/api/generate", {"prompt": "hello"}, headers=relay)
        self.assertEqual(result["target_id"], "gpu")
        payload.update(login="peer-b", new_password="rotated-secret", confirm_password="rotated-secret")
        server.request_json(url + "/api/credentials", payload, headers=headers)
        with self.assertRaises(server.BackendAuthenticationError):
            server.request_json(url + "/api/generate", {"prompt": "hello"}, headers=relay)
        self.peer.access_id, self.peer.password = payload["login"], payload["new_password"]
        self.assertIn("vision", self.second.fetch_target_models(self.peer))

    def test_change_admin_password(self):
        server = self.first
        server.ADMIN_PASSWORD_PATH = self.root / "admin.conf"
        server.ADMIN_PASSWORD_PATH.write_text("original-main\nother-password\n")
        url = f"http://127.0.0.1:{server.PORT}/api/credentials"
        token = server.create_session()
        headers = {"Cookie": f"{server.SESSION_COOKIE_NAME}={token}"}
        payload = dict(kind="admin", current_password="original-main",
                       new_password="새로운-암호-123456", confirm_password="새로운-암호-123456")
        with patch.dict(server.os.environ, LLM_ROUTING_ADMIN_PASSWORD=""):
            for bad in (dict(current_password="wrong"), dict(confirm_password="oops")):
                with self.assertRaisesRegex(RuntimeError, "400"):
                    server.request_json(url, dict(payload, **bad), headers=headers)
            server.request_json(url, payload, headers=headers)
            self.assertFalse(server.valid_session(token))
            self.assertFalse(server.valid_admin_password("original-main"))
            self.assertTrue(server.valid_admin_password("other-password"))
            self.assertTrue(server.valid_admin_password(payload["new_password"]))
            self.assertNotIn(payload["new_password"], server.ADMIN_PASSWORD_PATH.read_text())

    def test_managed_admin_and_damaged_relay_settings(self):
        server = self.first
        with patch.dict(server.os.environ, LLM_ROUTING_ADMIN_PASSWORD="external-admin"):
            with self.assertRaisesRegex(ValueError, "환경변수"):
                server.change_credentials(dict(kind="admin", current_password="external-admin",
                                               new_password="managed-new-test", confirm_password="managed-new-test"))
        server.relay_path().write_text("broken")
        with self.assertRaises(self.second.BackendAuthenticationError):
            self.second.fetch_target_models(self.peer)
        server.ADMIN_PASSWORD_PATH.write_text("")
        self.assertFalse(server.valid_admin_password("change-me-now"))

    def test_only_peer_registered_auto_forwards_once(self):
        self.assertEqual(self.second.fetch_target_models(self.peer), ["auto", "vision"])
        self.assertTrue(self.second.connection_status_payload({"kind": "prompt"})["model_ok"])
        result = self.second.request_json(
            f"http://127.0.0.1:{self.second.PORT}/api/generate/3",
            {"messages": [{"role": "user", "content": "explain please"}],
             "system": "한국어로", "images": ["data:image/png;base64,YWJj"],
             "user_id": "local-owner", "client_id": "local-client", "api_password": "router2-secret"},
            timeout=5)
        self.assertEqual(result["response"], "테스트 응답")
        self.assertEqual(result["model"], "vision")
        self.assertEqual(result["llm_dispatch_model_number"], 3)
        self.assertEqual(result["upstream_target"]["api_number"], 8)
        self.assertEqual(result["llm_dispatch_count"], 1)
        (path, headers, data), = self.gpu.calls
        self.assertEqual(path, "/api/generate")
        self.assertNotIn("Authorization", headers)
        self.assertNotIn(self.second.RELAY_HEADER, headers)
        self.assertEqual(data["model"], "vision")
        self.assertEqual(data["images"], ["YWJj"])
        self.assertIn("explain please", data["prompt"])
        self.assertEqual(data["system"], "한국어로")
        self.assertNotIn("secret", json.dumps(result))
        self.assertNotIn("local-owner", json.dumps(data))

    def test_auth_and_cycle_rejection(self):
        self.peer.password = "wrong"
        with self.assertRaises(self.second.BackendAuthenticationError):
            self.second.fetch_target_models(self.peer)
        self.peer.password = "router1-secret"
        self.assertFalse(self.first.target_health(self.peer)["ok"])
        reverse = self.first.LLMTarget("reverse", "Router 2", "127.0.0.1", self.second.PORT,
                                      api_type="llm_routing", password="router2-secret")
        self.first.save_targets([reverse])
        self.assertFalse(self.second.target_health(self.peer)["ok"])
        with self.assertRaisesRegex(RuntimeError, "No enabled"):
            self.second.request_json(self.peer.base_url + "/api/generate", {"prompt": "hello"},
                                     timeout=3, headers=self.second.target_auth_headers(self.peer))
        self.assertFalse(self.gpu.calls)

    def test_original_and_relay_clients_share_upstream_scheduler(self):
        # Hold the first request until the second reaches a different GPU queue.
        other = self.first.LLMTarget("gpu2", "GPU 2", "127.0.0.1", self.gpu.server_port,
                                     model="vision", api_number=9)
        self.first.save_targets([self.direct, other])
        self.gpu.started = threading.Event()
        self.gpu.both_active = threading.Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as clients:
            def ask(router, password):
                return router.request_json(f"http://127.0.0.1:{router.PORT}/api/generate",
                                           {"prompt": "hello", "api_password": password}, timeout=6)
            original = clients.submit(ask, self.first, "router1-secret")
            self.assertTrue(self.gpu.started.wait(timeout=3))
            relayed = clients.submit(ask, self.second, "router2-secret")
            self.assertEqual({original.result()["target_id"], relayed.result()["upstream_target"]["target_id"]},
                             {"gpu", "gpu2"})
        self.assertEqual(len(self.gpu.calls), 2)

    def test_registration_masks_password_and_model_choice_reaches_matching_server(self):
        handler = self.second.RoutingHandler.__new__(self.second.RoutingHandler)
        payload = vars(self.peer).copy()
        payload.pop("model")
        saved = handler.upsert_target(payload)
        self.assertEqual(saved["model"], "auto")
        self.assertEqual(saved["password"], self.second.MASKED_SECRET)
        with self.assertRaises(ValueError):
            handler.upsert_target(dict(saved, host="different.example"))
        other = self.first.LLMTarget("other", "Other GPU", "127.0.0.1", self.gpu.server_port,
                                     model="other", api_number=7)
        self.first.save_targets([other, self.direct])
        result = self.second.request_json(
            f"http://127.0.0.1:{self.second.PORT}/api/generate",
            {"prompt": "hello", "model": "vision", "api_password": "router2-secret"}, timeout=5)
        self.assertEqual(result["upstream_target"]["target_id"], "gpu")
        self.assertEqual(result["model"], "vision")

    def test_legacy_status_and_forwarded_fields(self):
        detailed = {"targets": [{"id": "one", "model": "vision"}, {"id": "two", "model": "off"}],
                    "metrics": {"one": {"dispatch_eligible": True}, "two": {"dispatch_eligible": False}}}
        with patch.object(self.second, "request_json", return_value=detailed) as request:
            self.assertEqual(self.second.fetch_target_models(self.peer), ["auto", "vision"])
            request.return_value = {"service": "llm-routing", "available_targets": 1, "targets": []}
            self.assertFalse(self.second.target_health(self.peer)["ok"])
        _, body = self.second.build_backend_payload(self.peer, {
            "prompt": "hello", "target_id": "peer", "api_number": 3, "client_id": "local",
            "password": "secret", "api_password": "secret", "user_id": "local", "selected_gpu": "3",
            "temperature": .5, "model": "vision", "stream": True})
        self.assertEqual(body, {"prompt": "hello", "temperature": .5, "model": "vision",
                                "stream": False, "use_memory": False})

    def test_remote_inventory_session_status_and_privacy(self):
        self.direct.password = "backend-secret"
        self.direct.access_id = "backend-login"
        self.direct.notes = "internal-note"
        self.direct.selected_gpu = "0"
        self.direct.selected_gpu_label = "GPU 0: RTX"
        off = self.first.LLMTarget("off", "Off", "127.0.0.1", 1234, enabled=False)
        bad = self.first.LLMTarget("bad", "Bad", "127.0.0.1", 1235)
        reverse = self.first.LLMTarget("other", "Other", "127.0.0.1", self.second.PORT,
                                       api_type="llm_routing", password="router2-secret")
        self.first.save_targets([self.direct, off, bad, reverse])
        url = f"http://127.0.0.1:{self.second.PORT}/api/remote-gpu-status"
        body = {"target_id": "peer", "host": "ignored.invalid", "password": "ignored"}
        with self.assertRaises(self.second.BackendAuthenticationError):
            self.second.request_json(url, body)
        headers = {"Cookie": f"{self.second.SESSION_COOKIE_NAME}={self.second.create_session()}"}
        original = self.first.target_health

        def probe(target):
            if target.id == "bad":
                return {"ok": False, "error": "sensitive-error"}
            return original(target)

        with patch.object(self.first, "target_health", side_effect=probe), patch.object(
                self.first, "local_system_stats", return_value={"access_log": "private-log"}):
            result = self.second.request_json(url, body, headers=headers, timeout=5)
        rows = {row["id"]: row for row in result["targets"]}
        self.assertEqual({key: row["status"] for key, row in rows.items()},
                         {"gpu": "ok", "off": "disabled", "bad": "error"})
        self.assertEqual(rows["gpu"]["gpu"], "GPU 0: RTX")
        self.assertEqual(rows["gpu"]["api_number"], 8)
        self.assertIn("uptime", result["router"])
        self.assertIn("started_at", result["router"])
        for key in ("total_response_seconds", "last_response_seconds", "total_prompts",
                    "active_requests", "pending_queue", "queue_state", "last_seen_at"):
            self.assertIn(key, rows["gpu"])
        self.assertGreater(rows["gpu"]["checked_at"], 0)
        self.assertIsNone(rows["off"]["checked_at"])
        for hidden in ("secret", "password", "access_id", "backend-login", "internal-note",
                       "sensitive-error", "private-log", "target_history"):
            self.assertNotIn(hidden, json.dumps(result))
        self.assertFalse(self.gpu.calls)
        self.assertEqual([t.id for t in self.second.load_targets()], ["peer"])

    def test_remote_inventory_rejects_non_peer_and_public_fallback(self):
        self.peer.enabled = False
        self.second.save_targets([self.peer, self.direct])
        with patch.object(self.second, "request_json") as request:
            for target_id in ("missing", "gpu", "peer"):
                with self.assertRaises(ValueError):
                    self.second.remote_gpu_inventory(target_id)
            request.assert_not_called()
        self.peer.enabled = True
        self.peer.password = "incorrect"
        self.second.save_targets([self.peer])
        with self.assertRaisesRegex(ValueError, "메인 암호"):
            self.second.remote_gpu_inventory("peer")
        with patch.object(self.second, "request_json", side_effect=RuntimeError("private body")):
            with self.assertRaisesRegex(RuntimeError, "주소와 연결") as error:
                self.second.remote_gpu_inventory("peer")
            self.assertNotIn("private body", str(error.exception))
