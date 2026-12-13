"""Server-side FLUX connection settings and authenticated JPEG proxy."""
from __future__ import annotations

import json
import os
import re
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

CONFIG_PATH = Path(os.getenv("LLM_ROUTING_IMAGE_CONFIG", Path(__file__).parent / "image_generation_settings.json"))
JOB_ID = r"[0-9a-f]{32}"
MAX_IMAGE_BYTES = 20 * 1024 * 1024


class ImageGenerationClient:
    def __init__(self, config_path=None):
        self.config_path = Path(config_path or CONFIG_PATH)

    def settings(self):
        if not self.config_path.exists():
            return {"host": "127.0.0.1", "port": 26010, "api_key": ""}
        return json.loads(self.config_path.read_text(encoding="utf-8"))

    def public_settings(self):
        config = self.settings()
        return {"host": config["host"], "port": config["port"],
                "api_key_configured": bool(config.get("api_key")), "model": "flux2-klein-4b"}

    def save(self, payload):
        host = str(payload.get("host") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,252}", host):
            raise ValueError("Enter a host IP or hostname without http://, paths, or port.")
        port = int(payload.get("port") or 26010)
        if not 1 <= port <= 65535:
            raise ValueError("Image server port must be between 1 and 65535.")
        previous = self.settings()
        key = str(payload.get("api_key") or "").strip() or previous.get("api_key", "")
        if not key or len(key) < 5 or "\n" in key or "\r" in key:
            raise ValueError("Copy the FLUX API key from flux_api_key.conf (at least 5 characters).")
        config = {"host": host, "port": port, "api_key": key}
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=self.config_path.parent, prefix=".image-settings-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(config, stream, ensure_ascii=False, indent=2)
            os.replace(temporary, self.config_path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return self.public_settings()

    def request(self, path, payload=None, binary=False, timeout=15):
        config = self.settings()
        if not config.get("api_key"):
            raise ValueError("Save the FLUX server address and API key first.")
        request = urllib.request.Request(
            f"http://{config['host']}:{config['port']}{path}",
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={"Authorization": f"Bearer {config['api_key']}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read(MAX_IMAGE_BYTES + 1 if binary else 65537)
                if len(body) > (MAX_IMAGE_BYTES if binary else 65536):
                    raise RuntimeError("Image server response exceeded the size limit.")
                if binary:
                    if response.headers.get_content_type() != "image/jpeg" or not body.startswith(b"\xff\xd8\xff"):
                        raise RuntimeError("Image server did not return a JPEG image.")
                    return body
                return json.loads(body)
        except urllib.error.HTTPError as exc:
            detail = exc.read(4096).decode("utf-8", errors="replace")
            try:
                detail = json.loads(detail).get("error", detail)
            except ValueError:
                pass
            raise RuntimeError(f"FLUX server HTTP {exc.code}: {detail}") from None

    def health(self, timeout=15):
        return self.request("/health", timeout=timeout)

    def submit(self, payload):
        # Image generation is separate from text routing and its model fallback.
        data = {key: payload[key] for key in ("prompt", "width", "height", "seed", "parent_job_id") if key in payload}
        if data.get("parent_job_id"):
            self.validate_id(data["parent_job_id"])
            if not self.health().get("supports_image_editing"):
                raise ValueError("This FLUX server does not support multi-turn editing. Update and restart FLUX first.")
        return self.request("/api/jobs", data)

    def job(self, job_id):
        self.validate_id(job_id)
        result = self.request(f"/api/jobs/{job_id}")
        if result.get("job", {}).get("status") == "completed":
            result["job"]["image_url"] = f"/api/image-generation/images/{job_id}.jpg"
        return result

    def image(self, job_id):
        self.validate_id(job_id)
        return self.request(f"/images/{job_id}.jpg", binary=True)

    @staticmethod
    def validate_id(job_id):
        if not re.fullmatch(JOB_ID, job_id):
            raise ValueError("Invalid image job ID.")
