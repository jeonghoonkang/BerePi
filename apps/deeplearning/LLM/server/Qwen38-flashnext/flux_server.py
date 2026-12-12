#!/usr/bin/env python3
"""Small authenticated, asynchronous MFLUX companion for native Mac Ollama."""
from __future__ import annotations

import argparse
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

    def submit(self, data):
        params = generation_parameters(data)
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
                raise FileNotFoundError("Job not found (status resets after service restart).")
            return dict(self.jobs[job_id])

    def update(self, job_id, **values):
        with self.lock:
            self.jobs[job_id].update(values)

    def generate(self, job_id, params):
        prompt_path = self.directory / f"{job_id}.txt"
        png_path = self.directory / f"{job_id}.png"
        jpg_path = self.directory / f"{job_id}.jpg"
        log_path = self.directory / f"{job_id}.log"
        prompt_path.write_text(params["prompt"], encoding="utf-8")
        command = [
            sys.executable, "-c",
            "from mflux.models.flux2.cli.flux2_generate import main; main()",
            "--model", MODEL, "--prompt-file", str(prompt_path),
            "--width", str(params["width"]), "--height", str(params["height"]),
            "--seed", str(params["seed"]), "--steps", "4", "-q", "4", "--low-ram",
            "--no-exif", "--output", str(png_path),
        ]
        with log_path.open("wb") as log:
            with self.lock:
                if self.stopping:
                    raise RuntimeError("Service is stopping.")
                self.process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
                process = self.process
            try:
                code = process.wait(timeout=self.timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise RuntimeError(f"Generation timed out after {self.timeout} seconds.") from None
            finally:
                with self.lock:
                    self.process = None
        if code or not png_path.is_file():
            with log_path.open("rb") as log:
                log.seek(max(0, log_path.stat().st_size - 2000))
                detail = log.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"MFLUX generation failed (exit {code}). {detail}")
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
                             "lazy_loading": True, "note": "Weights load in a worker for each generation."})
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
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=26010)
    parser.add_argument("--key-file", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.key_file.parent.mkdir(parents=True, exist_ok=True)
    if not args.key_file.exists():
        fd = os.open(args.key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as key_file:
            key_file.write(secrets.token_urlsafe(32) + "\n")
    key = args.key_file.read_text().strip()
    if len(key) < 24:
        parser.error("FLUX API key must contain at least 24 characters.")
    engine = FluxEngine(args.output_dir.resolve())
    server = ThreadingHTTPServer((args.host, args.port), FluxHandler)
    server.engine, server.api_key = engine, key
    def stop(*_args):
        engine.stop()
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    print(f"[INFO] FLUX API ready: {args.host}:{args.port}; model downloads on first generation.", flush=True)
    print(f"[INFO] Router API key file: {args.key_file} (copy its contents into image generation settings).", flush=True)
    try:
        server.serve_forever()
    finally:
        engine.stop()
        server.server_close()


if __name__ == "__main__":
    main()
