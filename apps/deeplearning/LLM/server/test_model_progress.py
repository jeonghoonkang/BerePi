import io
import json
import os
import subprocess
import tempfile
import threading
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import model_progress


class PullHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, payload))
        status, events = self.server.responses.pop(0)
        self.send_response(status)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        for event in events:
            self.wfile.write(json.dumps(event).encode() + b"\n")
            self.wfile.flush()


class ModelProgressTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), PullHandler)
        self.server.responses = []
        self.server.calls = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.thread.join(timeout=3)
        self.server.server_close()

    def test_real_byte_progress_speed_eta_and_verification_are_readable(self):
        self.server.responses = [(200, [
            {"status": "pulling manifest"},
            {"status": "pulling layer", "digest": "sha256:abc123", "total": 1024, "completed": 0},
            {"status": "pulling layer", "digest": "sha256:abc123", "total": 1024, "completed": 512},
            {"status": "pulling layer", "digest": "sha256:abc123", "total": 1024, "completed": 1024},
            {"status": "verifying sha256 digest"}, {"status": "success"},
        ])]
        output = io.StringIO()
        model_progress.pull_ollama("qwen3.8:27b-q4_K_M", self.url, model_progress.Display(output))
        text = output.getvalue()
        for value in ("50.0%", "100.0%", "512.0 B", "1.0 KiB", "ETA", "VERIFY", "READY"):
            self.assertIn(value, text)
        self.assertNotIn("\033", text)
        self.assertEqual(self.server.calls[0], ("/api/pull", {"model": "qwen3.8:27b-q4_K_M", "stream": True}))

    def test_interrupted_stream_or_api_error_never_reports_ready(self):
        for status, events in ((200, [{"status": "pulling manifest"}]),
                               (200, [{"error": "download failed"}]),
                               (400, [{"error": "requires a newer version of Ollama"}])):
            self.server.responses = [(status, events)]
            output = io.StringIO()
            with self.subTest(status=status, events=events), self.assertRaises(RuntimeError):
                model_progress.pull_ollama("gemma4:31b", self.url, model_progress.Display(output))
            self.assertNotIn("READY", output.getvalue())

    def test_resumed_layer_uses_existing_byte_offset_for_speed(self):
        output = io.StringIO()
        display = model_progress.Display(output)
        with patch.object(model_progress.time, "monotonic", side_effect=[10.0, 12.0]):
            display.event({"status": "pulling", "digest": "a", "total": 4096, "completed": 1024})
            display.event({"status": "pulling", "digest": "a", "total": 4096, "completed": 2048})
        self.assertIn("512.0 B/s", output.getvalue())
        self.assertIn("ETA 00:04", output.getvalue())

    def test_shell_cache_hit_and_pythonless_container_fallback(self):
        helper = Path(__file__).with_name("model_progress.sh")
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "ollama"
            binary.write_text('#!/bin/bash\ncase "$1" in show) exit "${SHOW_STATUS:-1}";; pull) echo "native progress 100%"; exit "${PULL_STATUS:-0}";; esac\n')
            binary.chmod(0o755)
            command = '''source "$1"
command() { if [[ "$*" == '-v python3' ]]; then return 1; else builtin command "$@"; fi; }
pretty_ensure_model "$2" gemma4:31b
'''
            for cached, code in ((True, 0), (False, 0), (False, 9)):
                result = subprocess.run(["bash", "-c", command, "bash", str(helper), str(binary)],
                    env=dict(os.environ, SHOW_STATUS="0" if cached else "1", PULL_STATUS=str(code)), capture_output=True, text=True)
                self.assertEqual(result.returncode, code, result)
                if cached:
                    self.assertIn("CACHED", result.stderr)
                    self.assertNotIn("native progress", result.stdout)
                else:
                    self.assertIn("native progress 100%", result.stdout)
                    self.assertIn("ERROR" if code else "READY", result.stderr)

    def test_gemma_upgrade_retry_preserves_download_error_and_uses_new_api(self):
        self.server.responses = [(400, [{"error": "requires a newer version of Ollama"}]),
                                 (200, [{"status": "success"}])]
        root = Path(__file__).resolve().parent.parent
        helper = root / "server/model_progress.sh"
        for name in ("start.sh", "run_service.sh"):
            source = (root / "5090/run_gemma4_ollama/server" / name).read_text()
            function = source[source.index("pull_ollama_model() {"):source.index("model_is_installed() {")]
            command = '''set -euo pipefail
source "$1"
OLLAMA_BIN=/not-used-by-api
OLLAMA_MODEL=gemma4:31b
install_ollama() { echo '[UPGRADE] Ollama'; }
find_ollama_bin() { echo /not-used-by-api; }
restart_started_ollama() { :; }
''' + function + "\npull_ollama_model\n"
            with self.subTest(script=name):
                # Reset the response pair for each launcher.
                self.server.responses = [(400, [{"error": "requires a newer version of Ollama"}]), (200, [{"status": "success"}])]
                result = subprocess.run(["bash", "-c", command, "bash", str(helper)],
                    env=dict(os.environ, OLLAMA_HOST=self.url), capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, 0, result)
                self.assertIn("[UPGRADE]", result.stdout)
                self.assertIn("READY", result.stderr)

    def test_huggingface_snapshot_reuses_library_cache_and_enables_progress(self):
        calls = []
        hub = types.ModuleType("huggingface_hub")
        utils = types.ModuleType("huggingface_hub.utils")
        hub.snapshot_download = lambda **kwargs: calls.append(kwargs) or "/cache/model/snapshot"
        utils.enable_progress_bars = lambda: calls.append("enable-progress")
        output = io.StringIO()
        with patch.dict("sys.modules", {"huggingface_hub": hub, "huggingface_hub.utils": utils}), patch.dict(os.environ):
            model_progress.download_huggingface("google/gemma-4-31b-it", model_progress.Display(output))
            self.assertEqual(os.environ["HF_HUB_DISABLE_PROGRESS_BARS"], "0")
        self.assertEqual(calls, ["enable-progress", {"repo_id": "google/gemma-4-31b-it"}])
        self.assertIn("READY", output.getvalue())
        self.assertIn("/cache/model/snapshot", output.getvalue())

    def test_dgx_preparation_failure_prevents_serving_and_success_prints_access(self):
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            server = temp / "LLM/dgx_spark/server"
            common = temp / "LLM/server"
            server.mkdir(parents=True)
            common.mkdir()
            for name in ("service_address.sh", "model_progress.py"):
                (common / name).write_text((root / "server" / name).read_text())
            (server / "run.sh").write_text((root / "dgx_spark/server/run.sh").read_text())
            (server / "hf_key.txt").write_text("dummy-test-token")
            for name, body in {
                "sudo": 'exec "$@"',
                "docker": 'if [[ "$*" == *model_progress.py*huggingface* ]]; then echo PREPARE >> "$CALLS"; exit "${PREPARE_EXIT:-0}"; fi\necho SERVE >> "$CALLS"\necho "Application startup complete."',
            }.items():
                binary = temp / name
                binary.write_text("#!/bin/bash\n" + body + "\n")
                binary.chmod(0o755)
            calls = temp / "calls"
            for code in (0, 7):
                calls.write_text("")
                result = subprocess.run(["bash", str(server / "run.sh"), "26000"], capture_output=True, text=True,
                    env=dict(os.environ, PATH=str(temp) + ":" + os.environ["PATH"], CALLS=str(calls), PREPARE_EXIT=str(code)), timeout=5)
                self.assertEqual(result.returncode, code, result)
                self.assertEqual(calls.read_text().splitlines(), ["PREPARE", "SERVE"] if code == 0 else ["PREPARE"])
                self.assertEqual("PORT: 26000" in result.stdout, code == 0)


if __name__ == "__main__":
    unittest.main()
