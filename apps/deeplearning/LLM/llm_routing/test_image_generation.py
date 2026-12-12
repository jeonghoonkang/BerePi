import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import image_generation
import server_routing

FLUX_PATH = Path(__file__).resolve().parent.parent / "server/Qwen38-flashnext/flux_server.py"
spec = importlib.util.spec_from_file_location("berepi_flux_server", FLUX_PATH)
flux = importlib.util.module_from_spec(spec)
spec.loader.exec_module(flux)


class ImageGenerationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.engine = flux.FluxEngine(self.root / "images")
        self.release = threading.Event()
        self.key = "test-api-key-" + "a" * 32
        self.service = ThreadingHTTPServer(("127.0.0.1", 0), flux.FluxHandler)
        self.service.engine, self.service.api_key = self.engine, self.key
        self.config_patch = patch.object(image_generation, "CONFIG_PATH", self.root / "image-settings.json")
        self.config_patch.start()
        self.client = image_generation.ImageGenerationClient()
        self.client.save({"host": "127.0.0.1", "port": self.service.server_port, "api_key": self.key})
        self.router = ThreadingHTTPServer(("127.0.0.1", 0), server_routing.RoutingHandler)
        self.token = server_routing.create_session()
        self.threads = []
        for server in (self.service, self.router):
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.threads.append(thread)

    def tearDown(self):
        self.release.set()
        self.engine.stop()
        for server, thread in zip((self.service, self.router), self.threads):
            server.shutdown()
            thread.join(timeout=3)
            server.server_close()
        self.config_patch.stop()
        server_routing.AUTH_SESSIONS.pop(self.token, None)
        self.temp.cleanup()

    def request(self, path, payload=None, authenticated=True):
        headers = {"Content-Type": "application/json"}
        if authenticated:
            headers["Cookie"] = f"{server_routing.SESSION_COOKIE_NAME}={self.token}"
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.router.server_port}{path}",
            data=json.dumps(payload).encode() if payload is not None else None, headers=headers,
        )
        return urllib.request.urlopen(request, timeout=5)

    def completed(self, job_id):
        for _ in range(200):
            result = self.client.job(job_id)["job"]
            if result["status"] in ("completed", "failed"):
                return result
            time.sleep(0.05)
        self.fail("Job did not finish")

    def test_settings_hide_key_and_use_private_file_permissions(self):
        with self.request("/api/image-generation/settings") as response:
            data = json.load(response)
        self.assertTrue(data["api_key_configured"])
        self.assertNotIn(self.key, json.dumps(data))
        self.assertEqual(self.client.config_path.stat().st_mode & 0o777, 0o600)
        self.client.save({"host": "localhost", "port": 26010, "api_key": ""})
        self.assertEqual(self.client.settings()["api_key"], self.key)

    def test_five_character_key_works_and_four_character_key_is_rejected(self):
        self.client.save({"host": "127.0.0.1", "port": self.service.server_port, "api_key": "abcde"})
        self.service.api_key = "abcde"
        self.assertTrue(self.client.health()["ok"])
        with self.assertRaisesRegex(ValueError, "at least 5"):
            self.client.save({"host": "localhost", "port": 26010, "api_key": "abcd"})
        self.assertEqual(self.client.settings()["api_key"], "abcde")

    def test_flux_startup_accepts_five_character_key(self):
        key_file = self.root / "short-key.conf"
        key_file.write_text("abcd\n")
        command = [sys.executable, str(FLUX_PATH), "--host", "127.0.0.1", "--port", "0",
                   "--key-file", str(key_file), "--output-dir", str(self.root / "startup-images")]
        result = subprocess.run(command, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertIn("at least 5", result.stderr)
        key_file.write_text("abcde\n")
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            import selectors
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                self.assertTrue(selector.select(timeout=5), "FLUX startup did not report readiness")
                self.assertIn("FLUX API ready", process.stdout.readline())
            self.assertIsNone(process.poll())
        finally:
            process.terminate()
            process.communicate(timeout=5)

    def test_router_and_flux_require_authentication(self):
        for path in ("settings", "health", "images/" + "a" * 32 + ".jpg"):
            with self.subTest(path=path), self.assertRaises(urllib.error.HTTPError) as error:
                self.request("/api/image-generation/" + path, authenticated=False)
            self.assertEqual(error.exception.code, 401)
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(f"http://127.0.0.1:{self.service.server_port}/health")
        self.assertEqual(error.exception.code, 401)

    def test_validation_and_busy_job_rejection(self):
        for data in ({"prompt": ""}, {"prompt": "cat", "width": 1025}, {"prompt": "cat", "seed": -1}):
            with self.subTest(data=data), self.assertRaises(RuntimeError):
                self.client.submit(data)
        def wait_generate(job_id, params):
            self.release.wait(timeout=5)
            raise RuntimeError("test generation stopped")
        self.engine.generate = wait_generate
        first = self.client.submit({"prompt": "cat"})["job"]
        with self.assertRaisesRegex(RuntimeError, "409"):
            self.client.submit({"prompt": "second"})
        self.release.set()
        result = self.completed(first["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("test generation stopped", result["error"])

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "JPEG conversion integration test needs Pillow")
    def test_worker_png_to_jpg_router_preview_and_download(self):
        # Use a tiny fake MFLUX module to verify real subprocess arguments and JPEG
        # conversion without downloading model weights or requiring an MLX GPU.
        fake_root = self.root / "fake_modules"
        package = fake_root / "mflux/models/flux2/cli"
        package.mkdir(parents=True)
        (package / "flux2_generate.py").write_text('''
import sys
from pathlib import Path
from PIL import Image
def main():
    args = sys.argv[1:]
    def value(flag): return args[args.index(flag)+1]
    assert value('--model') == 'flux2-klein-4b'
    assert value('-q') == '4' and value('--steps') == '4' and '--low-ram' in args
    assert Path(value('--prompt-file')).read_text() == 'red cat; $(do-not-execute)'
    Image.new('RGB', (int(value('--width')), int(value('--height'))), 'red').save(value('--output'))
''')
        with patch.dict(os.environ, {"PYTHONPATH": str(fake_root)}):
            with self.request("/api/image-generation/jobs", {"prompt": "red cat; $(do-not-execute)", "width": 256, "height": 256, "seed": 42}) as response:
                self.assertEqual(response.status, 202)
                job_id = json.load(response)["job"]["id"]
            result = self.completed(job_id)
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["seed"], 42)
        with self.request(f"/api/image-generation/jobs/{job_id}") as response:
            self.assertEqual(json.load(response)["job"]["image_url"], f"/api/image-generation/images/{job_id}.jpg")
        from PIL import Image
        for suffix, disposition in (("", "inline"), ("?download=1", "attachment")):
            with self.request(f"/api/image-generation/images/{job_id}.jpg{suffix}") as response:
                self.assertEqual(response.headers.get_content_type(), "image/jpeg")
                self.assertTrue(response.headers["Content-Disposition"].startswith(disposition))
                with Image.open(io.BytesIO(response.read())) as image:
                    self.assertEqual(image.format, "JPEG")
                    self.assertEqual(image.size, (256, 256))
        self.assertIsNone(self.engine.process)
        self.assertFalse(self.engine.busy.locked())

    def test_invalid_job_id_never_becomes_a_backend_path(self):
        for job_id in ("../secret", "a" * 31, "http://other-host/"):
            with self.subTest(job_id=job_id), self.assertRaises(ValueError):
                self.client.image(job_id)


if __name__ == "__main__":
    unittest.main()
