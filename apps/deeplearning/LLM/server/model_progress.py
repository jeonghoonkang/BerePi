#!/usr/bin/env python3
"""Readable model download status; Ollama NDJSON and Hugging Face snapshots."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


def size(value):
    value = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.1f} {unit}"
        value /= 1024


class Display:
    def __init__(self, stream=None):
        self.stream = stream or sys.stderr
        self.tty = self.stream.isatty() and os.getenv("TERM") != "dumb"
        self.color = self.tty and "NO_COLOR" not in os.environ
        self.live = False
        self.last_key = None
        self.last_at = 0.0
        self.samples = {}

    def stage(self, label, message):
        if self.live:
            self.stream.write("\n")
            self.live = False
        heading = f"[{label:^10}]"
        if self.color:
            color = "31" if label == "ERROR" else "32" if label in ("READY", "CACHED") else "36"
            heading = f"\033[{color}m{heading}\033[0m"
        print(f"{heading} {message}", file=self.stream, flush=True)

    def event(self, event):
        if event.get("error"):
            raise RuntimeError(str(event["error"]))
        status = str(event.get("status") or "Checking model...")
        total = max(0, int(event.get("total") or 0))
        done = min(total, max(0, int(event.get("completed") or 0)))
        digest = str(event.get("digest") or status)
        now = time.monotonic()
        if total:
            initial, at = self.samples.setdefault(digest, (done, now))
            speed = max(0, done - initial) / max(now - at, 0.001)
            percent = done * 100 / total
            fill = min(24, int(percent * 24 / 100))
            bar = "#" * fill + "-" * (24 - fill)
            remaining = (total - done) / speed if speed > 0 else None
            eta = f"{int(remaining // 60):02d}:{int(remaining % 60):02d}" if remaining is not None else "--:--"
            layer = digest.removeprefix("sha256:")[:12]
            message = f"{layer} [{bar}] {percent:5.1f}%  {size(done)} / {size(total)}  {size(speed)}/s  ETA {eta}"
            # In redirected logs emit snapshots, not terminal escape sequences.
            key = (digest, int(percent // 5))
            if not self.tty and self.last_key == key and now - self.last_at < 1 and done != total:
                return
            if self.tty:
                if self.live and self.last_key and self.last_key[0] != digest:
                    self.stream.write("\n")
                self.stream.write("\r\033[2K[ DOWNLOAD ] " + message)
                self.stream.flush()
                self.live = True
            else:
                self.stage("DOWNLOAD", message)
        else:
            key = (status, None)
            if self.last_key == key:
                return
            self.stage("VERIFY" if "verif" in status.lower() else "STATUS", status)
        self.last_key, self.last_at = key, now


def ollama_url(value):
    url = value if "://" in value else "http://" + value
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Invalid OLLAMA_HOST address.")
    if parsed.hostname == "0.0.0.0":
        url = url.replace("0.0.0.0", "127.0.0.1", 1)
    return url.rstrip("/")


def pull_ollama(model, host, display):
    started = time.monotonic()
    display.stage("MODEL", model)
    display.stage("DOWNLOAD", "Missing local model: fetching manifest and model layers")
    request = urllib.request.Request(
        ollama_url(host) + "/api/pull",
        data=json.dumps({"model": model, "stream": True}).encode(),
        headers={"Content-Type": "application/json"},
    )
    success = False
    try:
        with urllib.request.urlopen(request, timeout=1800) as response:
            for line in response:
                if not line.strip():
                    continue
                event = json.loads(line)
                display.event(event)
                success = event.get("status") == "success"
    except urllib.error.HTTPError as exc:
        detail = exc.read(4096).decode("utf-8", errors="replace")
        try:
            detail = json.loads(detail).get("error", detail)
        except ValueError:
            pass
        raise RuntimeError(f"Ollama HTTP {exc.code}: {detail}") from None
    if not success:
        raise RuntimeError("Model download stream ended before success; server startup stopped.")
    display.stage("READY", f"{model} · download/verification complete · {time.monotonic()-started:.1f}s")


def download_huggingface(model, display):
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "0"
    from huggingface_hub import snapshot_download
    from huggingface_hub.utils import enable_progress_bars
    enable_progress_bars()
    display.stage("MODEL", model)
    display.stage("CHECK", "Resolving Hugging Face snapshot; existing cached files are reused")
    display.stage("DOWNLOAD", "Missing files: native per-file byte progress follows (cached files are skipped)")
    started = time.monotonic()
    path = snapshot_download(repo_id=model)
    display.stage("READY", f"Model snapshot ready · {time.monotonic()-started:.1f}s · {path}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("backend", choices=("ollama", "huggingface"))
    parser.add_argument("--model", required=True)
    parser.add_argument("--host", default=os.getenv("OLLAMA_HOST", "127.0.0.1:11434"))
    args = parser.parse_args()
    display = Display()
    try:
        if args.backend == "ollama":
            pull_ollama(args.model, args.host, display)
        else:
            download_huggingface(args.model, display)
    except KeyboardInterrupt:
        display.stage("ERROR", "Download interrupted")
        return 130
    except Exception as exc:
        display.stage("ERROR", str(exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
