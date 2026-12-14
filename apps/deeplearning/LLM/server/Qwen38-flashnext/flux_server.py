#!/usr/bin/env python3
"""Small authenticated, asynchronous MFLUX companion for native Mac Ollama."""
from __future__ import annotations

import argparse
import codecs
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from command_history import record, show_history

MODEL = "flux2-klein-4b"
JOB_ID = r"[0-9a-f]{32}"


def generation_parameters(data):
    prompt = str(data.get("prompt") or "").strip()
    if not prompt or len(prompt) > 4000:
        raise ValueError("prompt must contain 1–4000 characters.")
    result = {"prompt": prompt}
    for name in ("width", "height"):
        value = int(data.get(name, 512))
        if not 256 <= value <= 1024 or value % 16:
            raise ValueError(f"{name} must be a multiple of 16 between 256 and 1024.")
        result[name] = value
    result["seed"] = int(data.get("seed", secrets.randbelow(2**32)))
    if not 0 <= result["seed"] < 2**32:
        raise ValueError("seed must be between 0 and 4294967295.")
    parent = str(data.get("parent_job_id") or "").strip()
    if parent:
        if not re.fullmatch(JOB_ID, parent):
            raise ValueError("Invalid parent image job ID.")
        result["parent_job_id"] = parent
    return result


def prompt_history(prompts):
    remaining = 6000
    result = []
    for prompt in reversed(prompts[-8:]):
        value = str(prompt)[-remaining:]
        if value:
            result.insert(0, value)
            remaining -= len(value)
        if not remaining:
            break
    return result


class FluxEngine:
    def __init__(self, directory: Path, timeout=1800):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self.jobs = {}
        self.lock = threading.RLock()
        self.busy = threading.Lock()
        self.process = None
        self.stopping = False
        self.model_cache_ready = False
        self.gpu_probe_lock = threading.Lock()
        self.gpu_probe_at = 0
        self.gpu_probe_result = {"available": None, "message": "GPU 확인 전"}

    def gpu_health(self):
        # Probe Metal in a short-lived process; do not import MLX or keep GPU
        # allocations in the HTTP server. Concurrent tabs share this short cache.
        with self.gpu_probe_lock:
            if time.monotonic() - self.gpu_probe_at < 4:
                return dict(self.gpu_probe_result)
            try:
                result = subprocess.run([sys.executable, "-c", "import mlx.core as mx; print(int(mx.metal.is_available()))"],
                                        capture_output=True, text=True, timeout=2)
                available = result.returncode == 0 and result.stdout.strip() == "1"
                self.gpu_probe_result = {"available": available, "name": "Apple Metal GPU",
                                         "message": "Metal GPU 연결 정상" if available else "Metal GPU 사용 가능 여부를 확인하지 못했습니다."}
            except (OSError, subprocess.TimeoutExpired):
                self.gpu_probe_result = {"available": False, "message": "GPU 상태 조회 실패/시간 초과"}
            self.gpu_probe_at = time.monotonic()
            return dict(self.gpu_probe_result)

    def submit(self, data):
        params = generation_parameters(data)
        previous = []
        if params.get("parent_job_id"):
            parent_id = params["parent_job_id"]
            image = self.directory / f"{parent_id}.jpg"
            with self.lock:
                known = self.jobs.get(parent_id)
                if known and known["status"] != "completed":
                    raise ValueError("The parent image has not completed successfully.")
                metadata = self.directory / f"{parent_id}.json"
                if metadata.is_file():
                    parent = json.loads(metadata.read_text(encoding="utf-8"))
                    if parent.get("status") != "completed":
                        raise ValueError("The parent image has not completed successfully.")
                    previous = parent.get("history") or [parent.get("prompt", "")]
                elif known:
                    previous = known.get("history") or [known.get("prompt", "")]
                else:
                    # Existing results from before multi-turn support have a JPG
                    # and prompt text, but no metadata file.
                    text = self.directory / f"{parent_id}.txt"
                    if not text.is_file():
                        raise ValueError("Parent image or its prompt was not found on this FLUX server.")
                    previous = [text.read_text(encoding="utf-8")[:4000]]
            if not image.is_file() or image.is_symlink():
                raise ValueError("Parent image was not found on this FLUX server.")
        params["history"] = prompt_history([*previous, params["prompt"]])
        params["mode"] = "edit" if params.get("parent_job_id") else "generate"
        if not self.busy.acquire(blocking=False):
            raise BlockingIOError("Another image is being generated. Wait for completion.")
        job_id = uuid.uuid4().hex
        with self.lock:
            self.jobs[job_id] = {"id": job_id, "status": "queued", "model": MODEL, **params}
            # Keep status memory bounded; JPGs remain on disk until manually removed.
            if len(self.jobs) > 100:
                self.jobs.pop(next(iter(self.jobs)))
        try:
            threading.Thread(target=self.run_job, args=(job_id, params), daemon=True).start()
        except Exception:
            self.busy.release()
            raise
        return self.status(job_id)

    def status(self, job_id):
        with self.lock:
            if job_id not in self.jobs:
                metadata = self.directory / f"{job_id}.json"
                if re.fullmatch(JOB_ID, job_id) and metadata.is_file():
                    return json.loads(metadata.read_text(encoding="utf-8"))
                raise FileNotFoundError("Job not found.")
            return dict(self.jobs[job_id])

    def update(self, job_id, **values):
        with self.lock:
            self.jobs[job_id].update(values)

    @staticmethod
    def mirror_output(source, log, console):
        # Read chunks rather than lines: tqdm updates use carriage returns and
        # must reach the terminal before a newline or process exit occurs.
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        while chunk := source.read(4096):
            log.write(chunk)
            log.flush()
            text = decoder.decode(chunk)
            try:
                console.write(text)
                console.flush()
            except (OSError, ValueError):
                pass  # A disconnected terminal must not cancel the job/log.
        remainder = decoder.decode(b"", final=True)
        if remainder:
            try:
                console.write(remainder)
                console.flush()
            except (OSError, ValueError):
                pass

    def run_worker(self, command, log_path):
        env = dict(os.environ)
        env["HF_HUB_DISABLE_PROGRESS_BARS"] = "0"
        env["PYTHONUNBUFFERED"] = "1"
        with log_path.open("wb") as log:
            with self.lock:
                if self.stopping:
                    raise RuntimeError("Service is stopping.")
                self.process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                                bufsize=0, env=env)
                process = self.process
            output = threading.Thread(target=self.mirror_output, args=(process.stdout, log, sys.stderr), daemon=True)
            output.start()
            try:
                code = process.wait(timeout=self.timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise RuntimeError(f"MFLUX download/generation timed out after {self.timeout} seconds.") from None
            finally:
                output.join()
                process.stdout.close()
                with self.lock:
                    self.process = None
        if code:
            with log_path.open("rb") as log:
                log.seek(max(0, log_path.stat().st_size - 2000))
                detail = log.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"MFLUX worker failed (exit {code}). {detail}")

    def prepare(self):
        print("[INFO] Checking FLUX.2 Klein 4B model cache; missing files will download below.", flush=True)
        print("[INFO] Startup progress log: " + str(self.directory / "startup-model.log"), flush=True)
        # Let the pinned MFLUX version resolve its own quantized repositories,
        # tokenizers and VAE. Do not guess cache filenames or download bf16 twice.
        code = ("from mflux.models.flux2.cli.flux2_generate import build_parser, Flux2Command; "
                "args = build_parser().parse_args(); Flux2Command.load(args)")
        self.run_worker([sys.executable, "-u", "-c", code, "--model", MODEL, "-q", "4",
                         "--low-ram", "--prompt", "Model cache preparation."],
                        self.directory / "startup-model.log")
        print("[INFO] FLUX model cache ready. Preparation worker exited and released model memory.", flush=True)
        self.model_cache_ready = True

    def generate(self, job_id, params):
        prompt_path = self.directory / f"{job_id}.txt"
        png_path = self.directory / f"{job_id}.png"
        jpg_path = self.directory / f"{job_id}.jpg"
        log_path = self.directory / f"{job_id}.log"
        prompt = params["prompt"]
        editing = bool(params.get("parent_job_id"))
        if editing:
            # The current change comes first so long conversations do not push
            # the latest instruction beyond the model text encoder's window.
            context = "\n".join(params.get("history", [])[:-1])[-1500:]
            prompt = ("Edit the provided image. Apply the following latest instruction; "
                      "it overrides conflicting earlier instructions:\n" + prompt +
                      "\nPreserve other image details unless this change requires otherwise.")
            if context:
                prompt += "\nEarlier user instructions for context only:\n" + context
        prompt_path.write_text(prompt, encoding="utf-8")
        module = "flux2_edit_generate" if editing else "flux2_generate"
        command = [
            sys.executable, "-u", "-c",
            f"from mflux.models.flux2.cli.{module} import main; main()",
            "--model", MODEL, "--prompt-file", str(prompt_path),
            "--width", str(params["width"]), "--height", str(params["height"]),
            "--seed", str(params["seed"]), "--steps", "4", "-q", "4", "--low-ram",
            "--no-exif", "--output", str(png_path),
        ]
        if editing:
            command.extend(["--image-paths", str(self.directory / f"{params['parent_job_id']}.jpg")])
        print(f"[INFO] FLUX job {job_id}: loading cached model and generating image; progress follows.", flush=True)
        self.run_worker(command, log_path)
        if not png_path.is_file():
            raise RuntimeError("MFLUX worker finished without producing an image.")
        from PIL import Image
        with Image.open(png_path) as image:
            image.convert("RGB").save(jpg_path, "JPEG", quality=95)
        png_path.unlink()
        return jpg_path

    def run_job(self, job_id, params):
        started = time.monotonic()
        self.update(job_id, status="running")
        try:
            self.generate(job_id, params)
            result = {"status": "completed", "image_url": f"/images/{job_id}.jpg"}
        except Exception as exc:
            result = {"status": "failed", "error": str(exc)}
        with self.lock:
            self.jobs[job_id].update(result, elapsed_seconds=round(time.monotonic() - started, 2))
            if result["status"] == "completed":
                self.model_cache_ready = True
                temporary = self.directory / f"{job_id}.json.tmp"
                try:
                    temporary.write_text(json.dumps(self.jobs[job_id], ensure_ascii=False), encoding="utf-8")
                    temporary.replace(self.directory / f"{job_id}.json")
                except OSError as exc:
                    self.jobs[job_id].update(status="failed", error=f"Unable to save image turn metadata: {exc}")
            self.busy.release()

    def stop(self):
        with self.lock:
            self.stopping = True
            process = self.process
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


class FluxHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def write_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def authorized(self):
        if secrets.compare_digest(self.headers.get("Authorization", ""), f"Bearer {self.server.api_key}"):
            return True
        self.write_json({"ok": False, "error": "Invalid FLUX API key."}, 401)
        return False

    def do_GET(self):
        path = urlparse(self.path).path
        if not self.authorized():
            return
        if path == "/health":
            self.write_json({"ok": True, "model": MODEL, "busy": self.server.engine.busy.locked(),
                             "gpu": self.server.engine.gpu_health(),
                             "supports_image_editing": True,
                             "model_cache_prepared": self.server.model_cache_prepared or self.server.engine.model_cache_ready,
                             "note": "Weights load in a worker for each generation."})
            return
        match = re.fullmatch(rf"/api/jobs/({JOB_ID})", path)
        if match:
            try:
                self.write_json({"ok": True, "job": self.server.engine.status(match[1])})
            except FileNotFoundError as exc:
                self.write_json({"ok": False, "error": str(exc)}, 404)
            return
        match = re.fullmatch(rf"/images/({JOB_ID})\.jpg", path)
        if match:
            image = self.server.engine.directory / f"{match[1]}.jpg"
            if image.is_file():
                body = image.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Disposition", f'inline; filename="flux-{match[1]}.jpg"')
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
        self.write_json({"ok": False, "error": "Not found."}, 404)

    def do_POST(self):
        if not self.authorized():
            return
        if self.path != "/api/jobs":
            self.write_json({"ok": False, "error": "Not found."}, 404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 32768:
                raise ValueError("Request must contain at most 32 KiB of JSON.")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("JSON object required.")
            self.write_json({"ok": True, "job": self.server.engine.submit(data)}, 202)
        except BlockingIOError as exc:
            self.write_json({"ok": False, "error": str(exc)}, 409)
        except (ValueError, TypeError) as exc:
            self.write_json({"ok": False, "error": str(exc)}, 400)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--history", action="store_true", help="Show up to 500 saved launcher and server commands.")
    if sys.argv[1:] == ["--history"]:
        show_history()
        return 0
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=26010)
    parser.add_argument("--key-file", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--skip-model-prepare", action="store_true",
                        help="Defer cache download/validation until the first generation request.")
    args = parser.parse_args()
    if args.history:
        parser.error("use --history by itself")
    record(getattr(sys, "orig_argv", [sys.executable, *sys.argv]))
    args.key_file.parent.mkdir(parents=True, exist_ok=True)
    if not args.key_file.exists():
        fd = os.open(args.key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as key_file:
            key_file.write(secrets.token_urlsafe(32) + "\n")
    key = args.key_file.read_text().strip()
    if len(key) < 5:
        parser.error("FLUX API key must contain at least 5 characters.")
    engine = FluxEngine(args.output_dir.resolve())
    server = ThreadingHTTPServer((args.host, args.port), FluxHandler)
    server.engine, server.api_key = engine, key
    server.model_cache_prepared = False
    serving = threading.Event()
    def stop(*_args):
        engine.stop()
        if serving.is_set():
            threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        if not args.skip_model_prepare:
            engine.prepare()
            server.model_cache_prepared = True
        serving.set()
        if engine.stopping:
            return 0
        print(f"[INFO] FLUX API ready: {args.host}:{args.port}; model cache prepared: {server.model_cache_prepared}.", flush=True)
        print(f"[INFO] Router API key file: {args.key_file} (copy its contents into image generation settings).", flush=True)
        server.serve_forever()
    except RuntimeError as exc:
        if not engine.stopping:
            print(f"[ERROR] {exc}", file=sys.stderr, flush=True)
            return 1
    finally:
        engine.stop()
        server.server_close()


if __name__ == "__main__":
    sys.exit(main())
