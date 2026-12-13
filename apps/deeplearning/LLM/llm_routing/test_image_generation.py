import importlib.util
import contextlib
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
        self.service.model_cache_prepared = False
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
                   "--key-file", str(key_file), "--output-dir", str(self.root / "startup-images"),
                   "--skip-model-prepare"]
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
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.request('/api/connection-status', {'kind':'image'}, authenticated=False)
        self.assertEqual(error.exception.code, 401)

    def test_metal_gpu_probe_checks_backend_and_shares_only_a_short_cache(self):
        from types import SimpleNamespace
        with patch.object(flux.subprocess, 'run', return_value=SimpleNamespace(returncode=0,stdout='1\n')) as check:
            self.assertTrue(self.engine.gpu_health()['available'])
            self.assertTrue(self.engine.gpu_health()['available'])
            self.assertEqual(check.call_count,1)
            self.assertEqual(check.call_args.kwargs['timeout'],2)
        self.engine.gpu_probe_at=0
        with patch.object(flux.subprocess,'run',side_effect=subprocess.TimeoutExpired('metal',2)):
            self.assertFalse(self.engine.gpu_health()['available'])

    def test_startup_preparation_failure_does_not_report_api_ready(self):
        fake_root = self.root / "broken_mflux"
        package = fake_root / "mflux/models/flux2/cli"
        package.mkdir(parents=True)
        (package / "flux2_generate.py").write_text('''
class Parser:
    def parse_args(self): return None
def build_parser(): return Parser()
class Flux2Command:
    @staticmethod
    def load(args): raise RuntimeError('Download failed: offline test')
''')
        key_file = self.root / "startup-key.conf"
        key_file.write_text("abcde\n")
        result = subprocess.run([
            sys.executable, str(FLUX_PATH), "--host", "127.0.0.1", "--port", "0",
            "--key-file", str(key_file), "--output-dir", str(self.root / "broken-output"),
        ], env=dict(os.environ, PYTHONPATH=str(fake_root)), capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("FLUX API ready", result.stdout)
        self.assertIn("Download failed: offline test", result.stderr)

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

    def test_worker_progress_reaches_terminal_and_log_before_exit(self):
        received = threading.Event()
        class Console(io.StringIO):
            def write(self, text):
                result = super().write(text)
                if "50%" in self.getvalue():
                    received.set()
                return result
        console = Console()
        gate = self.root / "finish-download"
        log = self.root / "progress.log"
        errors = []
        code = ("import os, sys, time; "
                "assert os.environ['HF_HUB_DISABLE_PROGRESS_BARS'] == '0'; "
                "sys.stdout.write('Downloading weights: 25%\\r'); sys.stdout.flush(); "
                "sys.stderr.write('Downloading weights: 50%\\r'); sys.stderr.flush(); "
                f"\nwhile not os.path.exists({str(gate)!r}): time.sleep(0.01)\n"
                "sys.stderr.write('Downloading weights: 100%\\n'); sys.stderr.flush()")
        def run():
            try:
                self.engine.run_worker([sys.executable, "-u", "-c", code], log)
            except Exception as exc:
                errors.append(exc)
        with contextlib.redirect_stderr(console), patch.dict(os.environ, {"HF_HUB_DISABLE_PROGRESS_BARS": "1"}):
            worker = threading.Thread(target=run)
            worker.start()
            try:
                self.assertTrue(received.wait(timeout=5), "Progress was buffered until process exit")
                self.assertTrue(worker.is_alive())
                self.assertIn(b"50%\r", log.read_bytes())
            finally:
                gate.touch()
                worker.join(timeout=5)
        self.assertFalse(worker.is_alive())
        self.assertFalse(errors, errors)
        self.assertIn("100%", console.getvalue())
        self.assertIn(b"100%", log.read_bytes())

    def test_worker_timeout_reaps_process_and_keeps_progress_log(self):
        self.engine.timeout = 0.2
        log = self.root / "timeout.log"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(RuntimeError, "timed out"):
            self.engine.run_worker([sys.executable, "-u", "-c", "import time; print('Loading...', flush=True); time.sleep(30)"], log)
        self.assertIsNone(self.engine.process)
        self.assertIn(b"Loading...", log.read_bytes())

    def fake_mflux_modules(self):
        # Use a tiny fake MFLUX module to verify real subprocess arguments and JPEG
        # conversion without downloading model weights or requiring an MLX GPU.
        fake_root = self.root / "fake_modules"
        package = fake_root / "mflux/models/flux2/cli"
        package.mkdir(parents=True)
        (package / "flux2_generate.py").write_text('''
import sys
import argparse
from pathlib import Path
from PIL import Image
def build_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model')
    parser.add_argument('-q')
    parser.add_argument('--low-ram', action='store_true')
    parser.add_argument('--prompt')
    return parser
class Flux2Command:
    @staticmethod
    def load(args):
        assert args.model == 'flux2-klein-4b' and args.q == '4'
        sys.stderr.write('Downloading model: 50%\\rDownloading model: 100%\\n')
        sys.stderr.flush()
def main():
    args = sys.argv[1:]
    def value(flag): return args[args.index(flag)+1]
    assert value('--model') == 'flux2-klein-4b'
    assert value('-q') == '4' and value('--steps') == '4' and '--low-ram' in args
    assert Path(value('--prompt-file')).read_text() == 'red cat; $(do-not-execute)'
    Image.new('RGB', (int(value('--width')), int(value('--height'))), 'red').save(value('--output'))
''')
        return fake_root

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "JPEG conversion integration test needs Pillow")
    def test_worker_png_to_jpg_router_preview_and_download(self):
        fake_root = self.fake_mflux_modules()
        with patch.dict(os.environ, {"PYTHONPATH": str(fake_root)}):
            with contextlib.redirect_stderr(io.StringIO()) as progress:
                self.engine.prepare()
            self.assertIn("Downloading model: 100%", progress.getvalue())
            self.assertIn(b"Downloading model: 100%", (self.engine.directory / "startup-model.log").read_bytes())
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

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Image editing integration test needs Pillow")
    def test_multi_turn_edit_uses_previous_jpg_and_prompts_and_survives_restart(self):
        fake_root = self.fake_mflux_modules()
        (fake_root / "mflux/models/flux2/cli/flux2_edit_generate.py").write_text('''
import sys
from pathlib import Path
from PIL import Image
def main():
    args = sys.argv[1:]
    def value(flag): return args[args.index(flag)+1]
    reference = Path(value('--image-paths'))
    assert reference.is_file() and reference.suffix == '.jpg'
    prompt = Path(value('--prompt-file')).read_text()
    assert 'Edit the provided image' in prompt and 'Earlier user instructions' in prompt
    assert 'red cat; $(do-not-execute)' in prompt
    if 'Add a green background' in prompt:
        assert 'Make the cat blue' in prompt
        with Image.open(reference) as image: assert image.getpixel((0,0))[2] > 200
        color = 'green'
    else:
        assert 'Make the cat blue' in prompt
        with Image.open(reference) as image: assert image.getpixel((0,0))[0] > 200
        color = 'blue'
    Image.new('RGB', (int(value('--width')), int(value('--height'))), color).save(value('--output'))
''')
        def submit(prompt, parent=None):
            payload = {"prompt": prompt, "width": 256, "height": 256, "seed": 42}
            if parent:
                payload["parent_job_id"] = parent
            with self.request("/api/image-generation/jobs", payload) as response:
                job_id = json.load(response)["job"]["id"]
            result = self.completed(job_id)
            self.assertEqual(result["status"], "completed", result)
            return result
        with patch.dict(os.environ, {"PYTHONPATH": str(fake_root)}):
            first = submit("red cat; $(do-not-execute)")
            second = submit("Make the cat blue", first["id"])
            self.assertEqual(second["mode"], "edit")
            self.assertEqual(second["history"], [first["prompt"], second["prompt"]])
            self.engine.jobs.clear()  # Completed turn metadata is kept on disk.
            self.assertEqual(self.client.job(second["id"])["job"]["status"], "completed")
            third = submit("Add a green background", second["id"])
            self.assertEqual(third["history"], [first["prompt"], second["prompt"], third["prompt"]])
            branch = submit("Make the cat blue", first["id"])
            self.assertEqual(branch["history"], [first["prompt"], branch["prompt"]])
            self.assertNotIn(third["prompt"], branch["history"])
        for turn in (first, second, third, branch):
            with self.request(f"/api/image-generation/images/{turn['id']}.jpg?download=1") as response:
                self.assertEqual(response.headers.get_content_type(), "image/jpeg")
                self.assertIn("attachment", response.headers["Content-Disposition"])

    def test_parent_image_validation_old_server_guard_and_context_budget(self):
        for parent in ("../secret", "a" * 32):
            with self.subTest(parent=parent), self.assertRaises((ValueError, RuntimeError)):
                self.client.submit({"prompt": "edit", "parent_job_id": parent})
        self.assertFalse(self.engine.busy.locked())
        with patch.object(self.client, "health", return_value={}), self.assertRaisesRegex(ValueError, "Update and restart"):
            self.client.submit({"prompt": "edit", "parent_job_id": "a" * 32})
        history = flux.prompt_history([str(index) * 4000 for index in range(20)])
        self.assertLessEqual(len(history), 8)
        self.assertLessEqual(sum(map(len, history)), 6000)

    def test_invalid_job_id_never_becomes_a_backend_path(self):
        for job_id in ("../secret", "a" * 31, "http://other-host/"):
            with self.subTest(job_id=job_id), self.assertRaises(ValueError):
                self.client.image(job_id)


if __name__ == "__main__":
    unittest.main()
