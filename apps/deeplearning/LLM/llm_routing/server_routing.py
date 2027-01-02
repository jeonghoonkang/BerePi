#!/usr/bin/env python3
from __future__ import annotations

import argparse
import call_history
import routing_credentials as credentials
import base64
import copy
import datetime as dt
import email.utils
import html
import json
import os
import posixpath
import queue
import re
import secrets
import socket
import sqlite3
import sys
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from cloud_bedrock import BedrockClient
from cloud_gcp import GoogleAIStudioClient
from image_generation import ImageGenerationClient
from connection_status import probe_target, summarize_candidates
from memory_commands import (
    handle_memory_command, with_memory_context, memory_summary_batches, memory_summary_payload, latest_user_text,
)
from memory_management import memory_page, memory_action, memory_photo
from reliable_layer.memory import ExplicitMemoryStore
from reliable_layer import memory_startup, memory_layout, memory_versions, memory_backups
from telegram_bridge import TelegramBridge, atomic_json
from server_restart import RestartManager
from types import SimpleNamespace
from attachment_inputs import prepare_attachments
from service_activity import ServiceActivity, activity_payload, clean
from document_library import DocumentLibrary
from pdf_summary import plan_pdf_summary, summarize_pdf
from concurrent.futures import ThreadPoolExecutor


APP_DIR = Path(__file__).resolve().parent
MEMORY_DB_PATH = Path(os.getenv(
    "LLM_ROUTING_MEMORY_DB", APP_DIR / "reliable_layer" / "data" / "explicit_memory.sqlite3"
))
CONFIG_PATH = Path(os.getenv("LLM_ROUTING_CONFIG", APP_DIR / "llm_targets.json"))
LOG_DIR = Path(os.getenv("LLM_ROUTING_LOG_DIR", APP_DIR / "logs"))
ACCESS_LOG_PATH = Path(os.getenv("LLM_ROUTING_ACCESS_LOG", LOG_DIR / "access.jsonl"))
ADMIN_PASSWORD_PATH = Path(os.getenv("LLM_ROUTING_ADMIN_PASSWORD_FILE", APP_DIR / "admin_password.conf"))
WEBDAV_CONFIG_PATH = Path(os.getenv("LLM_ROUTING_WEBDAV_CONFIG", APP_DIR / "webdav_settings.json"))
PROMPT_TEST_HISTORY_PATH = Path(
    os.getenv("LLM_ROUTING_PROMPT_TEST_HISTORY", APP_DIR / "prompt_test_history.json")
)
PROMPT_TEST_HISTORY_BACKUP_PATH = Path(
    os.getenv(
        "LLM_ROUTING_PROMPT_TEST_HISTORY_BACKUP",
        APP_DIR / "prompt_test_history_backup.txt",
    )
)
HOST = os.getenv("LLM_ROUTING_HOST", "0.0.0.0")
PORT = int(os.getenv("LLM_ROUTING_PORT", "4004"))
PROXY_HOST = os.getenv("LLM_ROUTING_PROXY_HOST", HOST)
DEFAULT_TIMEOUT_SECONDS = int(os.getenv("LLM_ROUTING_TIMEOUT", "180"))
REPEATED_MODEL_TIMEOUT_SECONDS = max(
    1,
    int(os.getenv("LLM_ROUTING_REPEATED_MODEL_TIMEOUT", "100")),
)
PROXY_TIMEOUT_SECONDS = int(os.getenv("LLM_ROUTING_PROXY_TIMEOUT", "180"))
QUEUE_MAX_PER_TARGET = int(os.getenv("LLM_ROUTING_QUEUE_MAX_PER_TARGET", "10"))
FAILOVER_AFTER_ERRORS = max(1, int(os.getenv("LLM_ROUTING_FAILOVER_AFTER_ERRORS", "3")))
STATUS_REFRESH_SECONDS = int(os.getenv("LLM_ROUTING_STATUS_REFRESH_SECONDS", os.getenv("LLM_ROUTING_HEALTH_CHECK_INTERVAL_SECONDS", "10")))
HEALTH_CHECK_INTERVAL_SECONDS = STATUS_REFRESH_SECONDS
MODEL_LIST_CACHE_SECONDS = max(
    1, int(os.getenv("LLM_ROUTING_MODEL_LIST_CACHE_SECONDS", "30"))
)
WEBDAV_DEFAULT_INTERVAL_MINUTES = int(os.getenv("LLM_ROUTING_WEBDAV_INTERVAL_MINUTES", "30"))
WEBDAV_MAX_INTERVAL_MINUTES = 24 * 60
WEBDAV_RETENTION_DAYS = int(os.getenv("LLM_ROUTING_WEBDAV_RETENTION_DAYS", "90"))
SESSION_COOKIE_NAME = "llm_routing_session"
SESSION_TTL_SECONDS = int(os.getenv("LLM_ROUTING_SESSION_TTL_SECONDS", "28800"))
STARTED_AT = time.time()
SERVER_INSTANCE_ID = uuid.uuid4().hex
STATE_LOCK = threading.RLock()
RESTART_MANAGER: RestartManager | None = None
TELEGRAM_BRIDGE: TelegramBridge | None = None
TARGET_CURSOR = 0
CLIENT_STATS: dict[str, dict[str, Any]] = {}
TARGET_RUNTIME: dict[str, dict[str, Any]] = {}
RECENT_ACCESS: list[dict[str, Any]] = []
AUTH_SESSIONS: dict[str, float] = {}
SERVICE_ACTIVITY = ServiceActivity()
TARGET_QUEUES: dict[str, queue.Queue["PromptJob"]] = {}
TARGET_WORKERS: dict[str, threading.Thread] = {}
MODEL_DISPATCH_COUNTS: dict[str, int] = {}
TARGET_MODEL_LIST_CACHE: dict[str, tuple[float, tuple[str, ...]]] = {}
PROXY_SERVERS: dict[str, tuple[ThreadingHTTPServer, threading.Thread, int]] = {}
WEBDAV_REPORT_STATE: dict[str, Any] = {
    "enabled": False,
    "status": "disabled",
    "last_sent_at": "",
    "last_error": "",
    "remote_paths": [],
    "destination_urls": [],
}
MAX_RECENT_ACCESS = 300
OPENAI_COMPATIBLE_API_TYPES = {"openai", "vllm"}
RELAY_HEADER = "X-LLM-Routing-Relay"
HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
}
GPU_METRIC_KEYWORDS = (
    "gpu",
    "cuda",
    "kv_cache",
    "cache_usage",
    "vllm:num_requests_running",
    "vllm:num_requests_waiting",
)
TARGET_HISTORY_LIMIT = 100
PROMPT_TEST_HISTORY_LIMIT = 1000
PROMPT_TEST_HISTORY_TOTAL_LIMIT = 10000
PROMPT_TEST_HISTORY_BACKUP_LIMIT = (
    PROMPT_TEST_HISTORY_TOTAL_LIMIT - PROMPT_TEST_HISTORY_LIMIT
)
PROMPT_TEST_HISTORY_PAGE_SIZE = 25
GCP_TARGET_ID = "google-ai-studio-endpoint"


@dataclass
class LLMTarget:
    id: str
    name: str
    host: str
    port: int
    api_number: int = 0
    proxy_port: int = 0
    model: str = ""
    api_type: str = "ollama"
    gpu_info: str = ""
    gpu_type: str = ""
    selected_gpu: str = ""
    selected_gpu_label: str = ""
    access_id: str = ""
    password: str = ""
    enabled: bool = True
    weight: int = 1
    notes: str = ""

    @property
    def base_url(self) -> str:
        if self.api_type == "bedrock":
            return f"aws-bedrock://{self.host}/{self.model}".rstrip("/")
        if self.api_type == "google_ai_studio":
            return f"google-ai-studio://{self.host}/{self.model}".rstrip("/")
        return f"http://{self.host}:{self.port}".rstrip("/")


@dataclass
class TargetMetrics:
    total_prompts: int = 0
    total_dispatch_attempts: int = 0
    pending_queue: int = 0
    active_requests: int = 0
    total_response_seconds: float = 0.0
    last_response_seconds: float = 0.0
    last_error: str = ""
    consecutive_errors: int = 0
    last_error_at: str = ""
    last_seen_at: str = ""
    last_health_at: float = 0.0
    status: str = "unknown"
    uptime: str = ""
    queue_state: str = "idle"
    last_health_probe_at: float = 0.0
    remote_gpu_info: str = ""
    remote_gpu_type: str = ""
    remote_ifconfig_ips: str = ""
    available_targets: int | None = None
    recent_response_seconds: list[float] = field(default_factory=list)

    @property
    def average_response_seconds(self) -> float:
        if self.total_prompts <= 0:
            return 0.0
        return self.total_response_seconds / self.total_prompts


@dataclass
class PromptJob:
    target: LLMTarget
    payload: dict[str, Any]
    client: str
    enqueued_at: float = field(default_factory=time.time)
    started_at: float = 0.0
    done: threading.Event = field(default_factory=threading.Event)
    result: dict[str, Any] | None = None
    error: Exception | None = None
    history_source: str | None = None
    activity_id: str = field(default_factory=lambda: uuid.uuid4().hex)


class QueueFullError(Exception):
    def __init__(self, message: str, target: LLMTarget | None = None) -> None:
        super().__init__(message)
        self.target = target


class PromptDispatchError(Exception):
    def __init__(self, message: str, dispatch_count: int = 0, target: LLMTarget | None = None) -> None:
        super().__init__(message)
        self.dispatch_count = max(0, int(dispatch_count))
        self.target = target


class BackendAuthenticationError(RuntimeError):
    def __init__(self, status_code: int, detail: str = "") -> None:
        super().__init__(f"Backend authentication failed (HTTP {status_code}).")
        self.status_code = status_code
        self.detail = detail


class AllModelsFailedError(PromptDispatchError):
    def __init__(
        self,
        message: str,
        dispatch_count: int,
        target: LLMTarget,
        failures: list[dict[str, Any]],
        routing_messages: list[str],
    ) -> None:
        super().__init__(message, dispatch_count, target)
        self.response_fields = {
            "all_models_failed": True,
            "execution_stopped": True,
            "last_model": target.model,
            "model_failures": failures,
            "routing_messages": routing_messages,
            **dispatch_target_fields(target),
            **dispatch_info_fields(target),
        }


def dispatch_count_fields(count: int) -> dict[str, int]:
    normalized = max(0, int(count))
    return {
        "llm_dispatch_count": normalized,
        "prompt_forward_count": normalized,
    }


def dispatch_target_fields(target: LLMTarget | None) -> dict[str, Any]:
    if target is None:
        return {
            "llm_dispatch_model_number": None,
            "llm_dispatch_target": None,
        }
    configured_targets = load_targets()
    configured_target = next(
        (item for item in configured_targets if item.id == target.id),
        None,
    )
    number = target.api_number or (
        (configured_target.api_number or None) if configured_target else None
    )
    if number is None:
        enabled_targets = [item for item in configured_targets if item.enabled]
        number = next(
            (index + 1 for index, item in enumerate(enabled_targets) if item.id == target.id),
            None,
        )
    target_info = {
        "number": number,
        "api_number": number,
        "target_id": target.id,
        "target_name": target.name,
        "target_host": target.host,
        "target_port": target.port,
        "target_url": target.base_url,
        "api_type": target.api_type,
        "model": target.model,
        "selected_gpu": target.selected_gpu,
        "selected_gpu_label": target.selected_gpu_label,
        "selected_gpu_device": selected_gpu_device(target),
    }
    return {
        "llm_dispatch_model_number": number,
        "llm_dispatch_target": target_info,
    }


def dispatch_info_fields(
    target: LLMTarget | None,
    target_fields: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the routing decision included in the first response."""
    selected_fields = target_fields if target_fields is not None else dispatch_target_fields(target)
    return {
        "dispatch_info": {
            "status": "selected" if target is not None else "not_selected",
            "model_number": selected_fields["llm_dispatch_model_number"],
            "target": selected_fields["llm_dispatch_target"],
        }
    }


def sse_event_bytes(event: str, data: dict[str, Any]) -> bytes:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {payload}\n\n".encode("utf-8")


def queue_state_text(active_requests: int, pending_queue: int) -> str:
    if active_requests > 0:
        return "active"
    if pending_queue > 0:
        return "pending"
    return "idle"


def now_text() -> str:
    return dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


def seconds_to_uptime(seconds: float) -> str:
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    return f"{days}D {hours}H {minutes}M"


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def save_json(path: Path, data: Any) -> None:
    if path == CONFIG_PATH:
        credentials.save(path, json.dumps(data, ensure_ascii=False, indent=2))
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def bool_value(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "y", "on", "enabled"}:
            return True
        if normalized in {"0", "false", "no", "n", "off", "disabled"}:
            return False
    return bool(value)


def ensure_admin_password() -> None:
    if os.getenv("LLM_ROUTING_ADMIN_PASSWORD"):
        return
    if ADMIN_PASSWORD_PATH.exists():
        return
    ADMIN_PASSWORD_PATH.write_text("change-me-now\n", encoding="utf-8")
    try:
        os.chmod(ADMIN_PASSWORD_PATH, 0o600)
    except OSError:
        pass


def parse_admin_passwords(value: str) -> list[str]:
    return [line.strip() for line in value.splitlines() if line.strip()]


def admin_passwords() -> list[str]:
    value = os.getenv("LLM_ROUTING_ADMIN_PASSWORD", "").strip()
    if value:
        return parse_admin_passwords(value)
    ensure_admin_password()
    try:
        passwords = parse_admin_passwords(ADMIN_PASSWORD_PATH.read_text(encoding="utf-8"))
    except OSError:
        passwords = []
    return passwords  # An unreadable or empty existing file must not grant default access.


def show_startup_version() -> None:
    print(f"라우터 시작 시각 · {now_text()}", flush=True)
    version = memory_versions.code_version()
    commit = version.get("commit_hash") or "확인 불가"
    date = version.get("committed_at") or "확인 불가"
    print(f"LLM Routing · Python {sys.version.split()[0]} · Git 커밋 {commit} · 커밋 날짜 {date}", flush=True)


def show_startup_password() -> None:
    # Never write credentials to redirected output, including start.sh's server.log.
    if sys.stdout.isatty():
        passwords = admin_passwords()
        if passwords and passwords[0].startswith(credentials.PREFIX):
            print("사이트 접속 암호: 웹에서 설정됨 (숨김)", flush=True)
        elif passwords:
            print(f"사이트 접속 암호: {passwords[0]}", flush=True)


def valid_admin_password(supplied: str) -> bool:
    if not supplied:
        return False
    return any(credentials.matches(supplied, password) for password in admin_passwords())


CREDENTIAL_LOCK = threading.RLock()


def relay_path():
    return CONFIG_PATH.with_name("relay_credentials.json")


def relay_authenticated(handler, payload):
    record = credentials.read_relay(relay_path())
    if record is None:
        return prompt_api_authenticated(handler, payload)
    return credentials.accepts(record, handler.headers.get("Authorization", ""))


def login_session(password):
    with CREDENTIAL_LOCK:
        return create_session() if valid_admin_password(password) else None


def change_credentials(payload):
    with CREDENTIAL_LOCK:
        current = payload.get("current_password")
        values = admin_passwords()
        if not values or not credentials.matches(current, values[0]):
            raise ValueError("현재 접속 메인 암호가 올바르지 않습니다.")
        kind = payload.get("kind")
        password = payload.get("new_password")
        if (not isinstance(password, str) or not 12 <= len(password) <= 128
                or not password.isprintable() or password != password.strip()):
            raise ValueError("새 암호는 앞뒤 공백 없이 12~128자로 입력하세요.")
        if password != payload.get("confirm_password"):
            raise ValueError("새 암호와 확인 입력이 다릅니다.")
        if valid_admin_password(password):
            raise ValueError("기존 접속 메인 암호와 다른 암호를 사용하세요.")
        if kind == "admin":
            if os.getenv("LLM_ROUTING_ADMIN_PASSWORD", "").strip():
                raise ValueError("환경변수로 관리 중인 메인 암호는 서버 환경에서 변경하세요.")
            record = credentials.read_relay(relay_path()) or {}
            if credentials.matches(password, str(record.get("verifier") or "")):
                raise ValueError("Multi-connect 암호와 다른 암호를 사용하세요.")
            values[0] = credentials.encode(password)
            credentials.save(ADMIN_PASSWORD_PATH, "\n".join(values))
            with STATE_LOCK:
                AUTH_SESSIONS.clear()
        elif kind == "relay":
            login = payload.get("login")
            login = login.strip() if isinstance(login, str) else ""
            if not login or len(login) > 64 or ":" in login or not login.isprintable():
                raise ValueError("접근 ID는 콜론 없이 1~64자로 입력하세요.")
            credentials.save(relay_path(), json.dumps({"login": login, "verifier": credentials.encode(password)}))
        else:
            raise ValueError("변경할 인증 종류를 선택하세요.")


def create_session() -> str:
    token = secrets.token_urlsafe(32)
    with STATE_LOCK:
        AUTH_SESSIONS[token] = time.time() + SESSION_TTL_SECONDS
    return token


def valid_session(token: str) -> bool:
    if not token:
        return False
    with STATE_LOCK:
        expires_at = AUTH_SESSIONS.get(token, 0)
        if expires_at <= time.time():
            AUTH_SESSIONS.pop(token, None)
            return False
        AUTH_SESSIONS[token] = time.time() + SESSION_TTL_SECONDS
        return True


def prompt_api_password(handler: BaseHTTPRequestHandler, payload: dict[str, Any]) -> str:
    auth = str(handler.headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth.split(" ", 1)[1].strip()
    if auth.lower().startswith("basic "):
        try:
            decoded = base64.b64decode(auth.split(" ", 1)[1].strip()).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            decoded = ""
        if ":" in decoded:
            return decoded.split(":", 1)[1]
    for header_name in ("X-LLM-Routing-Password", "X-API-Key"):
        value = str(handler.headers.get(header_name) or "").strip()
        if value:
            return value
    return str(payload.get("api_password") or payload.get("password") or "").strip()


def prompt_api_authenticated(handler: BaseHTTPRequestHandler, payload: dict[str, Any]) -> bool:
    if valid_session(getattr(handler, "session_token")()):
        return True
    supplied = prompt_api_password(handler, payload)
    return valid_admin_password(supplied)


def load_targets() -> list[LLMTarget]:
    raw = load_json(CONFIG_PATH, {"targets": []})
    targets: list[LLMTarget] = []
    used_api_numbers: set[int] = set()
    next_api_number = 1
    for item in raw.get("targets", []):
        if not isinstance(item, dict):
            continue
        try:
            requested_api_number = int(item.get("api_number") or 0)
            if requested_api_number <= 0 or requested_api_number in used_api_numbers:
                while next_api_number in used_api_numbers:
                    next_api_number += 1
                requested_api_number = next_api_number
            used_api_numbers.add(requested_api_number)
            next_api_number = max(next_api_number, requested_api_number + 1)
            targets.append(
                LLMTarget(
                    id=str(item.get("id") or uuid.uuid4().hex),
                    name=str(item.get("name") or item.get("model") or "LLM"),
                    host=str(item.get("host") or "127.0.0.1"),
                    port=int(item.get("port") or 11434),
                    api_number=requested_api_number,
                    proxy_port=int(item.get("proxy_port") or 0),
                    model=str(item.get("model") or ""),
                    api_type=str(item.get("api_type") or "ollama"),
                    gpu_info=str(item.get("gpu_info") or ""),
                    gpu_type=str(item.get("gpu_type") or ""),
                    selected_gpu=str(item.get("selected_gpu") or ""),
                    selected_gpu_label=str(item.get("selected_gpu_label") or ""),
                    access_id=str(item.get("access_id") or ""),
                    password=str(item.get("password") or ""),
                    enabled=bool_value(item.get("enabled"), True),
                    weight=max(1, int(item.get("weight") or 1)),
                    notes=str(item.get("notes") or ""),
                )
            )
        except (TypeError, ValueError):
            continue
    return targets


def target_identity_key(target: LLMTarget | dict[str, Any]) -> str:
    if isinstance(target, LLMTarget):
        api_type = target.api_type
        host = target.host
        port = target.port
        model = target.model
        selected_gpu = target.selected_gpu
    else:
        api_type = str(target.get("api_type") or "ollama")
        host = str(target.get("host") or "")
        port = str(target.get("port") or "")
        model = str(target.get("model") or "")
        selected_gpu = str(target.get("selected_gpu") or "")
    return "|".join(
        [
            api_type.strip().lower(),
            host.strip().lower(),
            str(port).strip(),
            model.strip().lower(),
            selected_gpu.strip().lower(),
        ]
    )


def target_history_item(target: LLMTarget) -> dict[str, Any]:
    item = dict(target.__dict__)
    item.pop("id", None)
    item["history_key"] = target_identity_key(target)
    item["saved_at"] = now_text()
    return item


MASKED_SECRET = "********"


def mask_secrets_for_api(value: Any) -> Any:
    """Return an API-safe copy with password fields masked recursively."""
    if isinstance(value, dict):
        return {
            key: (
                MASKED_SECRET
                if key.lower() == "password" and field_value
                else ""
                if key.lower() == "password"
                else mask_secrets_for_api(field_value)
            )
            for key, field_value in value.items()
        }
    if isinstance(value, list):
        return [mask_secrets_for_api(item) for item in value]
    if isinstance(value, tuple):
        return tuple(mask_secrets_for_api(item) for item in value)
    return value


def load_target_history() -> list[dict[str, Any]]:
    raw = load_json(CONFIG_PATH, {"targets": [], "target_history": []})
    history = raw.get("target_history", [])
    if not isinstance(history, list):
        return []
    return [item for item in history if isinstance(item, dict)]


def normalize_prompt_test_history_message(item: Any) -> dict[str, str] | None:
    if not isinstance(item, dict):
        return None
    role = str(item.get("role") or "").strip().lower()
    if role not in {"system", "user", "assistant"}:
        return None
    content = str(item.get("content") or "")
    normalized = {
        "role": role,
        "content": content,
        "saved_at": str(item.get("saved_at") or now_text()),
    }
    for key in ("target_id", "target_name", "model"):
        value = str(item.get(key) or "").strip()
        if value:
            normalized[key] = value
    return normalized


def load_prompt_test_history() -> list[dict[str, str]]:
    raw = load_json(PROMPT_TEST_HISTORY_PATH, {"messages": []})
    source = raw.get("messages", []) if isinstance(raw, dict) else []
    if not isinstance(source, list):
        return []
    messages = [normalize_prompt_test_history_message(item) for item in source]
    return [item for item in messages if item is not None][
        -PROMPT_TEST_HISTORY_LIMIT:
    ]


def load_prompt_test_history_backup() -> list[dict[str, str]]:
    if not PROMPT_TEST_HISTORY_BACKUP_PATH.exists():
        return []
    try:
        lines = PROMPT_TEST_HISTORY_BACKUP_PATH.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    messages: list[dict[str, str]] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            item = normalize_prompt_test_history_message(json.loads(line))
        except json.JSONDecodeError:
            continue
        if item is not None:
            messages.append(item)
    return messages[-PROMPT_TEST_HISTORY_BACKUP_LIMIT:]


def save_prompt_test_history_backup(messages: list[dict[str, str]]) -> None:
    PROMPT_TEST_HISTORY_BACKUP_PATH.parent.mkdir(parents=True, exist_ok=True)
    retained = messages[-PROMPT_TEST_HISTORY_BACKUP_LIMIT:]
    text = "".join(
        json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n"
        for item in retained
    )
    PROMPT_TEST_HISTORY_BACKUP_PATH.write_text(text, encoding="utf-8")


def prompt_test_history_payload() -> dict[str, Any]:
    with STATE_LOCK:
        messages = load_prompt_test_history()
        backup_count = len(load_prompt_test_history_backup())
    return {
        "ok": True,
        "messages": messages,
        "current_count": len(messages),
        "current_limit": PROMPT_TEST_HISTORY_LIMIT,
        "backup_count": backup_count,
        "backup_limit": PROMPT_TEST_HISTORY_BACKUP_LIMIT,
        "total_count": len(messages) + backup_count,
        "total_limit": PROMPT_TEST_HISTORY_TOTAL_LIMIT,
        "current_path": str(PROMPT_TEST_HISTORY_PATH),
        "backup_path": str(PROMPT_TEST_HISTORY_BACKUP_PATH),
    }


def prompt_test_history_page_payload(page: int) -> dict[str, Any]:
    with STATE_LOCK:
        backup = load_prompt_test_history_backup()
        current = load_prompt_test_history()
    messages = list(reversed(backup + current))
    total_count = len(messages)
    total_pages = max(
        1,
        (total_count + PROMPT_TEST_HISTORY_PAGE_SIZE - 1)
        // PROMPT_TEST_HISTORY_PAGE_SIZE,
    )
    normalized_page = min(max(1, int(page)), total_pages)
    offset = (normalized_page - 1) * PROMPT_TEST_HISTORY_PAGE_SIZE
    items = []
    for index, message in enumerate(
        messages[offset : offset + PROMPT_TEST_HISTORY_PAGE_SIZE],
        start=offset,
    ):
        items.append({"number": total_count - index, **message})
    return {
        "ok": True,
        "items": items,
        "page": normalized_page,
        "page_size": PROMPT_TEST_HISTORY_PAGE_SIZE,
        "total_pages": total_pages,
        "total_count": total_count,
        "current_count": len(current),
        "backup_count": len(backup),
        "current_path": str(PROMPT_TEST_HISTORY_PATH),
        "backup_path": str(PROMPT_TEST_HISTORY_BACKUP_PATH),
    }


def append_prompt_test_history(payload: dict[str, Any]) -> dict[str, Any]:
    source = payload.get("messages")
    if not isinstance(source, list):
        raise ValueError("messages must be a list.")
    additions = [normalize_prompt_test_history_message(item) for item in source]
    additions = [item for item in additions if item is not None]
    if not additions:
        raise ValueError("At least one valid history message is required.")
    with STATE_LOCK:
        current = load_prompt_test_history()
        combined = current + additions
        overflow = combined[:-PROMPT_TEST_HISTORY_LIMIT]
        current = combined[-PROMPT_TEST_HISTORY_LIMIT:]
        backup = (load_prompt_test_history_backup() + overflow)[
            -PROMPT_TEST_HISTORY_BACKUP_LIMIT:
        ]
        # Persist the overflow first so a backup write failure cannot discard
        # messages that are about to leave the active history.
        save_prompt_test_history_backup(backup)
        save_json(PROMPT_TEST_HISTORY_PATH, {"messages": current})
    return prompt_test_history_payload()


def clear_prompt_test_history() -> dict[str, Any]:
    with STATE_LOCK:
        save_json(PROMPT_TEST_HISTORY_PATH, {"messages": []})
        save_prompt_test_history_backup([])
    return prompt_test_history_payload()


def duplicate_target_ids(targets: list[LLMTarget]) -> set[str]:
    ids_by_key: dict[str, list[str]] = {}
    for target in targets:
        key = target_identity_key(target)
        ids_by_key.setdefault(key, []).append(target.id)
    return {target_id for ids in ids_by_key.values() if len(ids) > 1 for target_id in ids}


def save_targets(targets: list[LLMTarget]) -> None:
    raw = load_json(CONFIG_PATH, {"targets": [], "target_history": []})
    history = raw.get("target_history", [])
    if not isinstance(history, list):
        history = []
    save_json(CONFIG_PATH, {"targets": [target.__dict__ for target in targets], "target_history": history})


def persist_assigned_api_numbers() -> None:
    """Write automatically assigned legacy target numbers once so they remain stable."""
    raw = load_json(CONFIG_PATH, {"targets": []})
    raw_targets = [item for item in raw.get("targets", []) if isinstance(item, dict)]
    targets = load_targets()
    stored_numbers: list[int] = []
    for item in raw_targets:
        try:
            stored_numbers.append(int(item.get("api_number") or 0))
        except (TypeError, ValueError):
            stored_numbers.append(0)
    assigned_numbers = [target.api_number for target in targets]
    if stored_numbers != assigned_numbers:
        save_targets(targets)


def remember_target_history(target: LLMTarget) -> None:
    raw = load_json(CONFIG_PATH, {"targets": [], "target_history": []})
    targets_raw = raw.get("targets", [])
    if not isinstance(targets_raw, list):
        targets_raw = []
    history = raw.get("target_history", [])
    if not isinstance(history, list):
        history = []
    new_item = target_history_item(target)
    history = [
        item
        for item in history
        if isinstance(item, dict) and target_identity_key(item) != new_item["history_key"]
    ]
    history.insert(0, new_item)
    save_json(CONFIG_PATH, {"targets": targets_raw, "target_history": history[:TARGET_HISTORY_LIMIT]})


def ensure_default_config() -> None:
    if CONFIG_PATH.exists():
        return
    save_targets(
        [
            LLMTarget(
                id=uuid.uuid4().hex,
                name="Local Ollama",
                host="127.0.0.1",
                port=11434,
                proxy_port=0,
                model="llama3.1",
                api_type="ollama",
                gpu_info="local GPU",
                gpu_type="auto",
                enabled=False,
                notes="Enable and edit this target from the web UI.",
            )
        ]
    )


def metric_for(target_id: str) -> TargetMetrics:
    raw = TARGET_RUNTIME.setdefault(target_id, TargetMetrics().__dict__)
    metric = TargetMetrics(**{key: raw.get(key, getattr(TargetMetrics(), key)) for key in TargetMetrics().__dict__})
    TARGET_RUNTIME[target_id] = metric.__dict__
    return metric


def store_metric(target_id: str, metric: TargetMetrics) -> None:
    TARGET_RUNTIME[target_id] = metric.__dict__


def target_auth_headers(target: LLMTarget) -> dict[str, str]:
    if target.api_type == "llm_routing":
        if not target.password:
            raise ValueError("원격 LLM Routing의 전용 암호 또는 기존 접속 메인 암호를 PASS에 입력하세요.")
        if target.access_id or not target.password.isascii():
            pair = base64.b64encode(f"{target.access_id}:{target.password}".encode()).decode("ascii")
            return {"Authorization": f"Basic {pair}", RELAY_HEADER: "1"}
        return {"Authorization": f"Bearer {target.password}", RELAY_HEADER: "1"}
    if target.api_type in OPENAI_COMPATIBLE_API_TYPES:
        token = target.password or target.access_id
        return {"Authorization": f"Bearer {token}"} if token else {}
    if target.access_id:
        token = base64.b64encode(f"{target.access_id}:{target.password}".encode("utf-8")).decode("ascii")
        return {"Authorization": f"Basic {token}"}
    return {}


def request_json(
    url: str,
    payload: dict[str, Any] | None = None,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request_headers = {"Accept": "application/json"}
    request_headers.update(headers or {})
    if payload is not None:
        request_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=request_headers, method="GET" if payload is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace").strip()
        detail = body[:500] if body else exc.reason
        if exc.code in {HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN}:
            raise BackendAuthenticationError(exc.code, str(detail)) from exc
        raise RuntimeError(f"HTTP {exc.code} from backend: {detail}") from exc
    if not body.strip():
        return {}
    return json.loads(body)


def request_text(url: str, timeout: int = 5, headers: dict[str, str] | None = None) -> tuple[int, str, str]:
    request_headers = {"Accept": "application/json, text/plain, */*"}
    request_headers.update(headers or {})
    req = urllib.request.Request(url, headers=request_headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as response:
        body = response.read().decode("utf-8", errors="replace")
        return response.status, response.headers.get("Content-Type", ""), body


def target_by_id(target_id: str) -> LLMTarget | None:
    for target in load_targets():
        if target.id == target_id:
            return target
    return None


def target_by_api_number(api_number: int) -> LLMTarget | None:
    for target in load_targets():
        if target.api_number == api_number:
            return target
    return None


def proxy_request(
    target: LLMTarget,
    method: str,
    path: str,
    body: bytes | None,
    incoming_headers: dict[str, str],
) -> tuple[int, dict[str, str], bytes]:
    url = f"{target.base_url}{path}"
    headers: dict[str, str] = {}
    for key, value in incoming_headers.items():
        lowered = key.lower()
        if lowered in HOP_BY_HOP_HEADERS or lowered in {"host", "content-length"}:
            continue
        headers[key] = value
    headers.update(target_auth_headers(target))
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=PROXY_TIMEOUT_SECONDS) as response:
            response_body = response.read()
            response_headers = {
                key: value
                for key, value in response.headers.items()
                if key.lower() not in HOP_BY_HOP_HEADERS and key.lower() != "content-length"
            }
            return response.status, response_headers, response_body
    except urllib.error.HTTPError as exc:
        response_body = exc.read()
        response_headers = {
            key: value
            for key, value in exc.headers.items()
            if key.lower() not in HOP_BY_HOP_HEADERS and key.lower() != "content-length"
        }
        return exc.code, response_headers, response_body


def proxy_handler_for(target_id: str) -> type[BaseHTTPRequestHandler]:
    class OllamaProxyHandler(BaseHTTPRequestHandler):
        server_version = "LLMRoutingOllamaProxy/0.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def send_proxy_response(self, status: int, headers: dict[str, str], body: bytes) -> None:
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, HEAD, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-LLM-Routing-Password, X-API-Key")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def proxy_any(self) -> None:
            target = target_by_id(target_id)
            if target is None or not target.enabled:
                self.send_proxy_response(HTTPStatus.NOT_FOUND, {"Content-Type": "application/json; charset=utf-8"}, b'{"error":"target not found"}')
                return
            if target.api_type != "ollama":
                self.send_proxy_response(HTTPStatus.BAD_REQUEST, {"Content-Type": "application/json; charset=utf-8"}, b'{"error":"proxy_port is only supported for ollama targets"}')
                return
            length = int(self.headers.get("Content-Length", "0") or "0")
            body = self.rfile.read(length) if length > 0 else None
            try:
                try:
                    status, headers, response_body = proxy_request(target, self.command, self.path, body, dict(self.headers.items()))
                except Exception as exc:
                    call_history.proxy(LOG_DIR / "calls.sqlite3", target, self.path, body, b"", exc)
                    raise
                call_history.proxy(LOG_DIR / "calls.sqlite3", target, self.path, body, response_body,
                                   f"HTTP {status}" if status >= 400 else None)
                record_access(
                    {
                        "client": self.client_address[0] if self.client_address else "unknown",
                        "status": "proxy",
                        "method": self.command,
                        "path": self.path,
                        "proxy_port": target.proxy_port,
                        **access_target_fields(target),
                    }
                )
                self.send_proxy_response(status, headers, response_body)
            except Exception as exc:  # noqa: BLE001
                payload = json.dumps({"ok": False, "error": f"Proxy request failed: {exc}"}, ensure_ascii=False).encode("utf-8")
                self.send_proxy_response(HTTPStatus.BAD_GATEWAY, {"Content-Type": "application/json; charset=utf-8"}, payload)

        def do_GET(self) -> None:
            self.proxy_any()

        def do_POST(self) -> None:
            self.proxy_any()

        def do_PUT(self) -> None:
            self.proxy_any()

        def do_DELETE(self) -> None:
            self.proxy_any()

        def do_HEAD(self) -> None:
            self.proxy_any()

        def do_OPTIONS(self) -> None:
            self.send_proxy_response(HTTPStatus.NO_CONTENT, {}, b"")

    return OllamaProxyHandler


def sync_ollama_proxy_servers() -> None:
    targets = load_targets()
    desired = {
        target.id: target
        for target in targets
        if target.enabled and target.api_type == "ollama" and target.proxy_port > 0
    }
    to_stop: list[ThreadingHTTPServer] = []
    with STATE_LOCK:
        for target_id, (server, thread, port) in list(PROXY_SERVERS.items()):
            target = desired.get(target_id)
            if target is None or target.proxy_port != port or not thread.is_alive():
                to_stop.append(server)
                PROXY_SERVERS.pop(target_id, None)
        for target_id, target in desired.items():
            if target_id in PROXY_SERVERS:
                continue
            try:
                server = ThreadingHTTPServer((PROXY_HOST, target.proxy_port), proxy_handler_for(target_id))
            except OSError as exc:
                print(f"Ollama proxy for {target.name} failed on {PROXY_HOST}:{target.proxy_port}: {exc}", flush=True)
                continue
            thread = threading.Thread(
                target=server.serve_forever,
                daemon=True,
                name=f"llm-routing-ollama-proxy-{target_id}",
            )
            PROXY_SERVERS[target_id] = (server, thread, target.proxy_port)
            thread.start()
            print(
                f"Ollama proxy for {target.name} listening on http://{PROXY_HOST}:{target.proxy_port} -> {target.base_url}",
                flush=True,
            )
    for server in to_stop:
        server.shutdown()
        server.server_close()


def interesting_metric_lines(metrics_text: str) -> list[str]:
    lines: list[str] = []
    for line in metrics_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lowered = stripped.lower()
        if any(keyword in lowered for keyword in GPU_METRIC_KEYWORDS):
            lines.append(stripped)
    return lines[:80]


def metric_number(metrics_text: str, metric_name: str) -> float | None:
    pattern = re.compile(rf"^{re.escape(metric_name)}(?:\{{[^}}]*\}})?\s+([-+]?\d+(?:\.\d+)?)$")
    for line in metrics_text.splitlines():
        match = pattern.match(line.strip())
        if match:
            return float(match.group(1))
    return None


def probe_openai_compatible_target(target: LLMTarget) -> dict[str, Any]:
    probes: dict[str, Any] = {}
    summary: list[str] = [f"Origin: {target.base_url}"]
    headers = target_auth_headers(target)
    metrics_body = ""

    for path in ("/health", "/v1/models", "/metrics"):
        url = f"{target.base_url}{path}"
        try:
            status, content_type, body = request_text(url, timeout=5, headers=headers)
            probes[path] = {
                "ok": 200 <= status < 300,
                "status": status,
                "content_type": content_type,
                "body_preview": body[:4000],
            }
            if path == "/metrics":
                metrics_body = body
        except urllib.error.HTTPError as exc:
            probes[path] = {"ok": False, "status": exc.code, "error": exc.read().decode("utf-8", errors="replace")[:1000]}
        except (OSError, urllib.error.URLError, TimeoutError) as exc:
            probes[path] = {"ok": False, "error": str(exc)}

    health = probes.get("/health", {})
    if health.get("ok"):
        summary.append("Health: reachable")
    else:
        summary.append(f"Health: unavailable ({health.get('status') or health.get('error')})")

    model_ids: list[str] = []
    models = probes.get("/v1/models", {})
    if models.get("ok"):
        try:
            model_data = json.loads(str(models.get("body_preview") or "{}"))
            model_ids = [str(item.get("id")) for item in model_data.get("data", []) if isinstance(item, dict) and item.get("id")]
            if model_ids:
                summary.append("Models: " + ", ".join(model_ids[:4]))
            else:
                summary.append("Models: reachable")
        except (TypeError, json.JSONDecodeError):
            summary.append("Models: reachable")

    metric_lines = interesting_metric_lines(metrics_body)
    running = metric_number(metrics_body, "vllm:num_requests_running")
    waiting = metric_number(metrics_body, "vllm:num_requests_waiting")
    if metric_lines:
        summary.append(f"GPU/vLLM metrics: {len(metric_lines)} relevant lines found")
    elif probes.get("/metrics", {}).get("ok"):
        summary.append("GPU/vLLM metrics: /metrics reachable, no GPU-specific lines in preview")
    else:
        metrics = probes.get("/metrics", {})
        summary.append(f"GPU/vLLM metrics: unavailable ({metrics.get('status') or metrics.get('error')})")

    return {
        "ok": bool(health.get("ok") or models.get("ok")),
        "summary": "\n".join(summary),
        "model_ids": model_ids,
        "gpu_metric_lines": metric_lines,
        "num_requests_running": running,
        "num_requests_waiting": waiting,
        "probes": probes,
    }


def relay_status() -> dict[str, Any]:
    """Only advertise direct backends. Never probe another router from a relay probe."""
    targets = [t for t in load_targets() if t.enabled and t.api_type != "llm_routing"]

    def ready(t):
        metric = metric_for(t.id)
        if metric.available_targets is None or time.time() - metric.last_health_at >= HEALTH_CHECK_INTERVAL_SECONDS:
            refresh_target_availability(t)
        return bool(metric_for(t.id).available_targets) and not target_failover_open(t)

    with ThreadPoolExecutor(max_workers=8) as pool:
        available = [t for t, ok in zip(targets, pool.map(ready, targets)) if ok]
    return {"service": "llm-routing", "instance_id": SERVER_INSTANCE_ID,
            "available_targets": len(available), "models": sorted({t.model for t in available if t.model})}


def remote_router_status(target: LLMTarget) -> dict[str, Any]:
    data = request_json(f"{target.base_url}/api/status", timeout=12, headers=target_auth_headers(target))
    if data.get("instance_id") == SERVER_INSTANCE_ID:
        raise ValueError("현재 라우터 자신을 연결 대상으로 사용할 수 없습니다.")
    if (data.get("service") == "llm-routing" and data.get("instance_id")
            and type(data.get("available_targets")) is int and isinstance(data.get("models"), list)):
        return data
    # Older routers return detailed status only with a valid API password.
    # Never accept the public HTTP 200 response as authenticated discovery.
    if not isinstance(data.get("metrics"), dict) or not isinstance(data.get("targets"), list):
        raise ValueError("원격 LLM Routing 주소와 접속 메인 암호를 확인하세요.")
    available = [t for t in data["targets"] if t.get("enabled", True)
                 and t.get("api_type") != "llm_routing"
                 and data["metrics"].get(t.get("id"), {}).get("dispatch_eligible")]
    return {"available_targets": len(available), "models": sorted({t["model"] for t in available if t.get("model")})}


def remote_gpu_inventory(target_id: str) -> dict[str, Any]:
    peer = target_by_id(target_id)
    if not peer or not peer.enabled or peer.api_type != "llm_routing":
        raise ValueError("사용 중인 Multi-connect 라우터를 선택하세요.")
    # Dedicated accounts only receive the filtered inventory. Legacy peers use detailed status.
    headers = target_auth_headers(peer)
    if peer.access_id:
        headers[RELAY_HEADER] = "inventory"
    else:
        headers.pop(RELAY_HEADER)
    try:
        data = request_json(f"{peer.base_url}/api/status", timeout=30, headers=headers)
    except BackendAuthenticationError:
        raise ValueError("원격 라우터의 전용 ID·암호 또는 기존 접속 메인 암호를 확인하세요.") from None
    except (OSError, RuntimeError, ValueError):
        raise RuntimeError("원격 라우터 상태를 조회하지 못했습니다. 주소와 연결을 확인하세요.") from None
    if peer.access_id:
        if (not isinstance(data, dict) or not data.get("inventory")
                or not isinstance(data.get("targets"), list) or data.get("instance_id") == SERVER_INSTANCE_ID):
            raise ValueError("원격 라우터의 전용 계정 지원 여부와 주소를 확인하세요.")
        return {"ok": True, "targets": data["targets"], "router": data.get("router", {})}
    return gpu_inventory_view(data)


def gpu_inventory_view(data, local=False):
    if not isinstance(data, dict) or not isinstance(data.get("metrics"), dict) or not isinstance(data.get("targets"), list):
        raise ValueError("상세 상태를 받을 수 없습니다. 원격 라우터 주소와 접속 메인 암호를 확인하세요.")
    if not local and data.get("instance_id") == SERVER_INSTANCE_ID:
        raise ValueError("현재 라우터 자신을 조회할 수 없습니다.")

    # Whitelist display fields. Never proxy credentials, logs or raw errors.
    rows = []
    for target in data["targets"]:
        if not isinstance(target, dict) or target.get("api_type") == "llm_routing":
            continue
        if not isinstance(target.get("id"), str):
            continue
        metric = data["metrics"].get(target["id"])
        if not isinstance(metric, dict):
            metric = {}
        status = metric.get("status")
        if not target.get("enabled", True):
            status = "disabled"
        elif status == "ok" and metric.get("available_targets") == 0:
            status = "empty"
        elif status not in ("ok", "error"):
            status = "unknown"
        row = {key: target.get(key) for key in ("id", "api_number", "name", "host", "port", "model", "api_type")
               if isinstance(target.get(key), (str, int))}
        gpu = metric.get("selected_gpu_device") or target.get("selected_gpu_label") or target.get("selected_gpu")
        if not gpu or gpu == "auto":
            gpu = metric.get("gpu_info") or target.get("gpu_info") or "자동"
        checked = metric.get("last_health_probe_at")
        for key in ("uptime", "last_seen_at", "queue_state"):
            if isinstance(metric.get(key), str):
                row[key] = metric[key]
        for key in ("total_response_seconds", "last_response_seconds", "total_prompts",
                    "active_requests", "pending_queue"):
            if isinstance(metric.get(key), (float, int)):
                row[key] = metric[key]
        rows.append({**row, "status": status, "gpu": gpu if isinstance(gpu, (str, int)) else "자동",
                     "checked_at": checked if isinstance(checked, (float, int)) and checked > 0 else None})
    router = {key: data[key] for key in ("uptime", "started_at") if isinstance(data.get(key), str)}
    return {"ok": True, "targets": rows, "router": router}


def target_health(target: LLMTarget) -> dict[str, Any]:
    try:
        if target.api_type == "llm_routing":
            data = remote_router_status(target)
            if data["available_targets"] > 0:
                return {"ok": True, "data": data}
            return {"ok": False, "data": data, "error": "원격 라우터에 사용 가능한 모델 서버가 없습니다."}
        if target.api_type == "bedrock":
            client = BedrockClient()
            return {"ok": True, "data": {"available_targets": 1, "models": [{"name": client.model_id}]}}
        if target.api_type in OPENAI_COMPATIBLE_API_TYPES:
            data = probe_openai_compatible_target(target)
            return {"ok": bool(data.get("ok")), "data": data}
        try:
            data = request_json(f"{target.base_url}/api/tags", timeout=5, headers=target_auth_headers(target))
        except RuntimeError as exc:
            if "HTTP 404" not in str(exc):
                raise
            data = request_json(f"{target.base_url}/health", timeout=5, headers=target_auth_headers(target))
        return {"ok": True, "data": data}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def available_targets_from_health(data: dict[str, Any]) -> int | None:
    value = data.get("available_targets")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return max(0, int(value))
    targets = data.get("targets")
    if isinstance(targets, list):
        return sum(
            1
            for item in targets
            if not isinstance(item, dict) or item.get("enabled", True)
        )
    for key in ("model_ids", "models"):
        models = data.get(key)
        if isinstance(models, list):
            return len(models)
    return None


def refresh_target_availability(target: LLMTarget) -> int | None:
    health = target_health(target)
    data = health.get("data") if isinstance(health.get("data"), dict) else {}
    available = available_targets_from_health(data)
    with STATE_LOCK:
        metric = metric_for(target.id)
        metric.last_health_at = time.time()
        metric.last_health_probe_at = metric.last_health_at
        metric.status = "ok" if health.get("ok") else "error"
        metric.last_error = "" if health.get("ok") else str(health.get("error") or "")
        metric.available_targets = available
        store_metric(target.id, metric)
    return available


def target_has_known_availability(target: LLMTarget) -> bool:
    with STATE_LOCK:
        metric = metric_for(target.id)
        available = metric.available_targets
    if available is None or (target.api_type == "llm_routing" and
                             time.time() - metric.last_health_at >= HEALTH_CHECK_INTERVAL_SECONDS):
        available = refresh_target_availability(target)
    return available is not None and available > 0


def parse_model_ids(target: LLMTarget, data: dict[str, Any]) -> list[str]:
    if target.api_type in OPENAI_COMPATIBLE_API_TYPES:
        values = data.get("data", [])
        return sorted({str(item.get("id")) for item in values if isinstance(item, dict) and item.get("id")})
    values = data.get("models", [])
    if values and all(isinstance(item, str) for item in values):
        return sorted({str(item) for item in values if str(item)})
    names = {str(item.get("name")) for item in values if isinstance(item, dict) and item.get("name")}
    names.update(str(item.get("model")) for item in values if isinstance(item, dict) and item.get("model"))
    if data.get("model"):
        names.add(str(data.get("model")))
    if data.get("default_model"):
        names.add(str(data.get("default_model")))
    return sorted(name for name in names if name)


def parse_gpus(data: dict[str, Any]) -> list[dict[str, str]]:
    values = data.get("gpus") if isinstance(data.get("gpus"), list) else []
    gpus: list[dict[str, str]] = []
    for item in values:
        if not isinstance(item, dict):
            continue
        index = item.get("index") if item.get("index") is not None else item.get("id")
        value = str(index if index is not None else "").strip()
        name = str(item.get("name") or value or "GPU").strip()
        label = f"GPU {value}: {name}" if value else name
        memory = item.get("memory_total_mb")
        if isinstance(memory, (int, float)) and memory > 0:
            label = f"{label} ({int(memory)} MB)"
        gpus.append({"value": value, "label": label, "name": name})
    return gpus


def gpu_label_matches_selection(label: str, selected_gpu: str) -> bool:
    if not selected_gpu:
        return False
    match = re.match(r"^\s*GPU\s+([^:\s]+)", str(label or ""), flags=re.IGNORECASE)
    return bool(match and match.group(1) == selected_gpu)


def selected_gpu_label_from_health(target: LLMTarget, data: dict[str, Any]) -> str:
    if not target.selected_gpu:
        return ""
    for gpu in parse_gpus(data):
        if gpu.get("value") == target.selected_gpu:
            return str(gpu.get("label") or "")
    return ""


def fetch_target_models(target: LLMTarget) -> list[str]:
    if target.api_type == "llm_routing":
        data = remote_router_status(target)
        if not data["available_targets"]:
            raise ValueError("원격 라우터에 사용 가능한 모델 서버가 없습니다.")
        return list(dict.fromkeys(["auto", *data["models"]]))
    if target.api_type in OPENAI_COMPATIBLE_API_TYPES:
        data = request_json(f"{target.base_url}/v1/models", timeout=8, headers=target_auth_headers(target))
    else:
        try:
            data = request_json(f"{target.base_url}/api/tags", timeout=8, headers=target_auth_headers(target))
        except RuntimeError as exc:
            if "HTTP 404" not in str(exc):
                raise
            data = request_json(f"{target.base_url}/health", timeout=8, headers=target_auth_headers(target))
    return parse_model_ids(target, data)


def cached_target_models(target: LLMTarget) -> list[str]:
    """Return the target's actual model list without probing on every prompt."""
    now = time.time()
    with STATE_LOCK:
        cached = TARGET_MODEL_LIST_CACHE.get(target.id)
        if cached and now - cached[0] < MODEL_LIST_CACHE_SECONDS:
            return list(cached[1])
    try:
        models = fetch_target_models(target)
    except Exception:
        return []
    if not models:
        return []
    with STATE_LOCK:
        TARGET_MODEL_LIST_CACHE[target.id] = (now, tuple(models))
    return models


def choose_supported_model(
    requested_model: str, configured_model: str, supported_models: list[str],
) -> str:
    """Choose an installed model, preferring the request and its model family."""
    requested = str(requested_model or "").strip()
    configured = str(configured_model or "").strip()
    supported = list(dict.fromkeys(str(model).strip() for model in supported_models if str(model).strip()))
    if not supported:
        return requested or configured
    for candidate in (requested, configured):
        if candidate and candidate in supported:
            return candidate
    family = (requested or configured).split(":", 1)[0].casefold()
    if family:
        family_matches = [
            model for model in supported
            if model.split(":", 1)[0].casefold() == family
        ]
        if family_matches:
            return family_matches[0]
    return supported[0]


def fetch_target_options(target: LLMTarget) -> dict[str, Any]:
    models = fetch_target_models(target)
    if target.api_type == "llm_routing":
        return {"models": models, "gpus": []}
    gpus: list[dict[str, str]] = []
    try:
        health = request_json(f"{target.base_url}/health", timeout=8, headers=target_auth_headers(target))
        gpus = parse_gpus(health)
        if not models:
            models = parse_model_ids(target, health)
    except Exception:
        pass
    return {"models": models, "gpus": gpus}


def target_from_lookup_payload(payload: dict[str, Any]) -> LLMTarget:
    target_id = str(payload.get("target_id") or "").strip()
    if target_id:
        target = next((item for item in load_targets() if item.id == target_id and item.enabled), None)
        if target is None:
            raise ValueError("Selected target does not exist or is disabled.")
        # Use server-side credentials rather than copying secrets into the UI.
        return target
    host = str(payload.get("host") or "").strip()
    if not host:
        raise ValueError("host is required.")
    port = int(payload.get("port") or 0)
    if port <= 0:
        raise ValueError("port is required.")
    return LLMTarget(
        id=str(payload.get("id") or "lookup"),
        name=str(payload.get("name") or "lookup"),
        host=host,
        port=port,
        proxy_port=int(payload.get("proxy_port") or 0),
        model=str(payload.get("model") or ""),
        api_type=str(payload.get("api_type") or "ollama").strip(),
        selected_gpu=str(payload.get("selected_gpu") or "").strip(),
        selected_gpu_label=str(payload.get("selected_gpu_label") or "").strip(),
        access_id=str(payload.get("access_id") or "").strip(),
        password=str(payload.get("password") or ""),
    )


def prompt_text(payload: dict[str, Any]) -> str:
    prompt = str(payload.get("prompt") or "")
    if prompt.strip():
        return prompt
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return ""
    lines: list[str] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "user")
        content = message.get("content")
        if isinstance(content, str):
            lines.append(f"{role}: {content}")
        elif isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    parts.append(str(item.get("text") or ""))
            if parts:
                lines.append(f"{role}: {' '.join(parts)}")
    return "\n".join(lines)


def build_backend_payload(target: LLMTarget, request_payload: dict[str, Any], *, attachments_prepared: bool = False) -> tuple[str, dict[str, Any]]:
    if not attachments_prepared:
        request_payload = prepare_attachments(request_payload)
    prompt = prompt_text(request_payload)
    model = str(request_payload.get("model") or target.model or "")
    if target.api_type == "llm_routing":
        # Local target IDs, credentials, memory owners and routing numbers are
        # meaningful only on this machine. Attachments have already been prepared.
        fields = ("prompt", "messages", "system", "images", "options", "format",
                  "temperature", "top_p", "max_tokens", "think", "timeout", "ocr_reply")
        payload = {key: request_payload[key] for key in fields if key in request_payload}
        if model and model != "auto":
            payload["model"] = model
        payload.update(stream=False, use_memory=False)
        return f"{target.base_url}/api/generate", payload
    if target.api_type in OPENAI_COMPATIBLE_API_TYPES:
        messages = request_payload.get("messages")
        images = request_payload.get("images")
        if isinstance(messages, list) and isinstance(images, list) and images:
            import copy
            messages = copy.deepcopy(messages)
            user = next((message for message in reversed(messages) if message.get("role") == "user"), None)
            if user is None:
                user = {"role": "user", "content": prompt}
                messages.append(user)
            content = user.get("content", "")
            parts = list(content) if isinstance(content, list) else [{"type": "text", "text": str(content)}]
            parts.extend({"type": "image_url", "image_url": {
                "url": str(image) if str(image).startswith("data:image/") else f"data:image/png;base64,{image}"
            }} for image in images if str(image or "").strip())
            user["content"] = parts
        if not isinstance(messages, list):
            images = request_payload.get("images")
            if isinstance(images, list) and images:
                content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
                content.extend(
                    {
                        "type": "image_url",
                        "image_url": {"url": str(image) if str(image).startswith("data:image/") else f"data:image/png;base64,{image}"},
                    }
                    for image in images
                    if str(image or "").strip()
                )
                messages = [{"role": "user", "content": content}]
            else:
                messages = [{"role": "user", "content": prompt}]
        if request_payload.get("system"):
            messages = [{"role": "system", "content": str(request_payload["system"])}, *messages]
        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
        }
        for key in ("temperature", "max_tokens", "top_p"):
            if key in request_payload:
                payload[key] = request_payload[key]
        return f"{target.base_url}/v1/chat/completions", payload

    payload = dict(request_payload)
    if isinstance(payload.get("images"), list):
        payload["images"] = [str(image).split(",", 1)[1] if str(image).startswith("data:image/") and "," in str(image) else image for image in payload["images"]]
    payload["prompt"] = prompt
    messages = request_payload.get("messages")
    if isinstance(messages, list):
        systems = [str(m.get("content") or "") for m in messages
                   if isinstance(m, dict) and m.get("role") == "system"]
        if systems:
            payload["system"] = "\n\n".join([str(payload.get("system") or ""), *systems]).strip()
            payload["prompt"] = prompt_text({"messages": [m for m in messages
                if not isinstance(m, dict) or m.get("role") != "system"]})
    # Ollama's /api/generate endpoint does not consume chat messages.  When a
    # caller supplies messages (for example, the prompt-test history UI),
    # prompt_text() has already converted them to a role-labelled transcript.
    payload.pop("messages", None)
    if model:
        payload["model"] = model
    if target.selected_gpu:
        payload["selected_gpu"] = target.selected_gpu
    payload["stream"] = False
    payload.pop("target_id", None)
    for key in ("api_number", "gpu_number", "target_number", "model_number"):
        payload.pop(key, None)
    payload.pop("client_id", None)
    payload.pop("user_id", None)
    payload.pop("password", None)
    payload.pop("api_password", None)
    # Routing timeouts control this server and are not Ollama generation options.
    payload.pop("timeout", None)
    payload.pop("request_timeout", None)
    payload.pop("use_memory", None)
    return f"{target.base_url}/api/generate", payload


def normalize_backend_response(target: LLMTarget, data: dict[str, Any]) -> dict[str, Any]:
    if target.api_type in OPENAI_COMPATIBLE_API_TYPES:
        content = ""
        choices = data.get("choices")
        if isinstance(choices, list) and choices:
            message = choices[0].get("message") if isinstance(choices[0], dict) else {}
            if isinstance(message, dict):
                content = str(message.get("content") or "")
        return {"response": content, "raw": data}
    return {"response": str(data.get("response") or data.get("message") or ""), "raw": data}


def selected_gpu_device(target: LLMTarget) -> str:
    if target.selected_gpu_label and (not target.selected_gpu or gpu_label_matches_selection(target.selected_gpu_label, target.selected_gpu)):
        return target.selected_gpu_label
    if target.selected_gpu:
        gpu_names = [part.strip() for part in target.gpu_info.split(",") if part.strip()]
        detail = ""
        if target.selected_gpu.isdigit():
            index = int(target.selected_gpu)
            if 0 <= index < len(gpu_names):
                detail = gpu_names[index]
        if not detail:
            detail = " ".join(part for part in (target.gpu_type, target.gpu_info) if part).strip()
        return f"GPU {target.selected_gpu}: {detail}" if detail else f"GPU {target.selected_gpu}"
    detail = " ".join(part for part in (target.gpu_type, target.gpu_info) if part).strip()
    return detail or "auto"


def sync_queue_metric(target_id: str) -> None:
    with STATE_LOCK:
        q = TARGET_QUEUES.get(target_id)
        metric = metric_for(target_id)
        metric.pending_queue = q.qsize() if q else 0
        metric.queue_state = queue_state_text(metric.active_requests, metric.pending_queue)
        store_metric(target_id, metric)


def target_queue(target_id: str) -> queue.Queue[PromptJob]:
    with STATE_LOCK:
        q = TARGET_QUEUES.get(target_id)
        if q is None:
            q = queue.Queue(maxsize=QUEUE_MAX_PER_TARGET)
            TARGET_QUEUES[target_id] = q
        worker = TARGET_WORKERS.get(target_id)
        if worker is None or not worker.is_alive():
            worker = threading.Thread(target=target_worker, args=(target_id, q), daemon=True, name=f"llm-routing-worker-{target_id}")
            TARGET_WORKERS[target_id] = worker
            worker.start()
        return q


def ensure_target_queues(targets: list[LLMTarget]) -> None:
    for target in targets:
        if target.enabled:
            target_queue(target.id)


def scheduler_load(target: LLMTarget) -> tuple[int, int, float]:
    q = TARGET_QUEUES.get(target.id)
    pending = q.qsize() if q else 0
    metric = metric_for(target.id)
    active = metric.active_requests
    # Unfinished jobs include preprocessing after dequeue and before model start.
    load = max(pending + active, q.unfinished_tasks if isinstance(q, queue.Queue) else 0)
    return int(load > 0), load, load / max(1, target.weight)


def target_failover_open(target: LLMTarget) -> bool:
    with STATE_LOCK:
        return metric_for(target.id).consecutive_errors >= FAILOVER_AFTER_ERRORS


def failover_restart_notice(target: LLMTarget) -> str:
    with STATE_LOCK:
        consecutive_errors = metric_for(target.id).consecutive_errors
    if consecutive_errors < FAILOVER_AFTER_ERRORS:
        return ""
    return (
        f" Consecutive errors reached the failover threshold "
        f"(consecutive_errors={consecutive_errors}, threshold={FAILOVER_AFTER_ERRORS}). "
        "Restart the LLM Router to reset the error state."
    )


def available_target_candidates(targets: list[LLMTarget]) -> list[LLMTarget]:
    candidates = []
    for target in targets:
        q = TARGET_QUEUES.get(target.id)
        pending = q.qsize() if q else 0
        if pending < QUEUE_MAX_PER_TARGET:
            candidates.append(target)
    return candidates


def routing_priorities():
    return load_json(CONFIG_PATH.with_suffix(".priorities.json"), {})


def save_routing_priorities(ranks):
    targets = {target.id for target in load_targets()}
    if not isinstance(ranks, dict) or set(ranks) != targets:
        raise ValueError("등록 대상이 변경되었습니다. 순위를 다시 불러오세요.")
    assigned = {key: value for key, value in ranks.items() if value is not None}
    if any(type(value) is not int or not 1 <= value <= 99999 for value in assigned.values()):
        raise ValueError("순위에는 1~99999 사이의 정수를 입력하세요.")
    if len(set(assigned.values())) != len(assigned):
        raise ValueError("같은 순위를 여러 대상에 지정할 수 없습니다.")
    atomic_json(CONFIG_PATH.with_suffix(".priorities.json"), assigned)


def least_loaded_target(targets: list[LLMTarget]) -> LLMTarget:
    global TARGET_CURSOR
    ranks = routing_priorities()
    scored = [(scheduler_load(target), target) for target in targets]
    if ranks:
        scored = [((load, ranks.get(target.id, 100000)), target) for load, target in scored]
    best_score = min(score for score, _ in scored)
    best = [target for score, target in scored if score == best_score]
    target = best[TARGET_CURSOR % len(best)]
    TARGET_CURSOR += 1
    return target


def requested_api_number(payload: dict[str, Any]) -> int | None:
    """Return an explicitly requested GPU API number, accepting legacy-friendly aliases."""
    values = [
        payload.get(key)
        for key in ("api_number", "gpu_number", "target_number", "model_number")
        if payload.get(key) not in (None, "")
    ]
    if not values:
        return None
    try:
        number = int(values[0])
    except (TypeError, ValueError) as exc:
        raise ValueError("api_number must be a positive integer.") from exc
    if number <= 0:
        raise ValueError("api_number must be a positive integer.")
    if any(str(value) != str(values[0]) for value in values[1:]):
        raise ValueError("Conflicting GPU API numbers were supplied.")
    return number


def google_ai_studio_target() -> LLMTarget:
    settings = GoogleAIStudioClient()
    base_url = (
        settings.base_url
        if isinstance(getattr(settings, "base_url", None), str)
        else "https://generativelanguage.googleapis.com"
    )
    parsed = urllib.parse.urlparse(base_url)
    return LLMTarget(
        id=GCP_TARGET_ID,
        name="Google AI Studio",
        host=parsed.hostname or "generativelanguage.googleapis.com",
        port=parsed.port or (443 if parsed.scheme == "https" else 80),
        model=settings.model_id,
        api_type="google_ai_studio",
        gpu_info="GCP managed",
        gpu_type="cloud",
        notes="Google AI Studio target selectable through target_id",
    )


def choose_target(payload: dict[str, Any], *, direct_only: bool = False) -> LLMTarget:
    requested_id = str(payload.get("target_id") or "").strip()
    if not direct_only and requested_id == GCP_TARGET_ID:
        return google_ai_studio_target()
    targets = [target for target in load_targets() if target.enabled
               and not (direct_only and target.api_type == "llm_routing")]
    if not targets:
        raise ValueError("No enabled LLM targets are configured.")
    ensure_target_queues(targets)
    known_targets = [target for target in targets if target_has_known_availability(target)]
    requested_number = requested_api_number(payload)
    if requested_number is not None:
        target = next(
            (item for item in targets if item.api_number == requested_number),
            None,
        )
        if target is None:
            raise ValueError(
                f"Requested api_number is not enabled or does not exist: {requested_number}"
            )
        if target not in known_targets or target_failover_open(target):
            availability = metric_for(target.id).available_targets
            reason = "unknown" if availability is None else str(availability)
            raise ValueError(
                f"Requested GPU API #{requested_number} ({target.name}) is not available "
                f"(available_targets={reason}).{failover_restart_notice(target)}"
            )
        queue_for_target = target_queue(target.id)
        if queue_for_target.qsize() >= QUEUE_MAX_PER_TARGET:
            raise QueueFullError(
                f"Requested GPU API #{requested_number} queue is full. "
                f"max_per_target={QUEUE_MAX_PER_TARGET}",
                target,
            )
        return target
    if requested_id:
        for target in targets:
            if target.id == requested_id:
                if target not in known_targets or target_failover_open(target):
                    alternatives = [
                        item
                        for item in available_target_candidates(known_targets)
                        if item.id != target.id
                        and item.model != target.model
                        and not target_failover_open(item)
                    ]
                    if alternatives:
                        return least_loaded_target(alternatives)
                    availability = metric_for(target.id).available_targets
                    reason = "unknown" if availability is None else str(availability)
                    raise ValueError(
                        f"Requested target {target.name} is not available "
                        f"(available_targets={reason}).{failover_restart_notice(target)} "
                        "No eligible fallback model exists."
                    )
                return target
        raise ValueError(f"Requested target_id is not enabled or does not exist: {requested_id}")

    with STATE_LOCK:
        candidates = available_target_candidates(known_targets)
        if not candidates:
            availability = {
                target.id: metric_for(target.id).available_targets
                for target in targets
            }
            if known_targets:
                raise QueueFullError(f"All target queues are full. max_per_target={QUEUE_MAX_PER_TARGET}")
            raise ValueError(
                "No LLM targets have known positive availability; "
                f"skipping dispatch. available_targets={availability}"
            )
        failed_models = {
            target.model
            for target in targets
            if target.model and target_failover_open(target)
        }
        healthy = [
            target
            for target in candidates
            if not target_failover_open(target) and target.model not in failed_models
        ]
        pool = healthy or candidates
        if direct_only and payload.get("model"):
            pool = [t for t in pool if t.model == payload["model"]] or pool
        return least_loaded_target(pool)


def record_access(event: dict[str, Any]) -> None:
    event = {"time": now_text(), **event}
    with STATE_LOCK:
        RECENT_ACCESS.insert(0, event)
        del RECENT_ACCESS[MAX_RECENT_ACCESS:]
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with ACCESS_LOG_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")


def client_key(handler: BaseHTTPRequestHandler, payload: dict[str, Any]) -> str:
    client_id = str(payload.get("client_id") or payload.get("user_id") or "")
    if client_id:
        return client_id
    return handler.client_address[0] if handler.client_address else "unknown"


def update_client_stats(client: str, response_seconds: float) -> None:
    with STATE_LOCK:
        stats = CLIENT_STATS.setdefault(
            client,
            {"client": client, "prompt_count": 0, "first_seen": time.time(), "last_seen": time.time(), "recent_times": []},
        )
        stats["prompt_count"] += 1
        stats["last_seen"] = time.time()
        recent = stats.setdefault("recent_times", [])
        recent.append(time.time())
        del recent[:-120]
        stats["last_response_seconds"] = response_seconds


def access_target_fields(target: LLMTarget) -> dict[str, Any]:
    return {
        "target": target.name,
        "target_id": target.id,
        "target_host": target.host,
        "target_port": target.port,
        "target_url": target.base_url,
        "api_type": target.api_type,
        "model": target.model,
        "gpu_type": target.gpu_type,
        "gpu_info": target.gpu_info,
        "selected_gpu": target.selected_gpu,
        "selected_gpu_label": target.selected_gpu_label,
        "selected_gpu_device": selected_gpu_device(target),
    }


def target_worker(target_id: str, q: queue.Queue[PromptJob]) -> None:
    while True:
        job = q.get()
        job.started_at = time.time()
        SERVICE_ACTIVITY.start(job.activity_id)
        sync_queue_metric(target_id)
        try:
            job.result = execute_prompt(job.target, job.payload, job.client)
        except Exception as exc:  # noqa: BLE001
            job.error = exc
        finally:
            SERVICE_ACTIVITY.finish(job.activity_id, job.error)
            call_history.record(LOG_DIR / "calls.sqlite3", job.target, job.payload, job.client,
                                job.result, job.error, job.history_source)
            job.done.set()
            q.task_done()
            sync_queue_metric(target_id)


def model_dispatch_key(target: LLMTarget) -> str:
    if target.api_type == "llm_routing":
        return target.id
    return target.model.strip() or target.id


def repeated_model_timeout(target: LLMTarget, requested_timeout: int) -> int:
    with STATE_LOCK:
        already_dispatched = MODEL_DISPATCH_COUNTS.get(model_dispatch_key(target), 0) > 0
    if already_dispatched and target.api_type != "llm_routing":
        return min(requested_timeout, REPEATED_MODEL_TIMEOUT_SECONDS)
    return requested_timeout


def reserve_model_dispatch(target: LLMTarget, requested_timeout: int) -> tuple[int, int]:
    with STATE_LOCK:
        key = model_dispatch_key(target)
        attempt = MODEL_DISPATCH_COUNTS.get(key, 0) + 1
        MODEL_DISPATCH_COUNTS[key] = attempt
        metric = metric_for(target.id)
        metric.total_dispatch_attempts += 1
        store_metric(target.id, metric)
    effective_timeout = (
        min(requested_timeout, REPEATED_MODEL_TIMEOUT_SECONDS)
        if attempt > 1 and target.api_type != "llm_routing"
        else requested_timeout
    )
    return effective_timeout, attempt


def execute_prompt(target: LLMTarget, payload: dict[str, Any], client: str) -> dict[str, Any]:
    execution_observer = getattr(payload, "execution_observer", None)
    payload = prepare_attachments(payload)
    requested_timeout = int(payload.get("timeout") or DEFAULT_TIMEOUT_SECONDS)
    effective_timeout, model_dispatch_attempt = reserve_model_dispatch(
        target,
        requested_timeout,
    )
    if getattr(payload, "pdf_final", False):
        effective_timeout = requested_timeout
    with STATE_LOCK:
        metric = metric_for(target.id)
        metric.active_requests += 1
        metric.queue_state = queue_state_text(metric.active_requests, metric.pending_queue)
        store_metric(target.id, metric)

    def record_model_start(model):
        SERVICE_ACTIVITY.backend(model)
        if execution_observer:
            try:
                execution_observer({'model': model or target.model, 'target_name': target.name,
                    'host': target.host, 'port': target.port, 'gpu': selected_gpu_device(target),
                    'gpu_basis': 'configured' if target.selected_gpu or target.selected_gpu_label else 'server-auto',
                    'started_at': time.time()})
            except Exception:
                pass

    started = time.time()
    requested_model = str(payload.get("model") or target.model or "").strip()
    dispatched_model = target.model
    supported_models: list[str] = []
    try:
        if payload.get("images") and target.api_type in {"bedrock", "google_ai_studio"}:
            raise ValueError("이 클라우드 연결은 이미지 첨부 전달을 지원하지 않습니다. Ollama/OpenAI/vLLM의 비전 모델을 선택하세요.")
        if target.api_type == "bedrock":
            bedrock_payload = dict(payload)
            # The selected route owns the Bedrock model. Ignore a model name
            # left in a legacy Ollama/OpenAI request.
            bedrock_payload["model"] = target.model
            record_model_start(target.model)
            normalized = BedrockClient().converse(bedrock_payload, effective_timeout)
        elif target.api_type == "google_ai_studio":
            gcp_payload = dict(payload)
            gcp_payload["model"] = target.model
            gcp_client = GoogleAIStudioClient()
            record_model_start(target.model)
            normalized = gcp_client.generate(gcp_payload, effective_timeout)
            normalized["base_url"] = gcp_client.base_url
            normalized["endpoint_url"] = gcp_client.endpoint_url
        else:
            # The upstream scheduler owns model selection and may change targets.
            if target.api_type != "llm_routing":
                supported_models = cached_target_models(target)
            dispatched_model = choose_supported_model(
                requested_model, target.model, supported_models
            )
            backend_request = dict(payload)
            if dispatched_model:
                backend_request["model"] = dispatched_model
            url, backend_payload = build_backend_payload(target, backend_request, attachments_prepared=True)
            record_model_start(dispatched_model)
            data = request_json(
                url,
                backend_payload,
                effective_timeout,
                headers=target_auth_headers(target),
            )
            if data.get("error") or data.get("ok") is False:
                raise RuntimeError(str(data.get("error") or "모델 실행 실패"))
            normalized = normalize_backend_response(target, data)
            if target.api_type == "llm_routing":
                dispatched_model = str(data.get("model") or dispatched_model)
                normalized["upstream_target"] = data.get("llm_dispatch_target")
                normalized.update(dispatch_count_fields(int(data.get("llm_dispatch_count") or 1)))
        if normalized.get("error") or normalized.get("ok") is False or not str(normalized.get("response") or "").strip():
            raise RuntimeError(str(normalized.get("error") or "모델이 빈 응답을 반환했습니다."))
        elapsed = time.time() - started
        with STATE_LOCK:
            metric = metric_for(target.id)
            metric.total_prompts += 1
            metric.total_response_seconds += elapsed
            metric.last_response_seconds = elapsed
            metric.last_error = ""
            metric.consecutive_errors = 0
            metric.last_error_at = ""
            metric.last_seen_at = now_text()
            metric.status = "ok"
            metric.active_requests = max(0, metric.active_requests - 1)
            q = TARGET_QUEUES.get(target.id)
            metric.pending_queue = q.qsize() if q else metric.pending_queue
            metric.queue_state = queue_state_text(metric.active_requests, metric.pending_queue)
            recent = metric.recent_response_seconds
            recent.append(elapsed)
            del recent[:-30]
            store_metric(target.id, metric)
        update_client_stats(client, elapsed)
        record_access(
            {
                "client": client,
                "status": "ok",
                "response_seconds": round(elapsed, 3),
                "backend_timeout_seconds": effective_timeout,
                "model_dispatch_attempt": model_dispatch_attempt,
                **access_target_fields(target),
            }
        )
        return {
            "ok": True,
            "target_id": target.id,
            "target_name": target.name,
            "target_host": target.host,
            "target_port": target.port,
            "target_url": target.base_url,
            "api_type": target.api_type,
            "model": dispatched_model,
            "requested_model": requested_model,
            "configured_model": target.model,
            "model_fallback_applied": bool(
                dispatched_model and requested_model and dispatched_model != requested_model
                and not (target.api_type == "llm_routing" and requested_model == "auto")
            ),
            "supported_models": supported_models,
            "gpu_type": target.gpu_type,
            "gpu_info": target.gpu_info,
            "selected_gpu": target.selected_gpu,
            "selected_gpu_label": target.selected_gpu_label,
            "selected_gpu_device": selected_gpu_device(target),
            **dispatch_count_fields(1),
            **dispatch_target_fields(target),
            "response_seconds": elapsed,
            "backend_timeout_seconds": effective_timeout,
            "model_dispatch_attempt": model_dispatch_attempt,
            "repeated_model_timeout_applied": model_dispatch_attempt > 1 and target.api_type != "llm_routing",
            **normalized,
        }
    except Exception as exc:  # noqa: BLE001
        elapsed = time.time() - started
        with STATE_LOCK:
            metric = metric_for(target.id)
            metric.last_error = str(exc)
            metric.consecutive_errors += 1
            metric.last_error_at = now_text()
            metric.status = "error"
            metric.active_requests = max(0, metric.active_requests - 1)
            q = TARGET_QUEUES.get(target.id)
            metric.pending_queue = q.qsize() if q else max(0, metric.pending_queue)
            metric.queue_state = queue_state_text(metric.active_requests, metric.pending_queue)
            store_metric(target.id, metric)
        record_access(
            {
                "client": client,
                "status": "error",
                "error": str(exc),
                "consecutive_errors": metric.consecutive_errors,
                "failover_after_errors": FAILOVER_AFTER_ERRORS,
                "response_seconds": round(elapsed, 3),
                "backend_timeout_seconds": effective_timeout,
                "model_dispatch_attempt": model_dispatch_attempt,
                **access_target_fields(target),
            }
        )
        raise


def is_backend_authentication_error(error: BaseException) -> bool:
    current: BaseException | None = error
    visited: set[int] = set()
    while current is not None and id(current) not in visited:
        visited.add(id(current))
        if isinstance(current, BackendAuthenticationError):
            return True
        if isinstance(current, urllib.error.HTTPError) and current.code in {
            HTTPStatus.UNAUTHORIZED,
            HTTPStatus.FORBIDDEN,
        }:
            return True
        status_code = getattr(current, "status_code", None)
        if status_code in {HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN}:
            return True
        lowered = str(current).lower()
        if any(
            marker in lowered
            for marker in (
                "invalid api key",
                "invalid api password",
                "invalid password",
                "unauthorized",
                "authentication failed",
            )
        ):
            return True
        current = current.__cause__ or current.__context__
    return False


def prompt_failover_targets(initial_target: LLMTarget) -> list[LLMTarget]:
    enabled_targets = [target for target in load_targets() if target.enabled]
    initial_index = next(
        (index for index, target in enumerate(enabled_targets) if target.id == initial_target.id),
        None,
    )
    # Dedicated Bedrock/GCP endpoints are intentionally isolated from the
    # configured automatic-routing targets.
    if initial_index is None:
        return [initial_target]

    ordered = (
        enabled_targets[initial_index + 1 :]
        + enabled_targets[:initial_index]
    )
    ranks = routing_priorities()
    if ranks:
        ordered.sort(key=lambda target: (scheduler_load(target), ranks.get(target.id, 100000)))
    candidates = [initial_target]
    attempted_models = {model_dispatch_key(initial_target)}
    for target in ordered:
        model_key = model_dispatch_key(target)
        if model_key in attempted_models:
            continue
        metric = metric_for(target.id)
        if metric.available_targets == 0 or target_failover_open(target):
            continue
        attempted_models.add(model_key)
        candidates.append(target)
    return candidates


FAILOVER_LOCK = threading.Lock()


def failover_history():
    return load_json(LOG_DIR / "failover.json", {"events": []})["events"]


def record_failover(request_id, attempt, target, error="", following=None, model=None):
    def describe(item):
        return f"{item.model or item.name} · {selected_gpu_device(item)} · {item.host}:{item.port}"
    event = {"time": now_text(), "request_id": request_id, "attempt": attempt,
             "source": describe(target), "model": model or target.model,
             "next": describe(following) if following else "",
             "status": "retry" if following else "failed" if error else "success",
             "error": clean(error, target.password)[:500]}
    with FAILOVER_LOCK:
        try:
            atomic_json(LOG_DIR / "failover.json", {"events": [event, *failover_history()[:299]]})
        except OSError as exc:
            print(f"모델 전환 기록 저장 실패 {exc}", flush=True)


def model_failure_fields(
    target: LLMTarget,
    error: BaseException,
    attempt: int,
) -> tuple[dict[str, Any], str]:
    authentication_failed = is_backend_authentication_error(error)
    model_name = target.model or target.name
    if authentication_failed:
        message = f"모델 '{model_name}' 호출 인증 정보(암호)가 올바르지 않습니다."
        failure_type = "authentication"
    else:
        message = f"모델 '{model_name}' 호출이 실패했습니다: {error}"
        failure_type = "backend"
    return (
        {
            "attempt": attempt,
            "target_id": target.id,
            "target_name": target.name,
            "model": target.model,
            "type": failure_type,
            "authentication_failed": authentication_failed,
            "message": message,
        },
        message,
    )


def dispatch_prompt_to_target(
    handler: BaseHTTPRequestHandler,
    payload: dict[str, Any],
    target: LLMTarget,
) -> dict[str, Any]:
    requested_target_id = str(payload.get("target_id") or "")
    requested_target = target_by_id(requested_target_id) if requested_target_id else None
    failed_models = sorted(
        {
            item.model
            for item in load_targets()
            if item.enabled and item.model and target_failover_open(item)
        }
    )
    # Freeze the routing metadata as soon as the target is selected.  The
    # configured target list may be edited while a long-running LLM request is
    # in flight, but the response must describe the model that was actually
    # selected for this dispatch.
    dispatch_metadata = dispatch_target_fields(target)
    dispatch_info = dispatch_info_fields(target, dispatch_metadata)
    client = client_key(handler, payload)
    q = target_queue(target.id)
    requested_backend_timeout = int(
        payload.get("timeout")
        or handler.headers.get("X-LLM-Routing-Timeout")
        or DEFAULT_TIMEOUT_SECONDS
    )
    backend_timeout = requested_backend_timeout if getattr(payload, "pdf_final", False) else repeated_model_timeout(target, requested_backend_timeout)
    if backend_timeout < 1:
        raise ValueError("timeout must be at least 1 second.")
    expected_queue_depth = q.qsize() + 1
    wait_timeout = int(
        payload.get("request_timeout")
        or handler.headers.get("X-LLM-Routing-Request-Timeout")
        or (backend_timeout * max(1, expected_queue_depth) + 10)
    )
    if getattr(payload, "pdf_final", False):
        wait_timeout = max(wait_timeout, backend_timeout * max(1, expected_queue_depth) + 60)
    if wait_timeout < backend_timeout:
        raise ValueError("request_timeout must be greater than or equal to timeout.")
    job_payload = copy.copy(payload)
    job_payload["timeout"] = backend_timeout
    job_payload["request_timeout"] = wait_timeout
    job = PromptJob(target=target, payload=job_payload, client=client)
    if isinstance(handler, RoutingHandler) and not handler.is_authenticated():
        job.history_source = "api"
    SERVICE_ACTIVITY.queue(job.activity_id, target, job.payload, client, selected_gpu_device(target))
    try:
        q.put_nowait(job)
    except queue.Full as exc:
        SERVICE_ACTIVITY.cancel(job.activity_id)
        sync_queue_metric(target.id)
        raise QueueFullError(
            f"Queue is full for target {target.name}. max_per_target={QUEUE_MAX_PER_TARGET}",
            target,
        ) from exc

    sync_queue_metric(target.id)
    if not job.done.wait(wait_timeout):
        dispatch_count = 1 if job.started_at else 0
        raise PromptDispatchError(
            f"Queued prompt timed out after {wait_timeout}s for target {target.name}.",
            dispatch_count,
            target,
        )
    if job.error is not None:
        dispatch_count = 1 if job.started_at else 0
        raise PromptDispatchError(f"Backend request failed: {job.error}", dispatch_count, target) from job.error
    result = dict(job.result or {})
    result.update(dispatch_count_fields(int(result.get("llm_dispatch_count") or 1)))
    result.update(dispatch_metadata)
    result.update(dispatch_info)
    result["dispatch_metadata_status"] = "complete"
    result["requested_backend_timeout_seconds"] = requested_backend_timeout
    result["backend_timeout_seconds"] = int(
        result.get("backend_timeout_seconds") or backend_timeout
    )
    result["request_timeout_seconds"] = wait_timeout
    result["queue_wait_seconds"] = max(0.0, (job.started_at or time.time()) - job.enqueued_at)
    result["queue_max_per_target"] = QUEUE_MAX_PER_TARGET
    result["failover_after_errors"] = FAILOVER_AFTER_ERRORS
    result["failover_applied"] = bool(
        (requested_target is not None and requested_target.id != target.id)
        or (failed_models and target.model not in failed_models)
    )
    result["failover_from_models"] = failed_models
    if requested_target is not None and requested_target.id != target.id:
        result["failover_from_target_id"] = requested_target.id
    return result


def summarize_memory_response(
    handler: BaseHTTPRequestHandler, payload: dict[str, Any], local: dict[str, Any],
    selected_target: LLMTarget | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    summaries, total_dispatches = [], 0
    result: dict[str, Any] = {}
    batches = memory_summary_batches(local["memory"]["items"])
    for batch in batches:
        result = route_prompt(handler, activity_payload(memory_summary_payload(payload, batch), feature="memory_summary", stage="저장된 기억 요약"), selected_target)
        summary = str(result.get("response") or "").strip()
        if not summary:
            raise RuntimeError("LLM이 기억 요약을 반환하지 않았습니다. 저장된 원본은 유지됩니다.")
        summaries.append(summary)
        total_dispatches += int(result.get("llm_dispatch_count", 1))
    result = dict(result)
    result["response"] = "기억 요약입니다.\n\n" + "\n\n".join(
        f"### 기억 묶음 {i}\n{summary}" if len(summaries) > 1 else summary
        for i, summary in enumerate(summaries, 1)
    )
    result["memory"] = {**local["memory"], "requires_summary": False,
                        "summarized": True, "summary_parts": len(batches)}
    result.update(dispatch_count_fields(total_dispatches))
    result["response_seconds"] = time.monotonic() - started
    return result


def get_restart_manager() -> RestartManager:
    global RESTART_MANAGER
    with STATE_LOCK:
        if RESTART_MANAGER is None:
            RESTART_MANAGER = RestartManager(APP_DIR, LOG_DIR, SERVER_INSTANCE_ID)
        return RESTART_MANAGER


def telegram_router_identity() -> dict[str, Any]:
    address = os.getenv("LLM_ROUTING_TELEGRAM_REPLY_IP", "").strip()
    if not address:
        network = local_network_info()
        address = network.get("primary_ip") or next(iter(network.get("ipv4_addresses") or []), "")
    return {"ip": address or (HOST if HOST not in {"0.0.0.0", "::", ""} else "확인 불가"), "port": PORT}


DOCUMENT_LIBRARY = None


def get_document_library():
    global DOCUMENT_LIBRARY
    with STATE_LOCK:
        if DOCUMENT_LIBRARY is None:
            DOCUMENT_LIBRARY = DocumentLibrary(
                Path(os.getenv("LLM_ROUTING_DOCUMENT_DIR", APP_DIR / "document_library_data")),
                lambda payload: route_prompt(SimpleNamespace(headers={}, client_address=("documents", 0)), payload))
        return DOCUMENT_LIBRARY


def get_telegram_bridge() -> TelegramBridge:
    global TELEGRAM_BRIDGE
    with STATE_LOCK:
        if TELEGRAM_BRIDGE is None:
            TELEGRAM_BRIDGE = TelegramBridge(
                Path(os.getenv("LLM_ROUTING_TELEGRAM_CONFIG", APP_DIR / "telegram_settings.json")),
                Path(os.getenv("LLM_ROUTING_TELEGRAM_STATE", APP_DIR / "telegram_state.json")),
                lambda payload: route_prompt(SimpleNamespace(headers={}, client_address=("telegram", 0)), payload),
                history_path=Path(os.getenv("LLM_ROUTING_TELEGRAM_HISTORY", APP_DIR / "telegram_messages.json")),
                identity=telegram_router_identity, memory_path=MEMORY_DB_PATH, document_library=get_document_library,
            )
        return TELEGRAM_BRIDGE


def route_prompt(
    handler: BaseHTTPRequestHandler,
    payload: dict[str, Any],
    selected_target: LLMTarget | None = None,
    *, direct_only: bool = False,
) -> dict[str, Any]:
    if not prompt_text(payload).strip():
        raise ValueError("prompt or messages is required.")

    local = None if direct_only else handle_memory_command(payload, MEMORY_DB_PATH)
    if local is not None:
        if local["memory"].get("requires_summary"):
            return summarize_memory_response(handler, payload, local, selected_target)
        return local
    if not direct_only and type(payload) is dict and not payload.get('files') and not payload.get('images') and callable(getattr(handler, 'is_authenticated', None)) and handler.is_authenticated():
        library = get_document_library()
        if library.resolve(latest_user_text(payload))['groups'] or payload.get('stored_file_ids'):
            files, _ = library.reuse(latest_user_text(payload), payload.get('stored_file_ids'))
            payload = copy.copy(payload)
            payload['files'] = files
    pdf_plan = None if direct_only else plan_pdf_summary(payload)
    if pdf_plan:
        def generate_pdf_chunk(chunk):
            target = selected_target
            if target is None and getattr(chunk, "pdf_final", False):
                preferred = target_by_id(str(chunk.get("target_id") or ""))
                # Bounded final retries may retry the previously successful model,
                # even when the preceding failed attempt opened its circuit.
                if preferred is not None and preferred.enabled:
                    target = preferred
            return route_prompt(handler, chunk, target)
        result = summarize_pdf(payload, pdf_plan, generate_pdf_chunk, progress=getattr(payload, "progress", None))
        result.update(dispatch_count_fields(result['llm_dispatch_count']))
        return result
    if direct_only:
        initial_target = choose_target(payload, direct_only=True)
    else:
        payload = with_memory_context(payload, MEMORY_DB_PATH)
        initial_target = selected_target or choose_target(payload)
    candidates = (
        [initial_target]
        if requested_api_number(payload) is not None
        else prompt_failover_targets(initial_target)
    )
    if direct_only:
        candidates = [t for t in candidates if t.api_type != "llm_routing"]
    failures: list[dict[str, Any]] = []
    routing_messages: list[str] = []
    total_dispatch_count = 0

    request_id = uuid.uuid4().hex
    for index, target in enumerate(candidates):
        try:
            attempt_payload = payload
            if index:
                attempt_payload = copy.copy(payload)
                attempt_payload["model"] = target.model
                attempt_payload["target_id"] = target.id
            result = dispatch_prompt_to_target(handler, attempt_payload, target)
            if result.get("error") or result.get("ok") is False:
                raise PromptDispatchError(str(result.get("error") or "모델 실행 실패"), 1, target)
        except (PromptDispatchError, QueueFullError) as exc:
            dispatch_count = (
                exc.dispatch_count if isinstance(exc, PromptDispatchError) else 0
            )
            total_dispatch_count += dispatch_count
            failure, message = model_failure_fields(target, exc, index + 1)
            failures.append(failure)
            has_next_model = index + 1 < len(candidates)
            following = candidates[index + 1] if has_next_model else None
            record_failover(request_id, index + 1, target, message, following)
            if has_next_model:
                message = f"{message} 다음 모델 {following.model or following.name}을 호출합니다."
            routing_messages.append(message)
            if has_next_model:
                continue

            model_name = target.model or target.name
            stopped_message = (
                "모든 모델 호출이 실패했습니다. 동일 모델을 반복 호출하지 않고 "
                f"마지막 모델 '{model_name}'에서 실행을 중지했습니다."
            )
            routing_messages.append(stopped_message)
            raise AllModelsFailedError(
                stopped_message,
                total_dispatch_count,
                target,
                failures,
                routing_messages,
            ) from exc

        total_dispatch_count += int(result.get("llm_dispatch_count") or 1)
        result.update(dispatch_count_fields(total_dispatch_count))
        if failures:
            record_failover(request_id, index + 1, target, model=result.get("model"))
            result["failover_applied"] = True
            result["model_failures"] = failures
            result["routing_messages"] = routing_messages
            result["failover_from_models"] = list(
                dict.fromkeys(
                    model
                    for model in [
                        *(str(item.get("model") or "") for item in failures),
                        *result.get("failover_from_models", []),
                    ]
                    if model
                )
            )
        return result

    raise RuntimeError("No LLM model candidates were available.")


def route_bedrock_prompt(handler: BaseHTTPRequestHandler, payload: dict[str, Any]) -> dict[str, Any]:
    """Route only the dedicated Bedrock endpoint to AWS."""
    local = handle_memory_command(payload, MEMORY_DB_PATH)
    if local is not None and not local["memory"].get("requires_summary"):
        return local
    settings = BedrockClient()
    target = LLMTarget(
        id="aws-bedrock-endpoint",
        name="AWS Bedrock",
        host=settings.region,
        port=443,
        model=settings.model_id,
        api_type="bedrock",
        gpu_info="AWS managed",
        gpu_type="cloud",
        notes="Dedicated /api/bedrock/generate endpoint",
    )
    request_payload = dict(payload)
    request_payload.pop("target_id", None)
    return route_prompt(handler, request_payload, selected_target=target)


def route_gcp_prompt(handler: BaseHTTPRequestHandler, payload: dict[str, Any]) -> dict[str, Any]:
    """Route only the dedicated GCP endpoint to Google AI Studio."""
    local = handle_memory_command(payload, MEMORY_DB_PATH)
    if local is not None and not local["memory"].get("requires_summary"):
        return local
    target = google_ai_studio_target()
    request_payload = dict(payload)
    request_payload.pop("target_id", None)
    return route_prompt(handler, request_payload, selected_target=target)


def gcp_status_payload() -> dict[str, Any]:
    """Return non-secret Google AI Studio readiness information."""
    try:
        status = GoogleAIStudioClient().configuration_status()
        return {"ok": bool(status.get("configured")), "target_id": GCP_TARGET_ID, **status}
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "configured": False,
            "target_id": GCP_TARGET_ID,
            "model_id": "",
            "api_version": "",
            "base_url": "",
            "key_source": "not_configured",
            "error": str(exc),
        }


def compare_prompt(handler: BaseHTTPRequestHandler, payload: dict[str, Any]) -> dict[str, Any]:
    if not prompt_text(payload).strip():
        raise ValueError("prompt or messages is required.")
    local = handle_memory_command(payload, MEMORY_DB_PATH)
    if local is not None:
        if local["memory"].get("requires_summary"):
            local = summarize_memory_response(handler, payload, local)
        return {"ok": True, "target_count": 1, "results": [local],
                "response_seconds": local.get("response_seconds", 0.0),
                **dispatch_count_fields(int(local.get("llm_dispatch_count", 0)))}
    payload = with_memory_context(payload, MEMORY_DB_PATH)
    targets = [target for target in load_targets() if target.enabled]
    if not targets:
        raise ValueError("No enabled LLM targets are configured.")

    started = time.time()
    results: list[dict[str, Any]] = []
    jobs: list[PromptJob] = []
    for target in targets:
        item_payload = activity_payload(payload, feature="compare")
        item_payload["target_id"] = target.id
        item_payload["client_id"] = str(payload.get("client_id") or "web-ui-compare")
        q = target_queue(target.id)
        job = PromptJob(target=target, payload=item_payload, client=item_payload["client_id"])
        SERVICE_ACTIVITY.queue(job.activity_id, target, job.payload, job.client, selected_gpu_device(target))
        try:
            q.put_nowait(job)
            jobs.append(job)
            sync_queue_metric(target.id)
        except queue.Full as exc:
            SERVICE_ACTIVITY.cancel(job.activity_id)
            sync_queue_metric(target.id)
            results.append(
                {
                    "ok": False,
                    "target_id": target.id,
                    "target_name": target.name,
                    "target_host": target.host,
                    "target_port": target.port,
                    "target_url": target.base_url,
                    "api_type": target.api_type,
                    "model": target.model,
                    "gpu_type": target.gpu_type,
                    "gpu_info": target.gpu_info,
                    "selected_gpu": target.selected_gpu,
                    "selected_gpu_label": target.selected_gpu_label,
                    "selected_gpu_device": selected_gpu_device(target),
                    **dispatch_count_fields(0),
                    **dispatch_target_fields(target),
                    "response_seconds": 0.0,
                    "error": f"Queue is full for target {target.name}. max_per_target={QUEUE_MAX_PER_TARGET}",
                }
            )

    backend_timeout = int(payload.get("timeout") or DEFAULT_TIMEOUT_SECONDS)
    wait_timeout = int(payload.get("request_timeout") or (backend_timeout + QUEUE_MAX_PER_TARGET * backend_timeout + 10))
    for job in jobs:
        target = job.target
        if not job.done.wait(wait_timeout):
            dispatch_count = 1 if job.started_at else 0
            results.append(
                {
                    "ok": False,
                    "target_id": target.id,
                    "target_name": target.name,
                    "target_host": target.host,
                    "target_port": target.port,
                    "target_url": target.base_url,
                    "api_type": target.api_type,
                    "model": target.model,
                    "gpu_type": target.gpu_type,
                    "gpu_info": target.gpu_info,
                    "selected_gpu": target.selected_gpu,
                    "selected_gpu_label": target.selected_gpu_label,
                    "selected_gpu_device": selected_gpu_device(target),
                    **dispatch_count_fields(dispatch_count),
                    **dispatch_target_fields(target),
                    "response_seconds": time.time() - job.enqueued_at,
                    "queue_wait_seconds": max(0.0, (job.started_at or time.time()) - job.enqueued_at),
                    "error": f"Queued comparison prompt timed out after {wait_timeout}s for target {target.name}.",
                }
            )
            continue
        if job.error is not None:
            dispatch_count = 1 if job.started_at else 0
            results.append(
                {
                    "ok": False,
                    "target_id": target.id,
                    "target_name": target.name,
                    "target_host": target.host,
                    "target_port": target.port,
                    "target_url": target.base_url,
                    "api_type": target.api_type,
                    "model": target.model,
                    "gpu_type": target.gpu_type,
                    "gpu_info": target.gpu_info,
                    "selected_gpu": target.selected_gpu,
                    "selected_gpu_label": target.selected_gpu_label,
                    "selected_gpu_device": selected_gpu_device(target),
                    **dispatch_count_fields(dispatch_count),
                    **dispatch_target_fields(target),
                    "response_seconds": time.time() - job.enqueued_at,
                    "queue_wait_seconds": max(0.0, (job.started_at or time.time()) - job.enqueued_at),
                    "error": str(job.error),
                }
            )
            continue
        data = job.result or {}
        dispatch_count = int(data.get("llm_dispatch_count") or 1)
        results.append(
            {
                "ok": True,
                "target_id": target.id,
                "target_name": target.name,
                "target_host": target.host,
                "target_port": target.port,
                "target_url": target.base_url,
                "api_type": target.api_type,
                "model": data.get("model") or target.model,
                "gpu_type": target.gpu_type,
                "gpu_info": target.gpu_info,
                "selected_gpu": target.selected_gpu,
                "selected_gpu_label": target.selected_gpu_label,
                "selected_gpu_device": selected_gpu_device(target),
                **dispatch_count_fields(dispatch_count),
                **dispatch_target_fields(target),
                "response_seconds": data.get("response_seconds", time.time() - job.enqueued_at),
                "queue_wait_seconds": max(0.0, (job.started_at or time.time()) - job.enqueued_at),
                "response": data.get("response", ""),
                "raw": data.get("raw", {}),
            }
        )

    total_dispatch_count = sum(int(item.get("llm_dispatch_count") or 0) for item in results)
    dispatched_targets = [
        item.get("llm_dispatch_target")
        for item in results
        if int(item.get("llm_dispatch_count") or 0) > 0 and isinstance(item.get("llm_dispatch_target"), dict)
    ]
    return {
        "ok": any(item.get("ok") for item in results),
        "target_count": len(targets),
        **dispatch_count_fields(total_dispatch_count),
        "llm_dispatch_model_numbers": [item.get("number") for item in dispatched_targets],
        "llm_dispatch_targets": dispatched_targets,
        "response_seconds": time.time() - started,
        "results": results,
    }


def openai_chat_response(data: dict[str, Any]) -> dict[str, Any]:
    created = int(time.time())
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex}",
        "object": "chat.completion",
        "created": created,
        "model": data.get("model") or "",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": data.get("response") or ""},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        **({"memory": data["memory"]} if "memory" in data else {}),
        **dispatch_count_fields(int(data.get("llm_dispatch_count") or 0)),
        "llm_dispatch_model_number": data.get("llm_dispatch_model_number"),
        "llm_dispatch_target": data.get("llm_dispatch_target"),
        "dispatch_info": data.get("dispatch_info"),
        "model_failures": data.get("model_failures", []),
        "routing_messages": data.get("routing_messages", []),
        "routing": {
            "target_id": data.get("target_id"),
            "target_name": data.get("target_name"),
            "target_host": data.get("target_host"),
            "target_port": data.get("target_port"),
            "target_url": data.get("target_url"),
            "api_type": data.get("api_type"),
            "gpu_type": data.get("gpu_type"),
            "gpu_info": data.get("gpu_info"),
            "selected_gpu": data.get("selected_gpu"),
            "selected_gpu_label": data.get("selected_gpu_label"),
            "selected_gpu_device": data.get("selected_gpu_device"),
            **dispatch_count_fields(int(data.get("llm_dispatch_count") or 0)),
            "llm_dispatch_model_number": data.get("llm_dispatch_model_number"),
            "llm_dispatch_target": data.get("llm_dispatch_target"),
            "dispatch_info": data.get("dispatch_info"),
            "response_seconds": data.get("response_seconds"),
            "model_failures": data.get("model_failures", []),
            "messages": data.get("routing_messages", []),
        },
    }


def api_status_payload() -> dict[str, Any]:
    targets = [target for target in load_targets() if target.enabled]
    first = targets[0] if targets else None
    network = local_network_info()
    available_targets = [
        target
        for target in targets
        if metric_for(target.id).available_targets is not None
        and int(metric_for(target.id).available_targets or 0) > 0
    ]
    return {
        "ok": True,
        "service": "llm-routing",
        "status": "ready" if targets else "no-enabled-targets",
        "uptime": seconds_to_uptime(time.time() - STARTED_AT),
        "model": first.model if first else "",
        "host": HOST,
        "port": PORT,
        "ip_address": network["primary_ip"],
        "ipv4_addresses": network["ipv4_addresses"],
        "service_url": network["service_url"],
        "network": network,
        "target_count": len(targets),
        "available_targets": len(available_targets),
        "targets": [
            {
                "id": target.id,
                "name": target.name,
                "host": target.host,
                "port": target.port,
                "proxy_port": target.proxy_port,
                "model": target.model,
                "api_type": target.api_type,
                "selected_gpu": target.selected_gpu,
                "selected_gpu_label": target.selected_gpu_label,
                "available_targets": metric_for(target.id).available_targets,
                "dispatch_eligible": target in available_targets,
            }
            for target in targets
        ],
    }


def read_access_log(limit: int = 200) -> list[dict[str, Any]]:
    if not ACCESS_LOG_PATH.exists():
        return []
    try:
        lines = ACCESS_LOG_PATH.read_text(encoding="utf-8").splitlines()[-limit:]
    except OSError:
        return []
    events = []
    for line in reversed(lines):
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def run_command(command: list[str], timeout: int = 5) -> str:
    try:
        completed = subprocess.run(command, check=False, capture_output=True, text=True, timeout=timeout)
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return str(exc)
    return (completed.stdout or completed.stderr or "").strip()


def local_network_info() -> dict[str, Any]:
    hostname = socket.gethostname()
    primary_ip = ""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            primary_ip = sock.getsockname()[0]
    except OSError:
        primary_ip = ""

    addresses: list[str] = []
    try:
        for item in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip_address = str(item[4][0])
            if ip_address and ip_address not in addresses:
                addresses.append(ip_address)
    except OSError:
        pass
    if primary_ip and primary_ip not in addresses:
        addresses.insert(0, primary_ip)

    return {
        "hostname": hostname,
        "primary_ip": primary_ip,
        "ipv4_addresses": addresses,
        "listen_host": HOST,
        "listen_port": PORT,
        "service_url": f"http://{primary_ip or hostname}:{PORT}",
    }


def load_webdav_settings() -> dict[str, Any]:
    return load_json(
        WEBDAV_CONFIG_PATH,
        {
            "enabled": False,
            "schedule": {"interval_minutes": WEBDAV_DEFAULT_INTERVAL_MINUTES},
            "report": {"filename": "llm_routing_status.md"},
            "webdav": {
                "hostname": "",
                "root": "",
                "sub": "",
                "username": "",
                "password": "",
                "verify_ssl": True,
            },
        },
    )


def normalize_webdav_path(value: str) -> str:
    return str(value or "").strip().strip("/")


def normalize_webdav_subs(value: Any) -> list[str]:
    values = value if isinstance(value, list) else [value]
    subs: list[str] = []
    for item in values:
        normalized = normalize_webdav_path(str(item or ""))
        if normalized not in subs:
            subs.append(normalized)
    return subs


def webdav_remote_dirs(settings: dict[str, Any]) -> list[str]:
    host_name = normalize_webdav_path(socket.gethostname())
    remote_dirs: list[str] = []
    for sub in normalize_webdav_subs(settings.get("webdav", {}).get("sub", "")):
        if sub:
            remote_dirs.append(posixpath.join("tinyGW", sub, host_name).strip("/"))
        else:
            remote_dirs.append(posixpath.join("tinyGW", host_name).strip("/"))
    return remote_dirs or [posixpath.join("tinyGW", host_name).strip("/")]


def webdav_url(settings: dict[str, Any], remote_path: str = "") -> str:
    webdav = settings.get("webdav", {})
    hostname = str(webdav.get("hostname") or "").rstrip("/")
    root = normalize_webdav_path(str(webdav.get("root") or ""))
    path = posixpath.join(root, normalize_webdav_path(remote_path)).strip("/")
    quoted = "/".join(urllib.parse.quote(part) for part in path.split("/") if part)
    return f"{hostname}/{quoted}" if quoted else hostname


def webdav_request(
    settings: dict[str, Any],
    method: str,
    remote_path: str,
    data: bytes | None = None,
    content_type: str = "text/markdown; charset=utf-8",
    extra_headers: dict[str, str] | None = None,
) -> bytes:
    webdav = settings.get("webdav", {})
    username = str(webdav.get("username") or "")
    password = str(webdav.get("password") or "")
    headers: dict[str, str] = {}
    if username or password:
        token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {token}"
    if data is not None:
        headers["Content-Type"] = content_type
    if extra_headers:
        headers.update(extra_headers)
    context = None
    if not bool(webdav.get("verify_ssl", True)):
        context = ssl._create_unverified_context()  # noqa: SLF001
    req = urllib.request.Request(webdav_url(settings, remote_path), data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20, context=context) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        if method == "MKCOL" and exc.code in {405, 409}:
            return b""
        if method == "DELETE" and exc.code == 404:
            return b""
        body = exc.read().decode("utf-8", errors="replace").strip()
        detail = body[:300] if body else exc.reason
        raise RuntimeError(f"WebDAV {method} failed: HTTP {exc.code} {detail}") from exc


def ensure_webdav_remote_dirs(settings: dict[str, Any], remote_dir: str) -> None:
    current = ""
    for part in normalize_webdav_path(remote_dir).split("/"):
        if not part:
            continue
        current = posixpath.join(current, part).strip("/")
        webdav_request(settings, "MKCOL", current)


def timestamped_webdav_filename(file_name: str, timestamp: dt.datetime | None = None) -> str:
    normalized = normalize_webdav_path(file_name) or "llm_routing_status.md"
    parent, name = posixpath.split(normalized)
    stem, ext = posixpath.splitext(name)
    if not stem:
        stem = "llm_routing_status"
    if not ext:
        ext = ".md"
    created_at = timestamp or dt.datetime.now().astimezone()
    stamped_name = f"{stem}_{created_at.strftime('%Y%m%d_%H%M%S')}{ext}"
    return posixpath.join(parent, stamped_name).strip("/") if parent else stamped_name


def webdav_report_file_pattern(file_name: str) -> tuple[str, str, str]:
    normalized = normalize_webdav_path(file_name) or "llm_routing_status.md"
    parent, name = posixpath.split(normalized)
    stem, ext = posixpath.splitext(name)
    return parent, stem or "llm_routing_status", ext or ".md"


def webdav_href_to_remote_path(settings: dict[str, Any], href: str) -> str:
    parsed_href = urllib.parse.urlparse(href)
    href_path = urllib.parse.unquote(parsed_href.path or href).strip("/")
    root_url = webdav_url(settings, "")
    root_path = urllib.parse.unquote(urllib.parse.urlparse(root_url).path).strip("/")
    if root_path and href_path.startswith(root_path):
        return href_path[len(root_path) :].strip("/")
    return href_path


def parse_webdav_datetime(value: str) -> dt.datetime | None:
    cleaned = str(value or "").strip()
    if not cleaned:
        return None
    try:
        parsed = email.utils.parsedate_to_datetime(cleaned)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def list_webdav_directory(settings: dict[str, Any], remote_dir: str) -> list[dict[str, Any]]:
    body = webdav_request(
        settings,
        "PROPFIND",
        remote_dir,
        data=b"""<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:">
  <d:prop>
    <d:getlastmodified />
    <d:resourcetype />
  </d:prop>
</d:propfind>
""",
        content_type="application/xml; charset=utf-8",
        extra_headers={"Depth": "1"},
    )
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return []

    entries: list[dict[str, Any]] = []
    for response in root.findall("{DAV:}response"):
        href = response.findtext("{DAV:}href") or ""
        remote_path = webdav_href_to_remote_path(settings, href)
        if not remote_path or normalize_webdav_path(remote_path) == normalize_webdav_path(remote_dir):
            continue
        resource_type = response.find(".//{DAV:}resourcetype")
        is_collection = resource_type is not None and resource_type.find("{DAV:}collection") is not None
        if is_collection:
            continue
        last_modified = response.findtext(".//{DAV:}getlastmodified") or ""
        entries.append(
            {
                "remote_path": normalize_webdav_path(remote_path),
                "name": posixpath.basename(remote_path),
                "last_modified": parse_webdav_datetime(last_modified),
            }
        )
    return entries


def delete_old_webdav_report_files(settings: dict[str, Any], remote_dir: str, file_name: str) -> list[str]:
    file_parent, stem, ext = webdav_report_file_pattern(file_name)
    cleanup_dir = posixpath.join(remote_dir, file_parent).strip("/") if file_parent else remote_dir
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=WEBDAV_RETENTION_DAYS)
    deleted: list[str] = []
    try:
        entries = list_webdav_directory(settings, cleanup_dir)
    except Exception:
        return deleted
    legacy_name = f"{stem}{ext}"
    pattern = re.compile(rf"^{re.escape(stem)}_(\d{{8}}_\d{{6}}){re.escape(ext)}$")
    for entry in entries:
        name = str(entry.get("name") or "")
        match = pattern.match(name)
        file_time = None
        if match:
            try:
                file_time = dt.datetime.strptime(match.group(1), "%Y%m%d_%H%M%S").replace(tzinfo=dt.timezone.utc)
            except ValueError:
                file_time = None
        elif name == legacy_name:
            last_modified = entry.get("last_modified")
            if isinstance(last_modified, dt.datetime):
                file_time = last_modified
        else:
            continue
        if file_time is None or file_time >= cutoff:
            continue
        remote_path = str(entry.get("remote_path") or "")
        if not remote_path:
            continue
        webdav_request(settings, "DELETE", remote_path)
        deleted.append(remote_path)
    return deleted


def webdav_settings_error(settings: dict[str, Any]) -> str:
    if not settings.get("enabled", False):
        return "disabled"
    webdav = settings.get("webdav", {})
    for key in ("hostname", "root", "username", "password"):
        if not str(webdav.get(key) or "").strip():
            return f"webdav.{key} is required"
    return ""


def snapshot_metrics() -> dict[str, dict[str, Any]]:
    with STATE_LOCK:
        return {target_id: dict(values) for target_id, values in TARGET_RUNTIME.items()}


def llm_selection_markdown() -> str:
    targets = load_targets()
    metrics = snapshot_metrics()
    network = local_network_info()
    lines = [
        f"# LLM Routing Status - {socket.gethostname()}",
        "",
        f"- 생성 시각: {now_text()}",
        f"- 호스트명: {network['hostname']}",
        f"- 대표 IP: {network['primary_ip'] or '-'}",
        f"- IPv4 목록: {', '.join(network['ipv4_addresses']) if network['ipv4_addresses'] else '-'}",
        f"- 서비스 URL: {network['service_url']}",
        f"- 서비스 uptime: {seconds_to_uptime(time.time() - STARTED_AT)}",
        f"- 등록 LLM: {len(targets)}",
        f"- 활성 LLM: {sum(1 for target in targets if target.enabled)}",
        "",
        "## 모델/GPU 선택 상태",
        "",
        "| 상태 | 이름 | 주소 | 모델 | 선택 GPU | Queue | 처리 수 | 평균 응답 |",
        "| --- | --- | --- | --- | --- | --- | ---: | ---: |",
    ]
    for target in targets:
        metric = metrics.get(target.id, {})
        total = int(metric.get("total_prompts") or 0)
        avg = 0.0
        if total:
            avg = float(metric.get("total_response_seconds") or 0.0) / total
        lines.append(
            "| "
            + " | ".join(
                [
                    "enabled" if target.enabled else "disabled",
                    target.name,
                    f"{target.host}:{target.port}",
                    target.model or "-",
                    selected_gpu_device(target),
                    f"{metric.get('queue_state', 'idle')} active {metric.get('active_requests', 0)} pending {metric.get('pending_queue', 0)}/{QUEUE_MAX_PER_TARGET}",
                    str(total),
                    f"{avg:.2f}s",
                ]
            )
            + " |"
        )
    local_gpu = local_gpu_info()
    lines.extend(
        [
            "",
            "## 로컬 GPU 상태",
            "",
            f"- 요약: {local_gpu['summary']}",
            f"- source: {local_gpu['source']}",
            "",
            "```text",
            str(local_gpu["detail"]),
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def command_failed_text(value: str) -> bool:
    lowered = str(value or "").lower()
    return not lowered.strip() or any(
        marker in lowered
        for marker in (
            "no such file",
            "not found",
            "command not found",
            "not recognized",
            "unable to locate",
        )
    )


def summarize_nvidia_smi(value: str) -> str:
    gpus: list[str] = []
    for index, line in enumerate(value.splitlines()):
        parts = [part.strip() for part in line.split(",")]
        if not parts or not parts[0]:
            continue
        name = parts[0]
        util = f"{parts[1]}%" if len(parts) > 1 and parts[1] else "n/a"
        memory = f"{parts[2]}/{parts[3]} MB" if len(parts) > 3 and parts[2] and parts[3] else "n/a"
        temp = f"{parts[4]}C" if len(parts) > 4 and parts[4] else "n/a"
        gpus.append(f"GPU {index}: {name}, util {util}, mem {memory}, temp {temp}")
    return "; ".join(gpus) if gpus else "NVIDIA GPU detected"


def summarize_system_profiler_gpu(value: str) -> str:
    names: list[str] = []
    current_name = ""
    cores = ""
    for raw_line in value.splitlines():
        line = raw_line.strip()
        if line.startswith("Chipset Model:"):
            current_name = line.split(":", 1)[1].strip()
        elif line.startswith("Total Number of Cores:"):
            cores = line.split(":", 1)[1].strip()
        if current_name and (cores or line.startswith("Metal Support:")):
            label = current_name if not cores else f"{current_name} ({cores} cores)"
            if label not in names:
                names.append(label)
            current_name = ""
            cores = ""
    return "; ".join(names) if names else "GPU information available"


def local_gpu_info() -> dict[str, str]:
    nvidia_text = run_command(
        ["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu", "--format=csv,noheader,nounits"],
        timeout=4,
    )
    if not command_failed_text(nvidia_text):
        return {
            "source": "nvidia-smi",
            "summary": summarize_nvidia_smi(nvidia_text),
            "detail": nvidia_text[:5000],
        }

    profiler_text = run_command(["system_profiler", "SPDisplaysDataType"], timeout=5)
    if not command_failed_text(profiler_text):
        return {
            "source": "system_profiler",
            "summary": summarize_system_profiler_gpu(profiler_text),
            "detail": profiler_text[:5000],
        }

    return {
        "source": "unavailable",
        "summary": "GPU 정보를 찾을 수 없습니다",
        "detail": f"nvidia-smi: {nvidia_text}\nsystem_profiler: {profiler_text}",
    }


def update_webdav_report_state(**values: Any) -> None:
    with STATE_LOCK:
        WEBDAV_REPORT_STATE.update(values)


def send_webdav_status_once(settings: dict[str, Any]) -> dict[str, Any]:
    error = webdav_settings_error(settings)
    if error:
        raise ValueError(error)
    report = settings.get("report", {}) if isinstance(settings.get("report"), dict) else {}
    base_file_name = normalize_webdav_path(str(report.get("filename") or "llm_routing_status.md")) or "llm_routing_status.md"
    file_name = timestamped_webdav_filename(base_file_name)
    markdown = llm_selection_markdown().encode("utf-8")
    remote_dirs = webdav_remote_dirs(settings)
    remote_paths = [posixpath.join(remote_dir, file_name).strip("/") for remote_dir in remote_dirs]
    deleted_paths: list[str] = []
    for remote_dir, remote_path in zip(remote_dirs, remote_paths):
        deleted_paths.extend(delete_old_webdav_report_files(settings, remote_dir, base_file_name))
        remote_parent = posixpath.dirname(remote_path)
        ensure_webdav_remote_dirs(settings, remote_parent or remote_dir)
        webdav_request(settings, "PUT", remote_path, data=markdown)
    return {
        "remote_paths": remote_paths,
        "destination_urls": [webdav_url(settings, remote_path) for remote_path in remote_paths],
        "deleted_paths": deleted_paths,
    }


def test_webdav_settings() -> dict[str, Any]:
    settings = load_webdav_settings()
    error = webdav_settings_error(settings)
    if error:
        return {
            "ok": False,
            "config_path": str(WEBDAV_CONFIG_PATH),
            "error": error,
            "settings_enabled": bool(settings.get("enabled", False)),
        }

    file_name = f"llm_routing_webdav_test_{int(time.time())}.txt"
    remote_dirs = webdav_remote_dirs(settings)
    remote_paths = [posixpath.join(remote_dir, file_name).strip("/") for remote_dir in remote_dirs]
    network = local_network_info()
    payload = (
        "LLM Routing WebDAV test\n"
        f"host={network['hostname']}\n"
        f"primary_ip={network['primary_ip']}\n"
        f"ipv4_addresses={', '.join(network['ipv4_addresses'])}\n"
        f"service_url={network['service_url']}\n"
        f"time={now_text()}\n"
    ).encode("utf-8")
    uploaded: list[dict[str, str]] = []
    try:
        for remote_dir, remote_path in zip(remote_dirs, remote_paths):
            ensure_webdav_remote_dirs(settings, remote_dir)
            webdav_request(settings, "PUT", remote_path, data=payload, content_type="text/plain; charset=utf-8")
            uploaded.append({"remote_path": remote_path, "destination_url": webdav_url(settings, remote_path)})
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "config_path": str(WEBDAV_CONFIG_PATH),
            "error": str(exc),
            "remote_dirs": remote_dirs,
            "remote_paths": remote_paths,
            "uploaded": uploaded,
        }

    return {
        "ok": True,
        "config_path": str(WEBDAV_CONFIG_PATH),
        "message": "WebDAV settings are valid. Test file uploaded.",
        "remote_dirs": remote_dirs,
        "remote_paths": remote_paths,
        "destination_urls": [item["destination_url"] for item in uploaded],
    }


def webdav_report_loop() -> None:
    settings = load_webdav_settings()
    error = webdav_settings_error(settings)
    if error == "disabled":
        update_webdav_report_state(enabled=False, status="disabled", last_error="")
        return
    if error:
        update_webdav_report_state(enabled=True, status="error", last_error=error)
        return
    interval = int(settings.get("schedule", {}).get("interval_minutes") or WEBDAV_DEFAULT_INTERVAL_MINUTES)
    interval = min(WEBDAV_MAX_INTERVAL_MINUTES, max(1, interval))
    update_webdav_report_state(enabled=True, status="waiting", interval_minutes=interval)
    while True:
        try:
            result = send_webdav_status_once(settings)
            update_webdav_report_state(
                status="ok",
                last_sent_at=now_text(),
                last_error="",
                remote_paths=result["remote_paths"],
                destination_urls=result["destination_urls"],
                deleted_paths=result.get("deleted_paths", []),
            )
        except Exception as exc:  # noqa: BLE001
            update_webdav_report_state(status="error", last_error=str(exc))
        time.sleep(interval * 60)


def start_webdav_reporter() -> None:
    thread = threading.Thread(target=webdav_report_loop, daemon=True, name="llm-routing-webdav-reporter")
    thread.start()


def local_system_stats() -> dict[str, Any]:
    load_avg = os.getloadavg() if hasattr(os, "getloadavg") else (0.0, 0.0, 0.0)
    cpu_count = os.cpu_count() or 0
    gpu = local_gpu_info()
    network = local_network_info()
    with STATE_LOCK:
        webdav_report = dict(WEBDAV_REPORT_STATE)
    return {
        "hostname": socket.gethostname(),
        "primary_ip": network["primary_ip"],
        "ipv4_addresses": network["ipv4_addresses"],
        "listen_host": network["listen_host"],
        "listen_port": network["listen_port"],
        "service_url": network["service_url"],
        "network": network,
        "service_uptime": seconds_to_uptime(time.time() - STARTED_AT),
        "cpu_count": cpu_count,
        "load_average": [round(value, 2) for value in load_avg],
        "gpu_source": gpu["source"],
        "gpu_summary": gpu["summary"],
        "gpu_status": gpu["detail"][:5000],
        "access_log": read_access_log(100),
        "webdav_report": webdav_report,
    }


def connection_status_payload(payload: dict[str, Any]) -> dict[str, Any]:
    kind = str(payload.get("kind") or "")
    if kind not in {"prompt", "ocr", "image", "gcp"}:
        raise ValueError("Unknown connection monitor kind.")
    try:
        if kind == "gcp" or payload.get("target_id") == GCP_TARGET_ID:
            return GoogleAIStudioClient().probe_connection(timeout=3)
        if kind == "image":
            health = ImageGenerationClient().health(timeout=3)
            model_ok = bool(health.get("ok") and health.get("model_cache_prepared"))
            gpu = health.get("gpu") or {}
            gpu_ok = gpu.get("available") if isinstance(gpu.get("available"), bool) else None
            return {"ok": model_ok and gpu_ok is True, "model_ok": model_ok, "gpu_ok": gpu_ok,
                    "model": health.get("model", "flux2-klein-4b"),
                    "message": "FLUX 모델 캐시 준비/연결 정상" if model_ok else "FLUX 모델 준비 상태 미확인 · 서버 시작 로그 확인",
                    "gpu_message": gpu.get("message") or "GPU 정보 없음 · FLUX 업데이트/재시작 필요"}
        targets = [target for target in load_targets() if target.enabled]
        requested_id = str(payload.get("target_id") or "")
        if requested_id:
            targets = [target for target in targets if target.id == requested_id]
        if not targets:
            if not requested_id:
                return {**summarize_candidates([]), "message": "활성화된 자동 선택 후보 서버가 없습니다."}
            raise ValueError("선택한 활성 서버가 없습니다.")
        def check(target):
            model = str(payload.get("model") or "") if requested_id else target.model
            if target.api_type == "llm_routing":
                health = target_health(target)
                count = health.get("data", {}).get("available_targets", 0)
                return {"target_id": target.id, "model": model or "auto", "available_targets": count,
                        "ok": health["ok"], "model_ok": health["ok"], "gpu_ok": None,
                        "message": f"{target.name} · 사용 가능한 서버 {count}개" if count else health["error"],
                        "gpu_message": "원격 라우터가 GPU를 선택합니다."}
            return probe_target(target, model, request_json, target_auth_headers(target))
        with ThreadPoolExecutor(max_workers=min(4, len(targets))) as pool:
            items = list(pool.map(check, targets))
        with STATE_LOCK:
            for item in items:
                metric = metric_for(item["target_id"])
                metric.last_health_at = metric.last_health_probe_at = time.time()
                metric.available_targets = item["available_targets"]
                metric.status = "ok" if item["model_ok"] else "error"
                metric.last_error = "" if item["model_ok"] else item["message"]
                store_metric(item["target_id"], metric)
        if requested_id:
            return items[0]
        return summarize_candidates(items)
    except Exception as exc:
        return {"ok": False, "model_ok": False, "gpu_ok": None, "message": str(exc)[:300],
                "gpu_managed": kind == "gcp" or payload.get("target_id") == GCP_TARGET_ID,
                "gpu_message": "모델 서버 연결 후 GPU 상태를 확인합니다."}


def status_payload(probe_health: bool = True) -> dict[str, Any]:
    targets = load_targets()
    ensure_target_queues(targets)
    health_by_id: dict[str, dict[str, Any]] = {}
    now = time.time()
    for target in targets:
        metric = metric_for(target.id)
        q = TARGET_QUEUES.get(target.id)
        local_pending = q.qsize() if q else 0
        selected_gpu_health_label = ""
        should_probe_health = (
            probe_health and target.enabled
            and now - metric.last_health_at >= HEALTH_CHECK_INTERVAL_SECONDS
        )
        if should_probe_health:
            metric.last_health_at = now
            health = target_health(target)
            metric.status = "ok" if health["ok"] else "error"
            metric.last_error = "" if health["ok"] else health.get("error", "")
            metric.last_health_probe_at = now
            data = health.get("data") if isinstance(health.get("data"), dict) else {}
            metric.available_targets = available_targets_from_health(data)
            if target.api_type in OPENAI_COMPATIBLE_API_TYPES and isinstance(data, dict):
                running = data.get("num_requests_running")
                waiting = data.get("num_requests_waiting")
                if isinstance(running, (int, float)):
                    metric.active_requests = int(running)
                if isinstance(waiting, (int, float)):
                    metric.pending_queue = int(waiting)
                if data.get("summary"):
                    metric.remote_gpu_info = str(data.get("summary"))
                if data.get("gpu_metric_lines"):
                    metric.remote_gpu_type = target.api_type
                metric.queue_state = queue_state_text(metric.active_requests, metric.pending_queue)
            elif isinstance(data, dict):
                queue = data.get("prompt_queue") if isinstance(data.get("prompt_queue"), dict) else {}
                if isinstance(queue.get("pending_count"), int):
                    metric.pending_queue = int(queue.get("pending_count", 0))
                if isinstance(queue.get("average_prompt_processing_seconds"), (int, float)):
                    metric.last_response_seconds = float(queue.get("average_prompt_processing_seconds", 0.0))
                if data.get("uptime_human"):
                    metric.uptime = str(data.get("uptime_human"))
                ifconfig_values = data.get("ifconfig_ipv4_addresses")
                if isinstance(ifconfig_values, list):
                    labels = []
                    for item in ifconfig_values:
                        if isinstance(item, dict) and item.get("ip"):
                            interface = str(item.get("interface") or "-")
                            labels.append(f"{interface}: {item.get('ip')}")
                        elif isinstance(item, str) and item:
                            labels.append(item)
                    metric.remote_ifconfig_ips = ", ".join(dict.fromkeys(labels))
                elif isinstance(data.get("ifconfig_ips"), list):
                    metric.remote_ifconfig_ips = ", ".join(dict.fromkeys(str(item) for item in data.get("ifconfig_ips", []) if item))
                gpus = data.get("gpus") if isinstance(data.get("gpus"), list) else []
                gpu_names = [str(gpu.get("name")) for gpu in gpus if isinstance(gpu, dict) and gpu.get("name")]
                if gpu_names:
                    metric.remote_gpu_info = ", ".join(gpu_names)
                    selected_gpu_health_label = selected_gpu_label_from_health(target, data)
                    selected = selected_gpu_health_label or str(data.get("selected_gpu_label") or "")
                    metric.remote_gpu_type = selected or gpu_names[0]
                metric.queue_state = queue_state_text(metric.active_requests, metric.pending_queue)
            metric.last_seen_at = now_text()
        metric.pending_queue = max(metric.pending_queue, local_pending)
        metric.queue_state = queue_state_text(metric.active_requests, metric.pending_queue)
        store_metric(target.id, metric)
        health_by_id[target.id] = {
            **vars(metric),
            "average_response_seconds": metric.average_response_seconds,
            "gpu_info": metric.remote_gpu_info or target.gpu_info,
            "gpu_type": metric.remote_gpu_type or target.gpu_type,
            "ifconfig_ips": metric.remote_ifconfig_ips,
            "selected_gpu_device": selected_gpu_health_label or selected_gpu_device(target),
            "queue_max_per_target": QUEUE_MAX_PER_TARGET,
            "activity_state": metric.queue_state,
            "dispatch_eligible": bool(
                target.enabled
                and metric.available_targets is not None
                and metric.available_targets > 0
            ),
        }

    clients = []
    for stats in CLIENT_STATS.values():
        recent = [stamp for stamp in stats.get("recent_times", []) if now - stamp <= 60]
        clients.append(
            {
                "client": stats["client"],
                "prompt_count": stats.get("prompt_count", 0),
                "qps": round(len(recent) / 60, 3),
                "last_response_seconds": round(float(stats.get("last_response_seconds", 0.0)), 3),
                "last_seen": seconds_to_uptime(now - float(stats.get("last_seen", now))) + " ago",
            }
        )
    try:
        google_ai_studio = GoogleAIStudioClient().configuration_status()
        google_ai_studio["target_id"] = GCP_TARGET_ID
    except Exception as exc:  # noqa: BLE001
        google_ai_studio = {
            "configured": False,
            "target_id": GCP_TARGET_ID,
            "model_id": "",
            "api_version": "",
            "base_url": "",
            "key_source": "not_configured",
            "error": str(exc),
        }
    payload = {
        "instance_id": SERVER_INSTANCE_ID,
        "started_at": dt.datetime.fromtimestamp(STARTED_AT).astimezone().isoformat(),
        "uptime": seconds_to_uptime(time.time() - STARTED_AT),
        "status_refresh_seconds": STATUS_REFRESH_SECONDS,
        "available_targets": sum(
            1
            for target in targets
            if target.enabled
            and metric_for(target.id).available_targets is not None
            and int(metric_for(target.id).available_targets or 0) > 0
        ),
        "targets": [target.__dict__ for target in targets],
        "target_history": load_target_history(),
        "duplicate_target_ids": sorted(duplicate_target_ids(targets)),
        "metrics": health_by_id,
        "google_ai_studio": google_ai_studio,
        "service": {
            "client_count": len(CLIENT_STATS),
            "clients": sorted(clients, key=lambda item: item["prompt_count"], reverse=True),
            "recent_access": list(RECENT_ACCESS),
        },
        "local": local_system_stats(),
    }
    return mask_secrets_for_api(payload)


LOGIN_HTML = """<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>LLM Routing Login</title>
  <style>
    :root { --ink:#182026; --muted:#64717c; --line:#d7dee5; --panel:#f7f9fb; --accent:#0f766e; --bad:#b42318; }
    * { box-sizing:border-box; }
    body { margin:0; min-height:100vh; display:grid; place-items:center; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; color:var(--ink); background:#fff; }
    main { width:min(420px, calc(100vw - 32px)); border:1px solid var(--line); border-radius:8px; background:var(--panel); padding:24px; }
    h1 { margin:0 0 8px; font-size:24px; letter-spacing:0; }
    p { margin:0 0 18px; color:var(--muted); }
    input { width:100%; min-height:40px; border:1px solid var(--line); border-radius:6px; padding:8px 10px; font:inherit; background:#fff; }
    button { width:100%; min-height:40px; margin-top:10px; border:1px solid var(--accent); border-radius:6px; background:var(--accent); color:#fff; font-weight:700; cursor:pointer; }
    .error { margin-top:10px; color:var(--bad); min-height:20px; font-size:14px; }
  </style>
</head>
<body>
<main>
  <h1>LLM Routing</h1>
  <p>관리 화면에 접속하려면 password를 입력하세요.</p>
  <input id="password" type="password" placeholder="Password" autofocus>
  <button onclick="login()">Login</button>
  <div id="error" class="error"></div>
</main>
<script>
async function login() {
  const password = document.getElementById('password').value;
  document.getElementById('error').textContent = '';
  try {
    const response = await fetch('/api/login', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({password})
    });
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.error || 'login failed');
    }
    window.location.href = '/';
  } catch (err) {
    document.getElementById('error').textContent = String(err);
  }
}
document.getElementById('password').addEventListener('keydown', event => {
  if (event.key === 'Enter') login();
});
</script>
</body>
</html>
"""


INDEX_HTML = """<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>LLM Routing</title>
  <style>
    :root { --ink:#182026; --muted:#64717c; --line:#d7dee5; --panel:#f7f9fb; --accent:#0f766e; --bad:#b42318; --warn:#996000; }
    * { box-sizing: border-box; }
    body { margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; color:var(--ink); background:#fff; }
    body.multi-connected { background:#d6d8da; --panel:#eceeef; --line:#b9bec3; --muted:#515b64; }
    body.multi-connected nav button { background:transparent; }
    body.multi-connected nav button.active, body.multi-connected .runtime-card { background:var(--panel); }
    main { width:min(1220px, calc(100vw - 32px)); margin:0 auto; padding:26px 0 48px; }
    header { display:flex; justify-content:space-between; gap:20px; align-items:flex-start; border-bottom:1px solid var(--line); padding-bottom:18px; }
    .header-actions { display:flex; justify-content:flex-end; gap:8px; flex-wrap:wrap; max-width:520px; }
    .restart-status { flex-basis:100%; text-align:right; overflow-wrap:anywhere; font-size:12px; color:var(--muted); }
    h1 { margin:0 0 6px; font-size:28px; letter-spacing:0; }
    p { margin:0; color:var(--muted); }
    nav { display:flex; flex-wrap:wrap; gap:8px; margin-top:20px; border-bottom:1px solid var(--line); }
    nav button { border:0; border-bottom:3px solid transparent; background:#fff; padding:12px 14px; cursor:pointer; font-weight:700; }
    nav button.active { border-color:var(--accent); color:var(--accent); }
    section { display:none; padding-top:18px; }
    section.active { display:block; }
    .grid { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:12px; }
    .metric, .panel { border:1px solid var(--line); border-radius:8px; background:var(--panel); padding:14px; }
    .metric .label { color:var(--muted); font-size:13px; margin-bottom:6px; }
    .metric .value { font-size:18px; font-weight:800; overflow-wrap:anywhere; }
    .runtime-cards { display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:12px; margin-top:14px; }
    .runtime-card { border:1px solid var(--line); border-radius:8px; background:#fff; padding:14px; }
    .runtime-card.router-card { border-width:3px; }
    #remote_gpu_panel { margin-top:14px; }
    #remote_gpu_panel h3 { margin:0 0 10px; font-size:16px; }
    #remote_gpu_panel .filters { display:flex; flex-wrap:wrap; align-items:end; gap:10px; }
    #remote_gpu_panel label { flex:1 1 220px; min-width:0; font-size:13px; color:var(--muted); }
    #remote_gpu_panel select { margin-top:4px; color:var(--ink); }
    #remote_gpu_panel table { min-width:740px; background:#fff; }
    #remote_gpu_panel td { overflow-wrap:anywhere; max-width:240px; }
    #remote_gpu_panel td:first-child { white-space:nowrap; }
    #remote_gpu_summary { margin-top:10px; font-size:13px; }
    .runtime-card h3 { margin:0 0 10px; font-size:15px; line-height:1.25; overflow-wrap:anywhere; }
    .runtime-card .api-number { display:inline-block; margin-right:6px; padding:2px 7px; border-radius:999px; background:var(--accent); color:#fff; font-size:12px; }
    .runtime-card dl { display:grid; grid-template-columns:auto minmax(0,1fr); gap:6px 10px; margin:0; font-size:13px; }
    .runtime-card dt { color:var(--muted); }
    .runtime-card dd { margin:0; font-weight:700; overflow-wrap:anywhere; text-align:right; }
    table { width:100%; border-collapse:collapse; margin-top:12px; font-size:14px; }
    th, td { border-bottom:1px solid var(--line); padding:9px; text-align:left; vertical-align:top; }
    #db_versions { min-width:1040px; font-variant-numeric:tabular-nums; }
    #db_versions code { font-size:12px; overflow-wrap:anywhere; }
    #db_versions time, #db_versions th { white-space:nowrap; text-transform:none; }
    #db_versions small { display:block; color:var(--muted); margin-top:4px; }
    #db_versions small.warning { color:#b42318; }
    #db_versions summary { cursor:pointer; color:var(--accent); white-space:nowrap; }
    #category_usage_table { min-width:940px; font-variant-numeric:tabular-nums; }
    #category_usage_table :is(td,th):nth-child(n+3) { text-align:right; white-space:nowrap; }
    #category_usage_table code { font-size:12px; overflow-wrap:anywhere; }
    #category_usage_table summary { color:var(--accent); cursor:pointer; }
    #category_usage_table .at-limit { color:#b42318; font-weight:700; }
    th { color:var(--muted); font-size:12px; text-transform:uppercase; }
    input, select, textarea { width:100%; min-height:36px; border:1px solid var(--line); border-radius:6px; padding:8px; font:inherit; background:#fff; }
    input[type="checkbox"] { width:auto; min-height:0; }
    textarea { min-height:76px; resize:vertical; }
    .form-grid { display:grid; grid-template-columns:repeat(6,minmax(0,1fr)); gap:10px; align-items:end; }
    .check-row { display:flex; gap:8px; align-items:center; min-height:36px; color:var(--muted); font-weight:700; }
    .model-row { display:grid; grid-template-columns:minmax(0,2fr) minmax(0,2fr) auto; gap:10px; margin-top:10px; align-items:end; }
    .model-status { color:var(--muted); font-size:13px; align-self:center; min-height:20px; }
    .connection-status { margin:10px 0; padding:10px 12px; border:1px solid var(--line); border-radius:8px; background:#fff; font-size:13px; }
    .connection-lamps { display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
    .connection-lamp { border-radius:999px; min-height:32px; font-weight:700; }
    .connection-lamp.green { color:#166534; background:#dcfce7; border:1px solid #86efac; }
    .connection-lamp.partial { color:#854d0e; background:#fef9c3; border:1px solid #fde047; }
    .connection-lamp.red { color:#991b1b; background:#fee2e2; border:1px solid #fca5a5; }
    .connection-lamp.unknown { color:#475569; background:#f1f5f9; border:1px solid #cbd5e1; }
    .connection-detail { margin-top:6px; color:var(--muted); overflow-wrap:anywhere; }
    .history-row { display:grid; grid-template-columns:minmax(0,1fr) auto; gap:10px; margin-top:10px; align-items:end; }
    .notice { margin-top:12px; border:1px solid #f2c94c; border-radius:8px; background:#fff8db; color:#7a4f00; padding:10px 12px; font-weight:700; }
    .notice:empty { display:none; }
    .duplicate-row { background:#fff4e5; }
    .duplicate-badge { display:inline-block; margin-top:4px; color:#7a4f00; font-weight:800; }
    .test-toolbar { display:flex; gap:10px; align-items:center; flex-wrap:wrap; margin-top:10px; }
    .history-paths { flex-basis:100%; white-space:pre-wrap; overflow-wrap:anywhere; font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; font-size:12px; color:var(--muted); }
    .history-page-toolbar { display:flex; gap:10px; align-items:center; flex-wrap:wrap; margin:0 0 14px; }
    .history-page-info { color:var(--muted); font-weight:700; }
    .history-items { display:grid; gap:10px; }
    .history-item { border:1px solid var(--line); border-radius:8px; background:var(--panel); padding:12px 14px; }
    .history-item-header { display:flex; gap:10px; align-items:center; flex-wrap:wrap; margin-bottom:8px; color:var(--muted); font-size:12px; }
    .history-role { display:inline-block; padding:2px 7px; border-radius:999px; background:#e2e8f0; color:#334155; font-weight:800; }
    .history-role.user { background:#ccfbf1; color:#115e59; }
    .history-role.assistant { background:#dbeafe; color:#1e40af; }
    .history-content { white-space:pre-wrap; overflow-wrap:anywhere; line-height:1.55; }
    #memory label { display:block; margin:10px 0 6px; }
    #memory .test-toolbar input { flex:1; min-width:180px; width:auto; }
    #memory_result { min-height:0; max-height:320px; }
    #memory_result:empty { display:none; }
    .telegram-message-content { max-height:240px; overflow:auto; margin:8px 0; }
    .test-metrics { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:10px; margin-top:12px; }
    .test-output { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1fr); gap:12px; margin-top:12px; }
    .response-media { display:block; margin:12px 0; }
    .response-media img, .response-media video { display:block; max-width:100%; max-height:520px; height:auto; border-radius:8px; }
    .response-diagram { overflow:auto; margin:12px 0; padding:12px; border:1px solid var(--line); border-radius:8px; }
    .mermaid-preview svg { max-width:100%; height:auto; }
    .diagram-error { color:#92400e; }
    .response-box { margin:0; min-height:630px; max-height:630px; overflow:auto; background:#fff; color:#1f2937; border:1px solid #cbd5e1; border-radius:10px; padding:22px 24px; line-height:1.68; box-shadow:inset 0 1px 2px rgba(15,23,42,.04); }
    .response-box.memory-resizable { resize:both; overflow:auto; width:100%; max-width:100%; min-width:160px; height:100px; min-height:60px; max-height:none; padding:10px 12px; box-sizing:border-box; }
    .markdown-header { display:flex; align-items:center; justify-content:space-between; gap:12px; }
    .markdown-header h3 { margin-bottom:8px; }
    .markdown-toolbar { display:flex; gap:6px; }
    .markdown-toolbar button { min-height:30px; padding:0 9px; font-size:12px; }
    .markdown-view { white-space:normal; overflow-wrap:anywhere; font-size:15px; }
    .markdown-view h1, .markdown-view h2, .markdown-view h3, .markdown-view h4, .markdown-view h5, .markdown-view h6 { margin:1.25em 0 .55em; line-height:1.28; color:#0f172a; }
    .markdown-view h1 { font-size:1.75em; border-bottom:2px solid #e2e8f0; padding-bottom:.3em; }
    .markdown-view h2 { font-size:1.45em; border-bottom:1px solid #e2e8f0; padding-bottom:.25em; }
    .markdown-view h3 { font-size:1.2em; }
    .markdown-view p { margin:0 0 1em; color:#1f2937; }
    .markdown-view ul, .markdown-view ol { margin:0 0 1em 1.6em; padding:0; }
    .markdown-view li { margin:.25em 0; }
    .markdown-view code { background:#eef2f7; color:#be123c; border-radius:4px; padding:2px 5px; font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; font-size:.9em; }
    .markdown-view pre { max-height:none; margin:0 0 1em; background:#0f172a; color:#e2e8f0; border:1px solid #1e293b; border-radius:8px; padding:14px 16px; white-space:pre; }
    .markdown-view pre code { background:transparent; color:inherit; padding:0; }
    .markdown-view blockquote { margin:0 0 1em; padding:.5em 1em; border-left:4px solid var(--accent); background:#f0fdfa; color:#475569; }
    .markdown-view blockquote p { margin:0; color:inherit; }
    .markdown-view table { margin:0 0 1em; display:block; overflow-x:auto; }
    .markdown-view th { background:#f1f5f9; color:#334155; }
    .markdown-view th, .markdown-view td { border:1px solid #cbd5e1; padding:7px 10px; }
    .markdown-view hr { border:0; border-top:1px solid #cbd5e1; margin:1.4em 0; }
    .markdown-view a { color:#0369a1; text-decoration:underline; text-underline-offset:2px; }
    .markdown-view.source-mode { white-space:pre-wrap; font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; font-size:13px; }
    .target-list-bottom { margin-top:28px; padding-top:14px; border-top:2px solid var(--line); }
    .raw-view { white-space:pre-wrap; font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; font-size:13px; }
    .compare-response { max-width:420px; max-height:120px; overflow:auto; white-space:pre-wrap; }
    .ocr-grid { display:grid; grid-template-columns:minmax(280px,.9fr) minmax(0,1.1fr); gap:14px; margin-top:12px; }
    .ocr-source-tabs { display:flex; gap:8px; margin:12px 0; }
    .ocr-source-tab.active { color:#fff; background:var(--accent); border-color:var(--accent); }
    .ocr-source-panel { display:none; }
    .ocr-source-panel.active { display:block; }
    .ocr-paste-zone { display:grid; place-items:center; min-height:120px; padding:18px; border:2px dashed var(--line); border-radius:8px; background:#fff; color:var(--muted); text-align:center; cursor:text; outline:none; }
    .ocr-paste-zone:focus { border-color:var(--accent); box-shadow:0 0 0 3px rgba(15,118,110,.14); }
    .ocr-preview { min-height:220px; margin-top:12px; padding:10px; display:grid; place-items:center; border:1px solid var(--line); border-radius:8px; background:#fff; color:var(--muted); overflow:auto; }
    .ocr-preview img { display:block; max-width:100%; max-height:520px; object-fit:contain; }
    .ocr-result { min-height:420px; max-height:620px; }
    .memory-download { display:inline-flex;align-items:center;text-decoration:none;color:var(--accent); }
    button, .memory-download { min-height:36px; border:1px solid var(--line); border-radius:6px; background:#fff; cursor:pointer; font-weight:700; padding:0 12px; }
    button.primary { color:#fff; background:var(--accent); border-color:var(--accent); }
    button.danger { color:#fff; background:var(--bad); border-color:var(--bad); }
    .ok { color:var(--accent); font-weight:700; } .error { color:var(--bad); font-weight:700; } .warn { color:var(--warn); font-weight:700; }
    pre { margin:0; white-space:pre-wrap; overflow:auto; max-height:420px; background:#101820; color:#ecf3f5; border-radius:8px; padding:12px; }
    @media (max-width:900px) { .grid, .form-grid { grid-template-columns:1fr 1fr; } .ocr-grid { grid-template-columns:1fr; } header { display:block; } }
    @media (max-width:620px) { .grid, .form-grid { grid-template-columns:1fr; } }
  </style>
</head>
<body>
<main>
  <header>
    <div>
      <h1>LLM Routing</h1>
      <p>외부 prompt를 등록된 LLM 서버로 전달하고 응답을 되돌려주는 라우터</p>
    </div>
    <div class="header-actions">
      <button onclick="refresh()">Refresh</button>
      <button id="restart_router" class="danger" onclick="restartRouter()">재시작</button>
      <button type="button" onclick="openCredentials()">접속 설정</button>
      <button onclick="logout()">Logout</button>
      <span id="restart_status" class="restart-status" role="status" aria-live="polite"></span>
    </div>
  </header>
  <dialog id="credentialsDialog" aria-labelledby="credentialsTitle" style="width:min(440px,86vw);border:1px solid #ccd6df;border-radius:12px;padding:22px">
    <h2 id="credentialsTitle">접속 설정</h2>
    <form id="credentialsForm" method="dialog" onsubmit="saveCredentials(event)" style="display:grid;gap:12px">
      <label>변경 대상<select name="kind" onchange="credentialFields()">
        <option value="admin">사이트 접속 메인 암호</option>
        <option value="relay">Multi-connect 전용 ID 및 암호</option>
      </select></label>
      <div id="credentialHelp" class="muted"></div>
      <label>현재 사이트 메인 암호<input name="current_password" type="password" autocomplete="current-password" required></label>
      <label id="relayLoginLabel">이 서버에 연결할 때 쓰는 ID<input name="login" maxlength="64" autocomplete="off"></label>
      <label>새 암호 (12~128자)<input name="new_password" type="password" minlength="12" maxlength="128" autocomplete="new-password" required></label>
      <label>새 암호 확인<input name="confirm_password" type="password" minlength="12" maxlength="128" autocomplete="new-password" required></label>
      <div id="credentialResult" role="status" aria-live="polite"></div>
      <div><button type="submit" class="primary">저장</button>
        <button type="button" onclick="this.closest('dialog').close()">닫기</button></div>
    </form>
  </dialog>
  <nav>
    <button class="active" data-tab="llms">LLM 리스트</button>
    <button data-tab="multiClient">Multi-connect Client</button>
    <button data-tab="service">서비스</button>
    <button data-tab="local">로컬머신</button>
    <button data-tab="test">프롬프트 테스트</button>
    <button data-tab="documents">파일 요약·추출</button>
    <button data-tab="history">히스토리</button>
    <button data-tab="memory">기억</button>
    <button data-tab="telegram">텔레그램</button>
    <button data-tab="ocr">이미지 OCR</button>
    <button data-tab="imagegen">이미지 생성</button>
    <button data-tab="gcp">GCP 테스트</button>
  </nav>
  <section id="llms" class="active">
    <div class="grid" id="targetMetrics"></div>
    <div class="runtime-cards" id="runtimeCards"></div>
    <div class="panel" id="remote_gpu_panel" hidden>
      <h3>원격 GPU 서버 연결 상태</h3>
      <div class="filters">
        <label>Multi-connect 라우터
          <select id="remote_gpu_router" onchange="loadRemoteGpus(true)"></select>
        </label>
        <label>GPU 서버
          <select id="remote_gpu_filter" onchange="renderRemoteGpus()" disabled><option value="">전체 서버</option></select>
        </label>
        <button id="remote_gpu_refresh" type="button" onclick="loadRemoteGpus()" disabled>상태 새로고침</button>
      </div>
      <p id="remote_gpu_summary" role="status"></p>
      <div style="overflow:auto"><table id="remote_gpu_table" hidden>
        <thead><tr><th>연결 상태</th><th>API 번호 · 서버</th><th>주소</th><th>모델</th><th>GPU</th><th>마지막 확인 (KST)</th></tr></thead>
        <tbody id="remote_gpu_rows"></tbody>
      </table></div>
    </div>
    <div class="panel" style="margin-top:14px">
      <div class="form-grid">
        <input id="name" placeholder="이름">
        <input id="host" placeholder="IP 주소">
        <input id="port" placeholder="PORT" type="number">
        <input id="proxy_port" placeholder="PROXY PORT" type="number">
        <select id="api_type"><option value="ollama">ollama</option><option value="openai">openai</option><option value="vllm">vllm</option><option value="llm_routing">LLM Routing (Multi-connect)</option></select>
        <label class="check-row"><input id="enabled" type="checkbox" checked> 사용</label>
        <button class="primary" onclick="saveTarget()">저장</button>
        <input id="gpu_type" placeholder="GPU 종류">
        <input id="gpu_info" placeholder="GPU 정보">
        <label>GPU 번호 선택
          <select id="selected_gpu"><option value="">GPU 자동 선택</option></select>
        </label>
        <input id="selected_gpu_label" type="hidden">
        <input id="access_id" placeholder="접근 ID">
        <input id="password" placeholder="PASS" type="password">
        <input id="notes" placeholder="메모">
        <button onclick="clearForm()">신규 입력</button>
      </div>
      <div class="history-row">
        <select id="target_history"><option value="">저장된 입력 히스토리</option></select>
        <button onclick="applyTargetHistory()">히스토리 적용</button>
      </div>
      <div class="model-row">
        <input id="model" placeholder="모델 이름">
        <select id="model_select"><option value="">모델 목록</option></select>
        <button onclick="loadModels()">모델 조회</button>
      </div>
      <div id="model_status" class="model-status"></div>
      <p id="relay_help" hidden>원격 라우터의 IP와 포트(기본 4004), 원격 서버에서 설정한 Multi-connect ID와 암호를 입력하세요. 전용 계정 미설정 시 ID를 비우고 PASS에 원격 메인 암호를 입력하세요. 모델을 비우거나 auto를 선택하면 원격 라우터가 모델과 GPU를 선택합니다.</p>
      <input id="target_id" type="hidden">
    </div>
    <div id="duplicateNotice" class="notice"></div>
    <table><thead><tr><th>상태</th><th>API 번호</th><th>LLM</th><th>주소</th><th>모델</th><th>GPU</th><th>Queue</th><th>처리 수</th><th>동작시간</th><th>응답</th><th>관리</th></tr></thead><tbody id="targetRows"></tbody></table>
  </section>
  <section id="multiClient">
    <div class="test-toolbar">
      <h2 style="margin:0">Multi-connect Client</h2>
      <button type="button" onclick="refreshClients()">상태 새로고침</button>
      <span class="muted">원격 라우터에 직접 등록된 서버 · 10초마다 갱신</span>
    </div>
    <div id="clientGroups"></div>
  </section>
  <section id="service">
    <div class="grid" id="serviceMetrics"></div>
    <h3>현재 LLM 요청과 실행 GPU</h3>
    <p>이 라우터를 통과하는 요청의 대기·전처리·모델 실행 상태를 표시합니다. GPU는 라우터 선택 설정 기준이며, 서버 자동 선택의 실제 할당 GPU는 확인되지 않을 수 있습니다.</p>
    <div id="service_activity_status" role="status" aria-live="polite"></div>
    <div style="overflow:auto"><table><thead><tr><th>기능·단계</th><th>서버·GPU</th><th>실행 모델</th><th>상태</th><th>모델 시작</th><th>경과·큐 대기</th><th>요청 프롬프트</th></tr></thead><tbody id="service_activity_rows"></tbody></table></div>
    <h3>자동 라우팅 순서</h3>
    <p>실행·전처리·대기 요청이 없는 대상 중 1순위부터 선택합니다. 빈칸은 지정한 순위 뒤에 배치합니다. 모두 바쁘면 부하가 가장 낮은 대상을 선택하고 부하가 같으면 순위를 따릅니다. 모두 비우고 저장하면 기존 부하 기준으로 자동 선택합니다. 요청에서 직접 지정한 대상이 우선합니다.</p>
    <form id="routing_order" onsubmit="event.preventDefault();saveRoutingRanks()">
      <div style="overflow:auto"><table><thead><tr><th>순위</th><th>대상</th><th>모델</th><th>GPU</th><th>서버 주소</th></tr></thead><tbody id="routing_rank_rows"></tbody></table></div>
      <button class="primary" type="submit" id="routing_save" disabled>순위 저장</button>
      <button type="button" onclick="loadRoutingRanks()">저장된 순위 불러오기</button>
      <span id="routing_feedback" role="status"></span>
    </form>
    <details><summary>모델 전환 기록 (최근 50건)</summary>
      <div id="service_failovers" style="max-height:380px;overflow:auto"></div>
    </details>
    <h3>처리 시간 기준 추천 순위</h3>
    <p class="model-status">최근 종료된 요청 50건 중 성공한 모델 호출만 집계합니다. 큐 대기와 전처리는 제외합니다. 점수는 가장 짧은 평균 시간 ÷ 해당 평균 시간 × 100입니다. 요청 길이와 작업 종류에 따라 달라지며 추천 점수는 직접 저장한 순위에 영향을 주지 않습니다.</p>
    <div style="overflow:auto"><table><thead><tr><th>순위</th><th>점수</th><th>모델</th><th>GPU</th><th>서버 주소</th><th>성공 건수</th><th>평균 시간</th><th>누적 시간</th></tr></thead><tbody id="service_priorities"></tbody></table></div>
    <h3>LLM 기능 리스트</h3><table><thead><tr><th>기능</th><th>설명</th><th>처리 중</th><th>대기</th></tr></thead><tbody id="service_feature_rows"></tbody></table>
    <details><summary>최근 완료·오류 요청 (최대 50건)</summary><div id="service_activity_recent"></div></details>
    <h3>모델 동작 상태</h3>
    <table>
      <thead>
        <tr><th>LLM</th><th>주소</th><th>모델</th><th>동작 상태</th><th>Active</th><th>Pending prompts</th><th>최근 응답</th><th>최근 확인</th></tr>
      </thead>
      <tbody id="serviceTargetRows"></tbody>
    </table>
    <h3>클라이언트 요청 상태</h3>
    <table><thead><tr><th>클라이언트</th><th>요청 prompt 수</th><th>초당 질의</th><th>최근 응답</th><th>최근 접속</th></tr></thead><tbody id="clientRows"></tbody></table>
  </section>
  <section id="local">
    <div class="grid" id="localMetrics"></div>
    <h3>LLM Routing WebDAV 전송</h3>
    <div class="test-toolbar">
      <button onclick="testWebdavSettings()">WebDAV 설정 확인</button>
    </div>
    <pre id="webdavStatus"></pre>
    <h3>GPU 상태</h3><pre id="gpuStatus"></pre>
    <h3>접근 로그</h3><pre id="accessLog"></pre>
  </section>
  <section id="test">
    <div class="panel">
      <select id="test_target"></select>
      <div id="connection_test" class="connection-status" role="status" aria-live="polite">모델·GPU 연결 확인 중...</div>
      <div class="model-row">
        <label for="test_model">사용할 모델
          <select id="test_model" disabled><option value="">서버를 먼저 선택하세요</option></select>
        </label>
        <button type="button" onclick="loadPromptTestModels(true)">모델 목록 새로고침</button>
      </div>
      <div id="test_model_status" class="model-status" role="status"></div>
      <textarea id="test_prompt" placeholder="전송할 prompt">다른 내용 없이 ok 만 회신</textarea>
      <div id="test_paste_zone" class="clipboard-image-drop" tabindex="0">클릭 후 Ctrl+V / Cmd+V로 캡처 이미지를 붙여넣으세요. 프롬프트 입력란에서도 붙여넣을 수 있습니다.</div>
      <label for="test_memory_user_id">기억 ID (같은 ID로 저장한 할 일을 조회합니다)</label>
      <input id="test_memory_user_id" placeholder="비워 두면 이 브라우저의 기억 ID를 자동 생성합니다">
      <small>기억해 내일 보고서 제출 · 기억내용 (요약) · 기억검색 검색어 · 기억킬 보고서 (삭제 전 확인). 기억은 서버에 저장되어 재시작 후에도 유지됩니다.</small>
      <label for="test_files">PDF·HWPX·이미지·텍스트 첨부 (최대 10개, PDF 외 합계 20 MiB). 이미지 문서는 요청에 ‘문서’를 입력하세요.</label>
      <input id="test_files" type="file" multiple accept=".pdf,.hwpx,application/pdf,application/hwp+zip,.jpg,.jpeg,.png,.gif,image/png,image/jpeg,image/webp,image/gif,text/*,.txt,.md,.csv,.json,.log,.py,.js,.yaml,.yml">
      <button type="button" onclick="readPromptClipboard()">클립보드 이미지 가져오기</button>
      <button type="button" onclick="clearPromptAttachments()">첨부 모두 지우기</button>
      <div id="test_attachments" aria-live="polite"></div>
      <small>이미지와 위 프롬프트를 함께 전송합니다. 이미지는 비전 지원 모델을 선택하세요. 프롬프트가 비어 있으면 이미지 설명을 요청합니다. 첨부 원본은 대화 히스토리에 저장하지 않습니다.</small>
      <div class="test-toolbar">
        <button class="primary" onclick="sendPrompt()">전송</button>
        <button onclick="compareAllPrompts()">전체 모델 비교</button>
        <button onclick="clearPromptTest()">결과 지우기</button>
        <label class="check-row" title="모델 선택과 관계없이 서버에 대화 내용을 기억합니다.">
          <input id="test_remember_history" type="checkbox" onchange="togglePromptHistory()"> 대화 히스토리 기억
        </label>
        <button id="test_clear_history" onclick="clearPromptHistory()" disabled>백업 포함 전체 지우기</button>
        <small>대화 문맥 설정과 별도로 모델 호출은 관리자 히스토리에 기록됩니다.</small><span id="test_history_status" class="model-status">히스토리 사용 안 함</span>
        <div id="test_history_paths" class="history-paths">히스토리 파일 경로 확인 중...</div>
      </div>
    </div>
    <div class="test-metrics">
      <div class="metric"><div class="label">상태</div><div id="test_status" class="value">대기</div></div>
      <div class="metric"><div class="label">경과 시간</div><div id="test_elapsed" class="value">-</div></div>
      <div class="metric"><div class="label">응답 시간</div><div id="test_response_time" class="value">-</div></div>
      <div class="metric"><div class="label">선택 결과</div><div id="test_selected_target" class="value">-</div></div>
    </div>
    <div class="test-output">
      <div>
        <div class="markdown-header">
          <h3>회신</h3>
          <div class="markdown-toolbar">
            <button onclick="setMarkdownMode('test_answer','preview')">미리보기</button>
            <button onclick="setMarkdownMode('test_answer','source')">Markdown</button>
            <button onclick="copyMarkdown('test_answer')">복사</button>
          </div>
        </div>
        <div id="test_answer" class="response-box markdown-view"></div>
        <div id="test_search_photos"></div>
      </div>
      <div>
        <h3>원본 응답</h3>
        <pre id="test_result" class="response-box raw-view"></pre>
      </div>
    </div>
    <h3>전체 모델 비교</h3>
    <table><thead><tr><th>상태</th><th>LLM</th><th>모델</th><th>GPU</th><th>소요 시간</th><th>수신 내용</th></tr></thead><tbody id="compareRows"></tbody></table>
    <div class="target-list-bottom">
      <h3>자동 선택 대상 모델/GPU</h3>
      <div id="autoTargetSummary" class="model-status"></div>
      <table><thead><tr><th>LLM</th><th>주소</th><th>모델</th><th>GPU</th><th>Queue</th></tr></thead><tbody id="autoTargetRows"></tbody></table>
    </div>
  </section>
  <section id="history">
    <div class="panel">
      <label for="history_source">호출 경로</label>
      <select id="history_source" onchange="loadPromptHistoryPage(1)"><option value="">전체 LLM 호출</option><option value="web">웹 프롬프트</option><option value="telegram">텔레그램</option><option value="api">외부 API</option><option value="proxy">Ollama 프록시</option><option value="compare">모델 비교</option><option value="document_summary">문서 요약</option><option value="document_extract">문서 추출</option><option value="image_ocr">이미지 OCR</option><option value="memory_summary">기억 요약</option><option value="gcp">GCP</option><option value="bedrock">Bedrock</option><option value="pdf_summary">PDF 분할·통합</option><option value="legacy">웹 대화 기록 (기존 히스토리)</option></select>
      <p class="model-status">통합 기록은 기능 적용 이후 최근 10,000건입니다. 분할·재시도는 각각 표시하며 호출 경로와 작업 종류 양쪽에서 조회할 수 있습니다.</p>
      <div class="history-page-toolbar">
        <button id="history_prev" onclick="changePromptHistoryPage(-1)" disabled>이전</button>
        <span id="history_page_info" class="history-page-info">1 / 1 페이지</span>
        <button id="history_next" onclick="changePromptHistoryPage(1)" disabled>다음</button>
        <button onclick="loadPromptHistoryPage(promptHistoryPage)">새로고침</button>
        <span id="history_count_info" class="model-status">히스토리 확인 중...</span>
      </div>
      <div id="history_file_paths" class="history-paths">히스토리 파일 경로 확인 중...</div>
    </div>
    <div id="history_items" class="history-items" style="margin-top:14px"></div>
  </section>
  <section id="memory">
<div class="panel" style="margin-top:14px"><h3>해야 할 일 기억 보관 한도</h3><div class="form-grid"><label>기억 파일당 MiB<input id="memory_limit_max_file_bytes" type="number" min="0.0625" step="0.0625"></label><label>할 일 원문 전체 MiB (0: 무제한)<input id="memory_limit_total_text_bytes" type="number" min="0" step="1"></label></div>
<p>할 일 원문 전체 한도는 모든 기억 ID의 텍스트 합계이며 사진 OCR은 제외합니다. 한도를 넘으면 새 저장을 거절하고 기존 할 일을 자동 삭제하지 않습니다. 파일당 한도는 사진 OCR도 포함하는 각 분류의 기억 DB에 적용됩니다. 기존 파일보다 작게 낮추려면 먼저 확인 삭제로 파일 용량을 줄여야 합니다. 작은 파일과 빈 파일은 유지합니다. 변경할 때마다 접속 메인 암호를 다시 확인합니다.</p>
<button id="memory_limits_save" onclick="showStorageLimitPassword('memory')">한도 변경</button>
<button onclick="loadStorageLimits('memory')">현재 한도 조회</button>
<form id="memory_limits_confirm" hidden onsubmit="event.preventDefault();saveStorageLimits('memory')">
<label>접속 메인 암호<input id="memory_limits_password" type="password" autocomplete="current-password" required></label>
<button id="memory_limits_apply" type="submit">암호 확인·적용</button><button type="button" onclick="cancelStorageLimitPassword('memory')">취소</button></form>
<div id="memory_limits_status" role="status"></div></div>
<div class="panel">
  <div class="test-toolbar"><h3 style="margin:0">분류별 저장 현황</h3>
    <button type="button" onclick="loadCategoryUsage()">사용량 새로고침</button>
    <span id="category_usage_status" role="status"></span>
  </div>
  <div style="overflow-x:auto">
    <table id="category_usage_table" aria-label="분류별 저장 현황">
      <thead><tr><th>분류</th><th>DB 파일 경로</th><th>기억 / 개수 한도</th><th>DB</th>
        <th>사진 원본</th><th>OCR TXT</th><th>메타데이터</th><th>전체 사용량</th><th>한도 적용량 / 용량 한도</th></tr></thead>
      <tbody id="category_usage_body"></tbody>
    </table>
  </div>
  <p>전체 사용량은 분류별 DB와 사진·OCR TXT·메타데이터 파일 크기의 합입니다. 공통 인덱스와 백업은 제외합니다. 한도 적용량은 원문과 OCR 본문, 사진 원본만 합산합니다.</p>
  <h3>분류별 보관 한도</h3>
  <p>같은 분류의 모든 사용자에게 합산 적용합니다. 원문·OCR 텍스트와 사진 원본 용량을 합산하며 하위 분류는 별도로 설정합니다. 0은 무제한입니다. 한도를 초과하면 기존 기억을 유지하고 새 저장을 거절합니다.</p>
  <form onsubmit="event.preventDefault();saveCategoryLimits(this)">
    <div class="form-grid">
      <label>분류 경로<input id="category_path" list="category_paths" placeholder="미분류 (빈칸)" oninput="renderCategoryLimits()"></label>
      <datalist id="category_paths"></datalist>
      <label>최대 개수<input id="category_count" type="number" min="0" step="1" required></label>
      <label>최대 용량 (MiB)<input id="category_size" type="number" min="0" step="any" required></label>
      <label>접속 메인 암호<input type="password" name="password" autocomplete="current-password" required></label>
    </div>
    <button type="submit" id="category_apply" disabled>분류 한도 저장</button>
    <button type="button" onclick="loadCategoryLimits()">현재 한도 조회</button>
  </form>
  <div role="status" id="category_status"></div>
</div>
    <div class="panel">
      <div class="test-toolbar">
        <h3 style="margin:0">기억 DB 백업 및 복원</h3>
        <button type="button" id="backup_create" onclick="changeMemoryBackup(false)">지금 백업</button>
        <button type="button" id="backup_refresh" onclick="loadMemoryBackups()">목록 새로고침</button>
      </div>
      <p>모든 기억 ID의 DB, 원본 사진, OCR TXT, 메타데이터·보관 한도와 LLM 서버 목록·모델 우선순위를 함께 백업합니다. 서버 목록은 ZIP의 routing/에 포함되며 DB 복원 시 현재 서버 설정은 유지합니다. 복원 직전의 DB와 서버 목록도 자동 백업합니다. ZIP에는 서버 접속 암호가 포함될 수 있습니다.</p>
      <form onsubmit="event.preventDefault();changeMemoryBackup(true)">
        <label>백업 선택<select id="backup_choice" required onchange="showBackupPath()"></select></label>
        <p id="backup_path" style="overflow-wrap:anywhere"></p>
        <div class="test-toolbar">
          <label>접속 메인 암호<input id="backup_password" type="password" autocomplete="current-password" required></label>
          <button type="button" id="backup_download" disabled onclick="downloadMemoryBackup()">ZIP 다운로드</button>
          <button type="button" id="backup_delete" disabled onclick="changeMemoryBackup('delete')">선택한 백업 삭제</button>
          <button type="submit" id="backup_restore" disabled>선택한 백업으로 복원</button>
        </div>
      </form>
      <p role="status" id="backup_status"></p>
      <form onsubmit="event.preventDefault();uploadMemoryBackup()">
        <label>다운로드한 백업 ZIP<input id="backup_upload_file" type="file" accept=".zip,application/zip" required onchange="clearBackupUploadPreview()"></label>
        <label>복원 확인용 접속 메인 암호<input id="backup_upload_password" type="password" autocomplete="current-password" required></label>
        <button id="backup_upload_preview" type="button" onclick="previewMemoryBackup()">ZIP 미리보기</button>
        <pre id="backup_upload_info" style="white-space:pre-wrap" aria-live="polite">미리보기에서 생성 시각과 저장된 메모 수를 확인하세요.</pre>
        <button id="backup_upload_restore" type="submit" disabled>확인한 ZIP으로 복원</button>
        <fieldset><legend>LLM 설정만 선택 복원 (기억 DB 유지)</legend>
          <label><input id="backup_restore_servers" type="checkbox">LLM 서버 목록</label>
          <label><input id="backup_restore_priorities" type="checkbox">모델 우선순위</label>
          <button id="backup_upload_settings" type="button" onclick="uploadMemoryBackup(true)" disabled>선택한 LLM 설정 복원</button>
          <p>위 ZIP 미리보기 후 메인 암호를 다시 입력하세요. 현재 DB와 서버 설정을 자동 백업한 뒤 선택한 설정만 적용합니다. 처리 중인 요청은 기존 설정을 사용할 수 있습니다.</p>
        </fieldset>
        <small>최대 ZIP 2 GiB / 압축 해제 20 GiB. 검증 후 현재 DB를 자동 백업하고 모든 기억을 교체합니다.</small>
      </form>
    </div>
    <div class="panel">
      <div class="test-toolbar">
        <h3 style="margin:0">DB 코드 버전 및 마이그레이션 이력</h3>
        <select id="db_event" aria-label="DB 이력 유형" style="width:auto" onchange="loadDbHistory(1)">
          <option value="">전체 이력</option><option value="migration">마이그레이션</option>
          <option value="create">신규 생성</option><option value="validated">검증 완료</option><option value="restore">복원</option>
        </select>
        <button type="button" onclick="loadDbHistory(1)">이력 새로고침</button>
        <button type="button" id="db_prev" disabled onclick="loadDbHistory(dbHistoryPage-1)">이전</button>
        <span id="db_history_status" role="status"></span>
        <button type="button" id="db_next" disabled onclick="loadDbHistory(dbHistoryPage+1)">다음</button>
      </div>
      <div style="overflow-x:auto">
        <table id="db_versions" aria-label="DB 코드 버전 및 마이그레이션 이력">
          <thead><tr><th>작업</th><th>기록 일시 (KST)</th><th>DB 구조</th><th>코드 커밋</th>
            <th>커밋 일시 (KST)</th><th>Git 주소</th><th>서버 백업 경로</th></tr></thead>
          <tbody id="db_history_rows"></tbody>
        </table>
      </div>
      <p class="model-status">마이그레이션 행은 이전을 실행한 코드입니다. 검증 행은 최초 이전 백업을, 복원 행은 선택한 백업을 가리킵니다. 폴더 존재 여부는 조회 시점 기준입니다.</p>
    </div>
    <div class="panel">
      <h2 style="margin-top:0">기억 관리</h2>
      <p>텔레그램 사진 설명에 ‘기억해 명함’ 또는 ‘기억해 분류 업무/영수증’을 입력하세요. 아래 분류 필터에서 저장한 사진과 내용을 확인할 수 있습니다.</p>
      <label for="memory_filter">저장된 기억 ID별 조회</label>
      <select id="memory_filter" size="6" style="width:100%" onchange="browseMemories()"><option value="">전체 기억</option></select>
      <div class="test-toolbar"><button onclick="browseMemories(true)">전체 기억 보기</button>
        <button onclick="useMemoryFilter()" id="memory_use_filter" class="memory-write">선택한 ID 관리</button></div>
      <p class="model-status">목록에서 ID를 선택하면 아래에 해당 기억만 표시됩니다. 저장·요약·삭제는 아래 관리 ID에 적용됩니다.</p>
      <label for="memory_owner">관리할 기억 ID</label>
      <input id="memory_owner" placeholder="프롬프트 테스트와 같은 기억 ID" onchange="changeMemoryOwner()">
      <p class="model-status">기억해로 저장한 내용을 관리합니다. 대화 히스토리와 별도로 유지됩니다.</p>
      <form onsubmit="event.preventDefault();searchSavedMemories()">
        <label for="memory_search">관리 ID의 전체 분류 검색 · 텍스트, 사진 OCR, 명함</label>
        <div class="test-toolbar">
          <input id="memory_search" style="flex:1;min-width:180px" required placeholder="예: 베트남 또는 명함 홍길동">
          <button class="primary memory-write" type="submit">기억검색</button>
        </div>
      </form>
      <div id="memory_search_result" role="status" style="white-space:pre-wrap;overflow-wrap:anywhere"></div>
      <div id="memory_search_photos"></div>
      <label for="memory_content">기억할 내용</label>
      <textarea id="memory_content" placeholder="예: 내일 오전 10시 보고서 제출"></textarea>
      <small>분류 저장: 분류 업무/출장 오사카호텔 지급신청 (논문 또는 업무/출장: 한 단계·두 단계 지원). 분류 없이 저장하면 미분류입니다.</small>
      <div class="test-toolbar">
        <button class="primary memory-write" onclick="runMemoryAction('remember')">기억해 · 저장</button>
        <button class="memory-write" onclick="runMemoryAction('raw')">원본DB 기억내용 보기</button>
        <button class="memory-write" onclick="runMemoryAction('summary')">기억내용 요약</button>
        <button onclick="loadMemoryPage(memoryPage)">새로고침</button>
      </div>
      <div class="panel" style="margin-top:12px">
        <div class="markdown-header"><h3>원본DB 기억내용</h3><button type="button" onclick="copyMemoryOutput('memory_raw_output', this)">복사</button></div>
        <div id="memory_raw_owner" class="model-status"></div>
        <pre id="memory_raw_output" class="response-box memory-resizable" style="white-space:pre-wrap;overflow-wrap:anywhere" aria-live="polite">원본DB 기억내용 보기 버튼을 눌러 주세요.</pre>
        <div class="markdown-header"><h3>기억내용 요약</h3><button type="button" onclick="copyMemoryOutput('memory_summary_output', this)">복사</button></div>
        <div id="memory_summary_owner" class="model-status"></div>
        <div id="memory_summary_output" class="response-box markdown-view memory-resizable" aria-live="polite">기억내용 요약 버튼을 눌러 주세요.</div>
        <small>출력창 오른쪽 아래 모서리를 드래그하여 크기를 조절할 수 있습니다.</small>
      </div>
      <label for="memory_delete_query">삭제할 기억에 포함된 문구</label>
      <div class="test-toolbar">
        <input id="memory_delete_query" placeholder="예: 보고서">
        <button class="memory-write" onclick="runMemoryAction('delete_preview')">기억킬 · 찾아서 삭제</button>
      </div>
      <small>삭제 대상을 먼저 보여주고 확인을 받습니다. 전체 항목을 선택하려면 ‘전체’를 입력하세요.</small>
      <div id="memory_status" class="model-status" role="status" aria-live="polite">기억 탭을 열면 목록을 불러옵니다.</div>
      <div id="memory_result" class="response-box markdown-view" style="margin-top:12px"></div>
    </div>
    <div class="panel" style="margin-top:14px">
      <div class="history-page-toolbar">
        <label>유형 <select id="memory_kind" onchange="loadMemoryPage(1)">
          <option value="all">전체</option><option value="photo">사진</option><option value="text">텍스트</option><option value="pending">삭제 예정</option>
        </select></label>
        <label>분류 <select id="memory_category" onchange="loadMemoryPage(1)"><option value="">전체 분류</option><option value="미분류">미분류</option></select></label>
        <button class="memory-write" onclick="deleteMemorySelection()">선택한 TXT·OCR 삭제</button>
        <button class="memory-write" onclick="markMemorySelection()">선택한 TXT·OCR 삭제전 표시</button>
        <button class="memory-write" onclick="deletePendingMemoryContent()">삭제 예정 내용 삭제</button>
        <button class="memory-write" onclick="openBulkMemoryCategory()">선택한 TXT 분류 변경</button>
        <button class="memory-write" onclick="renameMemoryCategory()">선택한 분류 이름 변경</button>
        <span id="memory_selection_status" role="status"></span>
        <button id="memory_prev" onclick="loadMemoryPage(memoryPage - 1)" disabled>이전</button>
        <span id="memory_page_info" class="history-page-info">1 / 1 페이지</span>
        <button id="memory_next" onclick="loadMemoryPage(memoryPage + 1)" disabled>다음</button>
        <span id="memory_count_info" class="model-status">저장된 기억 확인 중...</span>
      </div>
      <div id="memory_bulk_category_panel" hidden>
        <label>변경할 분류<select id="memory_bulk_category" onchange="document.getElementById('memory_bulk_new_category').hidden = this.value !== '__new__'"></select></label>
        <input id="memory_bulk_new_category" placeholder="새 분류: 논문 또는 업무/출장" hidden>
        <button class="memory-write" onclick="applyBulkMemoryCategory()">선택한 TXT에 적용</button>
        <button class="memory-write" onclick="document.getElementById('memory_bulk_category_panel').hidden = true">취소</button>
        <small>현재 페이지에서 체크한 TXT만 변경합니다. OCR 항목은 지원하지 않습니다.</small>
      </div>
      <div id="memory_storage_info" class="history-paths"></div>
      <details style="margin-top:10px"><summary>저장 파일별 용량</summary><div id="memory_files" class="history-paths"></div></details>
    </div>
    <div id="memory_items" class="history-items" style="margin-top:14px"></div>
  </section>
  <section id="documents">
<div class="panel" style="margin-top:14px"><h3>문서 요약·추출 보관 한도</h3><div class="form-grid"><label>보관 건수<input id="documents_limit_result_limit" type="number" min="1" step="1"></label><label>TXT 파일당 MiB<input id="documents_limit_chunk_bytes" type="number" min="1" step="1"></label><label>TXT 전체 MiB<input id="documents_limit_text_limit" type="number" min="1" step="1"></label><label>원본 전체 MiB<input id="documents_limit_upload_limit" type="number" min="1" step="1"></label></div>
<p>한도를 낮추면 오래된 결과·원본부터 즉시 정리되며 복구할 수 없습니다. 큰 TXT는 새 한도에 맞춰 재분할합니다. 처리 중인 원본은 보호하며 그 용량보다 낮은 원본 한도는 적용하지 않습니다. 변경할 때마다 접속 메인 암호를 다시 확인합니다.</p>
<button id="documents_limits_save" onclick="showStorageLimitPassword('documents')">한도 변경</button>
<button onclick="loadStorageLimits('documents')">현재 한도 조회</button>
<form id="documents_limits_confirm" hidden onsubmit="event.preventDefault();saveStorageLimits('documents')">
<label>접속 메인 암호<input id="documents_limits_password" type="password" autocomplete="current-password" required></label>
<button id="documents_limits_apply" type="submit">암호 확인·적용</button><button type="button" onclick="cancelStorageLimitPassword('documents')">취소</button></form>
<div id="documents_limits_status" role="status"></div></div>
    <div class="panel">
      <h2>파일 요약·정보 추출</h2>
      <p>저장 원본 재사용: 파일 선택을 비우고 요청 내용에 파일명을 입력하세요. 같은 이름이 여러 개면 사용할 원본을 선택합니다.</p>
      <p>PDF·HWPX·이미지·UTF-8 텍스트 파일을 업로드해 요약하거나 원하는 정보를 추출합니다. 파일당 최대 20MiB입니다. 스캔 PDF·이미지에는 비전 모델이 필요합니다.</p>
      <div class="form-grid">
        <label>파일<input id="doc_file" type="file" accept=".pdf,.hwpx,.png,.jpg,.jpeg,.gif,.webp,.txt,.md,.csv,.json,.log,.yaml,.yml"></label>
        <label>작업<select id="doc_task"><option value="summary">전체 요약</option><option value="extract">정보 추출</option></select></label>
        <label>LLM 대상<select id="doc_target"><option value="">자동 선택</option></select></label>
        <label>모델 (비우면 기본값)<input id="doc_model" placeholder="서버에 설치된 모델 이름"></label>
        <label>호출 제한 시간 (초)<input id="doc_timeout" type="number" min="10" max="1800" value="180"></label>
      </div>
      <label>요약 조건 또는 추출할 항목<textarea id="doc_instruction" maxlength="12000" placeholder="예: 날짜, 담당자, 금액, 마감일을 표로 추출하고 근거 페이지를 표시해 주세요."></textarea></label>
      <div class="test-toolbar"><button id="doc_submit" class="primary" onclick="submitDocument()">업로드·처리 시작</button><button onclick="loadDocumentLibrary()">새로고침</button></div>
      <div id="doc_status" role="status" aria-live="polite"></div>
      <pre id="doc_progress" style="white-space:pre-wrap"></pre>
      <h3>처리 결과 <small id="doc_result_finished" style="font-weight:normal;color:var(--muted)"></small></h3><pre id="doc_result" style="white-space:pre-wrap;max-height:600px;overflow:auto"></pre>
    </div>
    <div class="panel" style="margin-top:14px">
      <h3>저장된 요약·추출 결과</h3>
      <p>위에서 설정한 보관 건수·TXT 용량·원본 용량 한도에 따라 오래된 결과와 원본부터 정리합니다. 처리 중인 원본은 보호합니다.</p>
      <div id="doc_storage" class="history-paths"></div>
      <div class="test-toolbar"><button id="doc_prev" onclick="loadDocumentPage(docPage-1)">이전</button><span id="doc_page"></span><button id="doc_next" onclick="loadDocumentPage(docPage+1)">다음</button></div>
      <div style="overflow:auto"><table><thead><tr><th>파일</th><th>작업</th><th>저장 시각</th><th>실행 시작</th><th>실행 종료</th><th>소요 시간</th><th>출력 토큰</th><th>사용 모델</th><th>GPU·서버</th><th>결과·원본</th></tr></thead><tbody id="doc_rows"></tbody></table></div>
      <h3>진행 중·실패 작업</h3><div id="doc_jobs"></div>
    </div>
  </section>
  <section id="telegram">
    <div class="panel"><h3>매일 할 일 알림</h3><p>허용 사용자로 등록한 뒤 봇과의 개인 채팅에서 <code>아침알림 켜기</code>를 보내세요. <code>기억해 보고서 제출</code>처럼 저장한 할 일을 아래 설정한 시각(KST, 기본 07:00)에 알려드립니다. <code>아침알림 상태</code>로 확인하고 <code>아침알림 끄기</code>로 해제합니다. 라우터와 텔레그램 수신이 실행 중이어야 하며, 그룹에서는 신청할 수 없습니다.</p></div>
    <div class="panel">
      <h2 style="margin-top:0">텔레그램 프롬프트</h2>
      <p>봇에 텍스트를 보내면 선택한 LLM의 응답을 같은 채팅으로 회신합니다. 기억해·기억내용·기억킬 명령도 사용할 수 있습니다.</p>
      <label class="check-row"><input id="telegram_enabled" type="checkbox"> 텔레그램 수신 사용</label>
      <p class="model-status">서버 시작·재시작 시 봇 토큰이 있으면 수신을 자동 시작합니다. 수신 중지는 현재 실행 중인 서버에 적용됩니다.</p>
      <label for="telegram_token">BotFather 봇 토큰</label>
      <input id="telegram_token" type="password" autocomplete="new-password" placeholder="비워 두면 저장된 토큰 유지">
      <div id="telegram_token_status" class="model-status"></div>
      <div class="form-grid" style="grid-template-columns:repeat(auto-fit,minmax(220px,1fr));margin-top:12px">
        <label>허용 채팅 ID (비워 두면 모든 채팅)<textarea id="telegram_chats" placeholder="개인 채팅 ID 또는 -100으로 시작하는 그룹 ID"></textarea></label>
        <label>라우팅 대상<select id="telegram_target"><option value="">자동 선택</option></select></label>
        <label>모델 (비워 두면 서버 기본값)<input id="telegram_model" placeholder="서버에 설치된 모델 이름"></label>
        <label>LLM 요청 제한 시간 (초)<input id="telegram_timeout" type="number" min="10" max="1800" value="180"></label>
        <label>매일 할 일 알림 시각 (KST)<input id="telegram_morning_reminder_time" type="time" step="60" value="07:00"><small>아침알림을 켠 모든 개인 채팅에 적용됩니다. 저장·적용을 누르면 반영됩니다.</small></label>
      </div>
      <div class="test-toolbar">
        <button class="primary telegram-write" onclick="saveTelegramSettings()">저장·적용</button>
        <button class="telegram-write" onclick="saveTelegramSettings(true)">수신 시작</button>
        <button class="telegram-write" onclick="stopTelegram()">수신 중지</button>
        <button class="telegram-write" onclick="testTelegramConnection()">저장된 토큰 연결 확인</button>
        <button onclick="loadTelegramSettings()">설정 새로고침</button>
      </div>
      <div id="telegram_action_status" class="model-status" role="status" aria-live="polite"></div>
    </div>
    <div class="panel" style="margin-top:14px">
      <h3 style="margin-top:0">허용 사용자 ID 관리</h3>
      <p>봇의 <code>/id</code> 회신에서 사용자 ID를 확인하세요. 추가·메모 수정·삭제는 바로 저장됩니다.</p>
      <div class="form-grid" style="grid-template-columns:repeat(auto-fit,minmax(220px,1fr));margin-top:12px">
        <label>사용자 ID<input id="telegram_user_id" inputmode="numeric" placeholder="예: 123456789"></label>
        <label>관리용 메모<textarea id="telegram_user_note" maxlength="1000" placeholder="예: 홍길동 · 개발 서버 테스트 담당"></textarea></label>
      </div>
      <small>메모는 최대 1,000자이며 LLM 프롬프트로 전송하지 않습니다.</small>
      <div class="test-toolbar">
        <button id="telegram_user_add" class="primary telegram-user-write" onclick="saveTelegramUser('add')">추가</button>
        <button id="telegram_user_update" class="telegram-user-write" onclick="saveTelegramUser('update')" disabled>메모 수정 저장</button>
        <button class="telegram-user-write" onclick="clearTelegramUserForm()">새 입력</button>
        <button onclick="loadTelegramUsers()">목록 새로고침</button>
        <span id="telegram_user_count" class="model-status">목록 확인 중...</span>
      </div>
      <div id="telegram_user_status" class="model-status" role="status" aria-live="polite"></div>
      <div style="overflow:auto"><table><thead><tr><th>사용자 ID</th><th>메모</th><th>관리</th></tr></thead>
        <tbody id="telegram_user_rows"></tbody></table></div>
    </div>
    <div class="panel" style="margin-top:14px">
      <h3 style="margin-top:0">연결 상태</h3>
      <div id="telegram_runtime" class="history-paths">설정 불러오는 중...</div>
      <div id="telegram_error" class="model-status" role="alert"></div>
      <a id="telegram_bot_link" target="_blank" rel="noopener noreferrer" hidden>텔레그램에서 봇 열기</a>
    </div>
    <div class="panel" style="margin-top:14px">
      <h3 style="margin-top:0">수신 메시지와 회신</h3>
      <div class="history-page-toolbar">
        <button id="telegram_history_prev" onclick="loadTelegramMessages(telegramHistoryPage - 1)" disabled>이전</button>
        <span id="telegram_history_page">1 / 1 페이지</span>
        <button id="telegram_history_next" onclick="loadTelegramMessages(telegramHistoryPage + 1)" disabled>다음</button>
        <button onclick="loadTelegramMessages(telegramHistoryPage)">수신 내역 새로고침</button>
        <span id="telegram_history_count" class="model-status">수신 내역 확인 중...</span>
      </div>
      <p class="model-status">웹에는 최근 300건만 표시합니다. 이전 기록은 파일당 최대 2MiB의 TXT로 보관하고, 전체 내역은 300MiB 한도에서 오래된 TXT부터 정리합니다.</p>
      <div id="telegram_history_storage" class="history-paths" style="margin-top:8px"></div>
      <details><summary>TXT 보관 파일</summary><div id="telegram_history_archives" class="history-paths"></div></details>
      <div id="telegram_messages" class="history-items" style="margin-top:12px"></div>
    </div>
    <div class="panel" style="margin-top:14px">
      <h3 style="margin-top:0">사진 기억 보관 한도</h3>
      <div class="grid">
        <label>보관 건수<input id="photo_limit_count" type="number" min="1" max="100000"></label>
        <label>TXT 파일당 MiB<input id="photo_limit_chunk" type="number" min="1" max="64"></label>
        <label>TXT 전체 MiB<input id="photo_limit_text" type="number" min="1" max="1048576"></label>
        <label>사진 원본 전체 MiB<input id="photo_limit_upload" type="number" min="1" max="104857600"></label>
      </div>
      <p>사진 보관소 전체에 적용됩니다. 한도를 낮추면 오래된 기억·TXT 또는 원본이 즉시 정리되며 복구할 수 없습니다. 처리 중 원본은 보호되며 다음 저장·조회 시 다시 정리합니다. 저장할 때마다 접속 메인 암호를 확인합니다.</p>
      <button id="photo_limits_save" onclick="showPhotoLimitPassword()">한도 변경</button>
      <button onclick="loadPhotoLimits()">현재 한도 조회</button>
      <form id="photo_limits_confirm" hidden onsubmit="event.preventDefault();savePhotoLimits()">
        <label>접속 메인 암호<input id="photo_limits_password" type="password" autocomplete="current-password" required></label>
        <button id="photo_limits_apply" type="submit">암호 확인·적용</button>
        <button type="button" onclick="cancelPhotoLimitPassword()">취소</button>
      </form>
      <div id="photo_limits_status" role="status"></div>
    </div>
    <div class="panel" style="margin-top:14px">
      <h3 style="margin-top:0">Telegram에서 테스트하기</h3>
      <p>사진 기억: 캡처·사진의 설명에 <code>기억해 영수증</code>을 입력하면 원본과 OCR 내용을 저장합니다. <code>기억사진</code> 또는 <code>기억사진 영수증</code>으로 10장씩 조회합니다. <code>기억사진 페이지 2</code>로 다음 페이지를 봅니다. 보관 한도는 위의 사진 기억 보관 한도에서 확인·조정합니다. <code>기억사진 삭제 검색어</code> 또는 <code>기억사진 원본삭제 검색어</code>는 확인 코드 승인 후 실행합니다. 이미지 지원 모델이 필요합니다.</p>
      <ol><li>BotFather에서 만든 봇 토큰을 저장하고 <strong>저장된 토큰 연결 확인</strong> → <strong>수신 시작</strong>을 누릅니다.</li>
        <li>위의 <strong>텔레그램에서 봇 열기</strong> 링크로 봇을 열고 <code>/id</code>를 보냅니다. 회신된 ID와 메모를 <strong>허용 사용자 ID 관리</strong>에 입력하고 <strong>추가</strong>를 누릅니다.</li>
        <li>봇에게 <code>/ask 다른 내용 없이 ok만 회신해 주세요</code>를 보내세요. 아래 형식의 회신과 이 페이지의 수신·회신 내역을 확인합니다.</li>
        <li>그룹에서는 <code id="telegram_group_example">@봇이름 질문</code>으로 요청합니다.</li>
        <li>파일에 설명(예: 내용 요약해주세요)을 붙여 보내고, OCR 확인에 <code>OCR 실행</code> 또는 <code>아니오</code>로 답하세요. 같은 사용자·채팅·토픽의 파일 요청에만 적용되며 독립 질문으로 LLM에 보내지 않습니다.</li>
        <li>오류 회신을 테스트하려면 <code>/unknown</code>을 보내세요. LLM 호출 없이 입력 오류를 회신하고 웹에도 표시합니다.</li>
        <li>기억 삭제는 미리보기에 표시된 <code>기억킬 확인 확인코드</code>를 보내 승인합니다.</li></ol>
      <p>회신 형식 예시</p><pre id="telegram_reply_example">라우터 IP: 서버 IP:포트\n봇: @봇이름\nLLM 주소: 선택된 모델 서버\n\nok</pre>
      <p>사용자 등록 전 질문은 등록 안내를 회신합니다. 허용되지 않은 채팅과 봇을 호출하지 않은 그룹 메시지는 웹에 제외 사유를 표시합니다.</p>
      <p>LLM 오류는 같은 채팅으로 회신합니다. Telegram 연결·전송 장애로 회신이 불가능하면 웹 오류와 전송 상태를 확인하세요.</p>
      <p>같은 토큰을 사용하는 기존 봇 프로세스는 중지해야 합니다. webhook이 있으면 연결 확인에 표시되며 자동으로 해제하지 않습니다.</p>
      <p>지원 입력: 텍스트·기억 명령·PDF·HWPX·이미지·UTF-8 텍스트 파일. 파일 전송 후 <code>OCR 실행</code> 또는 <code>아니오</code>로 답하세요. 60초 동안 응답이 없으면 OCR 지시 없이 원래 요청을 처리합니다. <code>취소</code>로 파일 요청을 취소할 수 있습니다. 파일은 최대 20 MiB, PDF가 20페이지를 넘으면 자동 분할 후 전체를 요약합니다. 봇의 <code>/id</code>에 표시되는 기억 ID를 기억 탭에 입력하면 같은 목록을 볼 수 있습니다.</p>
    </div>
  </section>
  <section id="ocr">
    <div class="panel">
      <h2 style="margin-top:0">이미지 OCR</h2>
      <p>클립보드의 스크린샷을 붙여넣거나 이미지 파일을 업로드하여 선택한 LLM에서 문자를 추출합니다.</p>
      <div class="ocr-grid">
        <div>
          <label for="ocr_target">OCR 실행 대상</label>
          <select id="ocr_target"></select>
          <div id="connection_ocr" class="connection-status" role="status" aria-live="polite">모델·GPU 연결 확인 중...</div>
          <div class="ocr-source-tabs" role="tablist" aria-label="OCR 이미지 입력 방식">
            <button class="ocr-source-tab active" data-ocr-source="ocr_clipboard_panel" type="button" role="tab" aria-selected="true">클립보드 스크린샷</button>
            <button class="ocr-source-tab" data-ocr-source="ocr_upload_panel" type="button" role="tab" aria-selected="false">이미지 파일 업로드</button>
          </div>
          <div id="ocr_clipboard_panel" class="ocr-source-panel active" role="tabpanel">
            <div id="ocr_paste_zone" class="ocr-paste-zone" tabindex="0">이 영역을 클릭한 뒤 Ctrl+V 또는 Cmd+V로 스크린샷을 붙여넣으세요.</div>
            <div class="test-toolbar">
              <button type="button" onclick="readOcrClipboard()">클립보드 이미지 가져오기</button>
              <button class="primary" type="button" onclick="runOcr()">붙여넣은 이미지 OCR 실행</button>
            </div>
          </div>
          <div id="ocr_upload_panel" class="ocr-source-panel" role="tabpanel">
            <label for="ocr_image">이미지 파일 선택</label>
            <input id="ocr_image" type="file" accept="image/*">
            <div class="test-toolbar">
              <button class="primary" type="button" onclick="runOcr()">업로드 이미지 OCR 실행</button>
            </div>
          </div>
          <div id="ocr_preview" class="ocr-preview">선택된 이미지가 없습니다.</div>
          <div id="ocr_status" class="model-status">대기</div>
        </div>
        <div>
          <label for="ocr_prompt">OCR 지시문</label>
          <textarea id="ocr_prompt">이미지에서 읽을 수 있는 모든 문자를 정확하게 추출해 주세요. 원문의 줄바꿈과 표 구조를 가능한 한 유지하고, 설명 없이 추출된 문자만 출력해 주세요.</textarea>
          <div class="markdown-header">
            <h3>OCR 결과</h3>
            <div class="markdown-toolbar">
              <button onclick="setMarkdownMode('ocr_result','preview')">미리보기</button>
              <button onclick="setMarkdownMode('ocr_result','source')">Markdown</button>
              <button onclick="copyMarkdown('ocr_result')">복사</button>
              <button onclick="clearOcr()">지우기</button>
            </div>
          </div>
          <div id="ocr_result" class="response-box markdown-view ocr-result"></div>
          <h3>원본 응답</h3>
          <pre id="ocr_raw_result"></pre>
        </div>
      </div>
    </div>
  </section>
  <section id="imagegen">
    <div class="panel">
      <h2>이미지 생성</h2>
      <div id="connection_imagegen" class="connection-status" role="status" aria-live="polite">모델·GPU 연결 확인 중...</div>
      <p>Mac의 FLUX 서버에서 그림을 생성하고 JPG로 내려받습니다. Qwen 대화 요청과 별도로 실행됩니다.</p>
      <label for="image_target">LLM 서버 주소</label>
      <select id="image_target"><option value="">등록 서버 선택</option></select>
      <button type="button" onclick="applyImageTarget()">주소 적용</button>
      <div class="form-grid">
        <label>이미지 생성 모델 IP<input id="image_host" placeholder="192.168.100.64"></label>
        <label>FLUX PORT<input id="image_port" type="number" value="26010"></label>
        <label>FLUX API Key<input id="image_key" type="password" autocomplete="new-password" placeholder="flux_api_key.conf 내용"></label>
        <button id="image_save" type="button" onclick="saveImageSettings()">연결 저장 및 확인</button>
      </div>
      <small>키는 라우터 서버에 저장합니다. 저장 후 빈칸으로 표시되며, 빈칸으로 다시 저장하면 기존 키를 유지합니다.</small>
      <div id="image_connection" class="model-status" role="status"></div>
      <label for="image_prompt">그릴 그림 설명</label>
      <textarea id="image_prompt" maxlength="4000" placeholder="예: 따뜻한 햇살 아래 한옥 마당에서 쉬는 고양이, 수채화 스타일"></textarea>
      <label class="check-row"><input id="image_continue" type="checkbox" checked onchange="saveImageTurns(); renderImageTurns()"> 이전 생성 그림·프롬프트 이어서 사용</label>
      <div id="image_reference" class="model-status"></div>
      <div class="form-grid">
        <label>너비<select id="image_width"><option>512</option><option>768</option><option>1024</option></select></label>
        <label>높이<select id="image_height"><option>512</option><option>768</option><option>1024</option></select></label>
        <label>Seed (비우면 랜덤)<input id="image_seed" type="number" min="0" max="4294967295"></label>
      </div>
      <p>기본 512×512 · 4비트 · 4단계 · 동시 생성 1개. 모델 다운로드 진행률은 Mac의 FLUX 실행 터미널에 표시됩니다. FLUX API ready 확인 후 연결하세요.</p>
      <button id="image_generate" type="button" class="primary" onclick="generateImage()">이미지 생성</button>
      <button id="image_resume" type="button" onclick="resumeImageJob()">최근 생성 확인</button>
      <button id="image_new" type="button" onclick="newImageConversation()">새 그림 대화 시작</button>
      <div id="image_status" class="model-status" role="status">대기</div>
      <div id="image_result" style="margin-top:16px"></div>
      <h3>그림 대화 이력</h3>
      <div id="image_turn_status" class="model-status">첫 그림을 생성한 뒤 수정할 내용을 입력하세요.</div>
      <div id="image_turns" class="grid"></div>
    </div>
  </section>
  <section id="gcp">
    <div class="panel">
      <h2 style="margin-top:0">Google AI Studio · Gemma 4</h2>
      <div id="connection_gcp" class="connection-status" role="status" aria-live="polite">모델·GPU 연결 확인 중...</div>
      <p>이 탭의 요청만 Google AI Studio로 전달되며 자동 LLM 라우팅 대상에는 포함되지 않습니다.</p>
      <div id="gcp_config_notice" class="notice"></div>
      <textarea id="gcp_test_prompt" placeholder="GCP Gemma 4로 전송할 프롬프트">Gemma 4 연결 테스트입니다. 정상 동작하면 OK라고 답변하세요.</textarea>
      <div class="test-toolbar">
        <button id="gcp_test_button" class="primary" onclick="sendGcpPrompt()">GCP 테스트 실행</button>
        <button onclick="clearGcpTest()">결과 지우기</button>
      </div>
    </div>
    <div class="test-metrics">
      <div class="metric"><div class="label">API Key</div><div id="gcp_key_status" class="value">확인 중</div></div>
      <div class="metric"><div class="label">모델</div><div id="gcp_model" class="value">-</div></div>
      <div class="metric"><div class="label">API base_url</div><div id="gcp_base_url" class="value">-</div></div>
      <div class="metric"><div class="label">상태</div><div id="gcp_test_status" class="value">대기</div></div>
      <div class="metric"><div class="label">응답 시간</div><div id="gcp_test_elapsed" class="value">-</div></div>
    </div>
    <div class="test-output">
      <div>
        <h3>회신</h3>
        <div id="gcp_test_answer" class="response-box markdown-view"></div>
      </div>
      <div>
        <h3>원본 응답</h3>
        <pre id="gcp_test_result" class="response-box raw-view"></pre>
      </div>
    </div>
  </section>
</main>
<script src="/connection_monitor.js"></script>
<script src="/pdf_prompt.js"></script>
<script src="/response_renderer.js"></script>
<script>
let state = {};
let selectedTestTargetId = localStorage.getItem('llmRoutingTestTargetId') || '';
let testModelLookupKey = null;
let testModelLookupSequence = 0;
let imageTurns = [];
let imageParentId = '';
let imageConversationServer = '';
let imageConversationBusy = false;
let ocrImageFile = null;
let promptTestHistory = [];
let promptTestHistoryCounts = {current_count:0, current_limit:1000, backup_count:0, backup_limit:9000, total_count:0, total_limit:10000};
let promptHistoryPage = 1;
let promptHistoryTotalPages = 1;
for (const btn of document.querySelectorAll('nav button')) {
  btn.onclick = () => {
    document.querySelectorAll('nav button').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('section').forEach(s => s.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById(btn.dataset.tab).classList.add('active');
    if (btn.dataset.tab === 'imagegen') loadImageSettings();
    if (btn.dataset.tab === 'history') loadPromptHistoryPage(promptHistoryPage);
    if (btn.dataset.tab === 'memory') { openMemoryTab(); loadMemoryBackups(); loadDbHistory(1); loadStorageLimits('memory'); loadCategoryLimits(); }
    if (btn.dataset.tab === 'telegram') loadTelegramSettings();
    if (btn.dataset.tab === 'documents') { loadDocumentLibrary(); loadStorageLimits('documents'); }
    if (btn.dataset.tab === 'multiClient') refreshClients();
    if (btn.dataset.tab === 'service') { loadServiceActivity(); loadRoutingRanks(); }
  };
}
function esc(v) { return String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function inlineMarkdown(text) {
  return ResponseRenderer.inline(String(text), inlineMarkdownText, esc);
}
function inlineMarkdownText(text) {
  return esc(text)
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\\*\\*([^*]+)\\*\\*/g, '<strong>$1</strong>')
    .replace(/~~([^~]+)~~/g, '<del>$1</del>')
    .replace(/(^|[^*])\\*([^*]+)\\*/g, '$1<em>$2</em>')
    .replace(/\\[([^\\]]+)\\]\\((https?:\\/\\/[^\\s)]+|mailto:[^\\s)]+)\\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
}
function renderMarkdown(text) {
  const lines = String(text || '').split(/\\r?\\n/);
  const html = [];
  let inCode = false;
  let codeLines = [];
  let codeLanguage = '';
  let listType = '';
  function closeList() {
    if (listType) {
      html.push(`</${listType}>`);
      listType = '';
    }
  }
  function tableCells(line) {
    return line.trim().replace(/^\\||\\|$/g, '').split('|').map(cell => cell.trim());
  }
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    const fence = line.trim().match(/^```\\s*([\\w+-]*)/);
    if (fence) {
      if (inCode) {
        html.push(ResponseRenderer.codeBlock(codeLanguage, codeLines.join('\\n'), esc));
        codeLines = [];
        codeLanguage = '';
        inCode = false;
      } else {
        closeList();
        inCode = true;
        codeLanguage = fence[1] || '';
      }
      continue;
    }
    if (inCode) {
      codeLines.push(line);
      continue;
    }
    const heading = line.match(/^(#{1,6})\\s+(.+)$/);
    if (heading) {
      closeList();
      html.push(`<h${heading[1].length}>${inlineMarkdown(heading[2])}</h${heading[1].length}>`);
      continue;
    }
    if (/^\\s*([-*_])(?:\\s*\\1){2,}\\s*$/.test(line)) {
      closeList();
      html.push('<hr>');
      continue;
    }
    if (line.includes('|') && index + 1 < lines.length && /^\\s*\\|?\\s*:?-{3,}/.test(lines[index + 1])) {
      closeList();
      const headers = tableCells(line);
      html.push(`<table><thead><tr>${headers.map(cell => `<th>${inlineMarkdown(cell)}</th>`).join('')}</tr></thead><tbody>`);
      index += 2;
      while (index < lines.length && lines[index].includes('|') && lines[index].trim()) {
        const cells = tableCells(lines[index]);
        html.push(`<tr>${cells.map(cell => `<td>${inlineMarkdown(cell)}</td>`).join('')}</tr>`);
        index += 1;
      }
      html.push('</tbody></table>');
      index -= 1;
      continue;
    }
    const listItem = line.match(/^\\s*([-*+] |\\d+\\. )(.+)$/);
    if (listItem) {
      const nextListType = /^\\d/.test(listItem[1]) ? 'ol' : 'ul';
      if (listType !== nextListType) {
        closeList();
        html.push(`<${nextListType}>`);
        listType = nextListType;
      }
      const task = listItem[2].match(/^\\[([ xX])\\]\\s+(.+)$/);
      html.push(task
        ? `<li class="task-item"><input type="checkbox" disabled${task[1].toLowerCase() === 'x' ? ' checked' : ''}> ${inlineMarkdown(task[2])}</li>`
        : `<li>${inlineMarkdown(listItem[2])}</li>`);
      continue;
    }
    closeList();
    const quote = line.match(/^>\\s?(.*)$/);
    if (quote) {
      html.push(`<blockquote><p>${inlineMarkdown(quote[1])}</p></blockquote>`);
      continue;
    }
    if (!line.trim()) {
      continue;
    } else {
      html.push(`<p>${inlineMarkdown(line)}</p>`);
    }
  }
  if (inCode) {
    html.push(ResponseRenderer.codeBlock(codeLanguage, codeLines.join('\\n'), esc));
  }
  closeList();
  return html.join('');
}
function setMarkdownContent(id, text) {
  const element = document.getElementById(id);
  element.dataset.markdown = String(text || '');
  element.classList.remove('source-mode');
  element.innerHTML = renderMarkdown(element.dataset.markdown);
  void ResponseRenderer.hydrate(element);
}
function setMarkdownMode(id, mode) {
  const element = document.getElementById(id);
  const markdown = element.dataset.markdown || '';
  if (mode === 'source') {
    element.classList.add('source-mode');
    element.textContent = markdown;
  } else {
    element.classList.remove('source-mode');
    element.innerHTML = renderMarkdown(markdown);
    void ResponseRenderer.hydrate(element);
  }
}
async function copyMarkdown(id) {
  const markdown = document.getElementById(id).dataset.markdown || '';
  await navigator.clipboard.writeText(markdown);
}
async function copyMemoryOutput(id, button) {
  const output = document.getElementById(id);
  const text = output.dataset.markdown ?? output.textContent;
  try {
    if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text);
    else {
      const field = document.createElement('textarea');
      field.value = text;
      field.style.cssText = 'position:fixed;left:-9999px;top:0';
      document.body.append(field);
      try {
        field.select();
        if (!document.execCommand('copy')) throw new Error('복사 권한이 없습니다.');
      } finally { field.remove(); button.focus(); }
    }
    button.textContent = '복사 완료';
  } catch (_err) { button.textContent = '복사 실패 · 직접 선택해 주세요'; }
  window.setTimeout(() => { button.textContent = '복사'; }, 2500);
}
function setAnswer(text) {
  document.getElementById('test_search_photos').innerHTML = '';
  setMarkdownContent('test_answer', text);
}
let restartPending = false;
async function restartFetch(path) {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 3000);
  try {
    const response = await fetch(path, {cache:'no-store', signal:controller.signal});
    return response.ok ? await response.json() : null;
  } finally { window.clearTimeout(timer); }
}
async function waitForRouterRestart(instanceId) {
  const deadline = Date.now() + 300000;
  for (let attempt = 0; attempt < 180 && Date.now() < deadline; attempt++) {
    const health = await restartFetch('/health').catch(() => null);
    if (health?.ok && health.instance_id && health.instance_id !== instanceId) {
      document.getElementById('restart_status').textContent = '재시작 완료. 페이지를 다시 불러옵니다.';
      window.location.reload();
      return;
    }
    const status = await restartFetch('/api/server/restart').catch(() => null);
    if (status?.phase === 'failed')
      throw new Error([status.error, status.output, `로그: ${status.log_path}`].filter(Boolean).join('\\n'));
    const phases = {pulling:'git pull 실행 중...', checking:'실행 파일 확인 중...', restarting:'서버 재시작 중...'};
    document.getElementById('restart_status').textContent = phases[status?.phase] || '서버에 다시 연결하는 중...';
    await new Promise(resolve => window.setTimeout(resolve, 1500));
  }
  throw new Error('재시작 확인 시간이 초과되었습니다. logs/restart.log와 서버 실행 로그를 확인하세요.');
}
async function restartRouter() {
  if (restartPending) return;
  restartPending = true;
  document.getElementById('restart_router').disabled = true;
  document.getElementById('restart_status').textContent = '업데이트와 재시작을 요청합니다...';
  try {
    const data = await api('/api/server/restart', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
    await waitForRouterRestart(data.instance_id);
  } catch (err) {
    document.getElementById('restart_status').textContent = `재시작 실패: ${String(err.message || err).slice(-1000)}`;
  } finally {
    restartPending = false;
    document.getElementById('restart_router').disabled = false;
  }
}
let telegramBusy = false;
let telegramRefreshTimer = null;
let telegramSettingsSequence = 0;
let telegramHistoryPage = 1;
let telegramHistorySequence = 0;
let telegramHistoryRevision = '';
let telegramUsers = [];
let telegramUsersVersion = null;
let telegramUserEditingId = '';
let telegramUserBusy = false;
let telegramUsersSequence = 0;
function maskedTelegramId(value) {
  const digits = String(value ?? '').replace(/^-/, '');
  return '***' + (digits.length > 4 ? digits.slice(-4) : '');
}
function renderTelegramUsers(users, version) {
  if (version != null && telegramUsersVersion != null && BigInt(version) < BigInt(telegramUsersVersion)) return;
  if (version != null) telegramUsersVersion = String(version);
  telegramUsers = users;
  document.getElementById('telegram_user_count').textContent = `허용 사용자 ${users.length}명`;
  document.getElementById('telegram_user_rows').innerHTML = users.map((user,index) =>
    `<tr><td>${esc(maskedTelegramId(user.user_id))}</td><td><div class="history-content">${esc(user.note || '')}</div></td><td>
      <button class="telegram-user-write" data-telegram-user-edit="${index}" ${telegramUserBusy ? 'disabled' : ''}>메모 수정</button>
      <button class="telegram-user-write" data-telegram-user-delete="${index}" ${telegramUserBusy ? 'disabled' : ''}>삭제</button>
    </td></tr>`).join('') || '<tr><td colspan="3">허용 사용자가 없습니다. /id로 확인한 사용자 ID를 추가하세요.</td></tr>';
}
function setTelegramUserBusy(busy) {
  telegramUserBusy = busy;
  document.getElementById('telegram_user_id').disabled = busy;
  document.getElementById('telegram_user_note').disabled = busy;
  document.querySelectorAll('#telegram .telegram-user-write').forEach(button => {button.disabled = busy;});
  document.getElementById('telegram_user_update').disabled = busy || !telegramUserEditingId;
  document.getElementById('telegram_user_add').disabled = busy || Boolean(telegramUserEditingId);
}
function clearTelegramUserForm() {
  if (telegramUserBusy) return;
  telegramUserEditingId = '';
  document.getElementById('telegram_user_id').value = '';
  document.getElementById('telegram_user_id').readOnly = false;
  document.getElementById('telegram_user_note').value = '';
  setTelegramUserBusy(false);
}
function editTelegramUser(userId) {
  if (telegramUserBusy) return;
  const user = telegramUsers.find(user => user.user_id === userId);
  if (!user) return;
  telegramUserEditingId = userId;
  document.getElementById('telegram_user_id').value = maskedTelegramId(userId);
  document.getElementById('telegram_user_id').readOnly = true;
  document.getElementById('telegram_user_note').value = user.note || '';
  document.getElementById('telegram_user_status').textContent = `${maskedTelegramId(userId)}의 메모를 수정합니다.`;
  setTelegramUserBusy(false);
  document.getElementById('telegram_user_note').focus();
}
async function loadTelegramUsers() {
  const sequence = ++telegramUsersSequence;
  try {
    const data = await api('/api/telegram/users');
    if (sequence === telegramUsersSequence) renderTelegramUsers(data.users, data.version);
  } catch (err) { document.getElementById('telegram_user_status').textContent = `목록 조회 실패: ${err.message || err}`; }
}
async function mutateTelegramUser(payload) {
  if (telegramUserBusy) return false;
  ++telegramUsersSequence;
  setTelegramUserBusy(true);
  document.getElementById('telegram_user_status').textContent = '저장 중...';
  try {
    const data = await api('/api/telegram/users', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
    renderTelegramUsers(data.users, data.version);
    document.getElementById('telegram_user_status').textContent = data.message || '저장했습니다.';
    return true;
  } catch (err) {
    document.getElementById('telegram_user_status').textContent = `처리 실패: ${err.message || err}`;
    return false;
  } finally { setTelegramUserBusy(false); }
}
async function saveTelegramUser(action) {
  const userId = action === 'update' ? telegramUserEditingId : document.getElementById('telegram_user_id').value.trim();
  const note = document.getElementById('telegram_user_note').value;
  if (!/^0*[1-9]\\d*$/.test(userId)) { document.getElementById('telegram_user_status').textContent = '숫자로 된 사용자 ID 하나를 입력하세요.'; return; }
  if (note.length > 1000) { document.getElementById('telegram_user_status').textContent = '메모는 최대 1,000자입니다.'; return; }
  if (await mutateTelegramUser({action, user_id:userId, note})) clearTelegramUserForm();
}
async function deleteTelegramUser(userId) {
  if (await mutateTelegramUser({action:'delete', user_id:userId})) {
    if (telegramUserEditingId === userId) clearTelegramUserForm();
  }
}
document.getElementById('telegram_user_rows').addEventListener('click', event => {
  const edit = event.target.closest('[data-telegram-user-edit]');
  const remove = event.target.closest('[data-telegram-user-delete]');
  if (edit) editTelegramUser(telegramUsers[edit.dataset.telegramUserEdit].user_id);
  else if (remove) deleteTelegramUser(telegramUsers[remove.dataset.telegramUserDelete].user_id);
});
function renderTelegramStatus(data) {
  const names = {disabled:'중지', waiting_token:'봇 토큰 설정 대기', starting:'시작 중', polling:'수신 대기', generating:'LLM 응답 생성 중', error:'오류'};
  const ids = data.allowed_user_ids || [];
  const botId = data.bot_id ? maskedTelegramId(data.bot_id) : (data.token_configured ? '확인 전' : '미설정');
  document.getElementById('telegram_runtime').textContent =
    `${names[data.status] || data.status || '중지'} · 봇 ${data.bot_username ? '@' + data.bot_username : '-'} · Bot ID ${botId}\\n` +
    `허용 사용자 ${ids.length}명 · ID ${ids.map(maskedTelegramId).join(', ') || '-'}\\n` +
    `프롬프트 처리 ${data.received || 0}건 · 메시지 전송 ${data.replied || 0}건 · 차단 ${data.rejected || 0}건\\n` +
    `${data.id_only ? '허용 사용자 ID 미등록: /id와 사용법 안내만 회신합니다.' : '허용 사용자에게 프롬프트 회신'}\\n` +
    `최근 처리: ${data.last_activity || '-'}`;
  document.getElementById('telegram_runtime').textContent += `\\n라우터 IP: ${data.router_ip || '확인 불가'}${data.router_port ? ':' + data.router_port : ''}`;
  document.getElementById('telegram_error').textContent = data.last_error || '';
  const username = data.bot_username || '';
  const link = document.getElementById('telegram_bot_link');
  link.hidden = !/^[A-Za-z0-9_]+$/.test(username);
  if (!link.hidden) {
    link.href = `https://t.me/${username}`;
    link.textContent = `텔레그램에서 @${username} 열기`;
  }
  document.getElementById('telegram_group_example').textContent = `@${username || '봇이름'} 질문`;
  document.getElementById('telegram_reply_example').textContent =
    `라우터 IP: ${data.router_ip || '서버 IP'}${data.router_port ? ':' + data.router_port : ''}\\n봇: @${username || '봇이름'}\\nLLM 주소: 선택된 모델 서버\\n\\nok`;
  if (data.allowed_users || data.allowed_user_ids)
    renderTelegramUsers(data.allowed_users || data.allowed_user_ids.map(user_id => ({user_id, note:''})), data.allowed_users_version);
}
function renderTelegramMessages(data) {
  telegramHistoryPage = Number(data.page || 1);
  telegramHistoryRevision = data.revision || '';
  document.getElementById('telegram_history_page').textContent = `${telegramHistoryPage} / ${data.total_pages || 1} 페이지`;
  document.getElementById('telegram_history_prev').disabled = telegramHistoryPage <= 1;
  document.getElementById('telegram_history_next').disabled = telegramHistoryPage >= Number(data.total_pages || 1);
  document.getElementById('telegram_history_count').textContent = `웹 수신 ${data.total_count || 0}건 · 최근 최대 ${data.limit || 300}건`;
  const archives = data.archive_files || [];
  const mib = bytes => (Number(bytes || 0) / 1048576).toFixed(2);
  document.getElementById('telegram_history_storage').textContent =
    `웹 기록 ${mib(data.file_bytes)} MiB · TXT ${archives.length}개 / ${mib(data.archive_bytes)} MiB · 전체 ${mib(data.total_bytes ?? data.file_bytes)} / ${mib(data.total_limit || 314572800)} MiB · 자동 정리 ${data.pruned_files || 0}개`;
  document.getElementById('telegram_history_archives').textContent =
    `보관 폴더: ${data.archive_path || '-'}\\n파일당 최대 ${mib(data.archive_file_limit || 2097152)} MiB\\n` +
    (archives.map(file => `${file.name}: ${Number(file.bytes).toLocaleString()} B`).join('\\n') || '아직 TXT 보관 파일이 없습니다.');
  const states = {received:'수신', processing:'처리 중', reply_pending:'회신 대기', replying:'분할 회신 중', replied:'회신 완료', awaiting_ocr:'OCR 확인 대기', ocr_confirmation:'OCR 확인 응답', cancelled:'요청 취소', awaiting_file:'저장 원본 선택 대기', file_selection:'원본 선택 응답', error:'오류', rejected:'허용 안 됨', ignored:'처리 제외'};
  const delivery = {pending:'전송 대기', partial:'일부 전송', sent:'전송 완료', retrying:'전송 재시도', failed:'전송 실패', cancelled:'전송 취소', interrupted:'처리 중단'};
  document.getElementById('telegram_messages').innerHTML = (data.items || []).map(item =>
    `<article class="history-item"><div class="history-item-header">
      <strong>${esc(states[item.status] || item.status)}</strong><span>${esc(delivery[item.delivery_status] || '')}</span>
      <span>${esc(new Date(item.received_at).toLocaleString())}</span>
      <span>${esc(item.user_name && item.user_name !== String(item.user_id) ? item.user_name : '사용자')} (${esc(maskedTelegramId(item.user_id))})</span>
      <span>채팅 ${esc(maskedTelegramId(item.chat_id))} · 토픽 ${esc(item.thread_id || 0)}</span>
      <span>봇 @${esc(item.bot_username || '-')}</span></div>
      <div class="history-content telegram-message-content">${esc(item.text || '')}</div>
      ${item.acknowledgement ? `<div class="history-content telegram-message-content">접수 안내 (${esc(delivery[item.acknowledgement_status] || item.acknowledgement_status || '')}): ${esc(item.acknowledgement)}</div>` : ''}
      ${item.acknowledgement_error ? `<div class="error">접수 안내 전송 오류: ${esc(item.acknowledgement_error)}</div>` : ''}
      ${item.response ? `<details><summary>회신 보기${item.response_truncated ? ' (일부 미리보기)' : ''}</summary><div class="history-content telegram-message-content">${esc(item.response)}</div></details>` : ''}
      ${item.error ? `<div class="error">처리 오류: ${esc(item.error)}</div>` : ''}
      ${item.delivery_error ? `<div class="error">전송 오류: ${esc(item.delivery_error)}</div>` : ''}
    </article>`).join('') || '<div class="model-status">아직 수신된 메시지가 없습니다. 봇에게 /id 또는 테스트 문장을 보내세요.</div>';
}
async function loadTelegramMessages(page = 1) {
  telegramHistoryPage = Math.max(1, Number(page || 1));
  const sequence = ++telegramHistorySequence;
  try {
    const data = await api(`/api/telegram/messages?page=${telegramHistoryPage}`);
    if (sequence === telegramHistorySequence) renderTelegramMessages(data);
  } catch (err) {
    if (sequence === telegramHistorySequence)
      document.getElementById('telegram_history_count').textContent = `수신 내역 조회 실패: ${err.message || err}`;
  }
}
function applyTelegramSettings(data) {
  document.getElementById('telegram_enabled').checked = Boolean(data.enabled);
  document.getElementById('telegram_token').value = '';
  document.getElementById('telegram_token_status').textContent = data.token_configured ? '토큰 저장됨 · 토큰은 화면에 다시 표시하지 않습니다.' : '토큰을 저장하세요.';
  document.getElementById('telegram_chats').value = (data.allowed_chat_ids || []).join('\\n');
  const targets = (state.targets || []).filter(target => target.enabled !== false);
  const select = document.getElementById('telegram_target');
  select.innerHTML = '<option value="">자동 선택</option>' + targets.map(target =>
    `<option value="${esc(target.id)}">${esc(target.name || target.id)} · ${esc(target.model || '기본 모델')}</option>`).join('');
  if (data.target_id && !targets.some(target => target.id === data.target_id))
    select.innerHTML += `<option value="${esc(data.target_id)}">${esc(data.target_id)} · 등록 상태 확인 필요</option>`;
  select.value = data.target_id || '';
  document.getElementById('telegram_model').value = data.model || '';
  document.getElementById('telegram_timeout').value = data.request_timeout || 180;
  document.getElementById('telegram_morning_reminder_time').value = data.morning_reminder_time || '07:00';
  renderTelegramStatus(data);
}
async function refreshTelegramStatus() {
  try {
    const data = await api('/api/telegram');
    renderTelegramStatus(data);
    if (data.history_revision && data.history_revision !== telegramHistoryRevision) await loadTelegramMessages(telegramHistoryPage);
  }
  catch (err) { document.getElementById('telegram_error').textContent = err.message || String(err); }
}
async function loadTelegramSettings() {
  if (telegramBusy) return;
  const sequence = ++telegramSettingsSequence;
  try {
    const data = await api('/api/telegram');
    if (sequence === telegramSettingsSequence) {
      applyTelegramSettings(data);
      await loadTelegramMessages(1);
      await loadPhotoLimits();
    }
    if (!telegramRefreshTimer) telegramRefreshTimer = window.setInterval(() => {
      if (document.getElementById('telegram').classList.contains('active') && !telegramBusy) refreshTelegramStatus();
    }, 5000);
  } catch (err) { document.getElementById('telegram_action_status').textContent = err.message || String(err); }
}
async function telegramAction(path, payload) {
  if (telegramBusy) return;
  telegramBusy = true;
  ++telegramSettingsSequence;
  document.querySelectorAll('#telegram .telegram-write').forEach(button => {button.disabled = true;});
  document.getElementById('telegram_action_status').textContent = '처리 중...';
  try {
    const data = await api(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
    if (path.endsWith('/settings')) applyTelegramSettings(data);
    document.getElementById('telegram_action_status').textContent = data.message || '설정을 적용했습니다.';
  } catch (err) {
    document.getElementById('telegram_action_status').textContent = `처리 실패: ${err.message || err}`;
  } finally {
    telegramBusy = false;
    document.querySelectorAll('#telegram .telegram-write').forEach(button => {button.disabled = false;});
  }
}
async function saveTelegramSettings(enabled) {
  const payload = {
    enabled:typeof enabled === 'boolean' ? enabled : document.getElementById('telegram_enabled').checked,
    bot_token:document.getElementById('telegram_token').value.trim(),
    allowed_chat_ids:document.getElementById('telegram_chats').value,
    target_id:document.getElementById('telegram_target').value,
    model:document.getElementById('telegram_model').value.trim(),
    request_timeout:Number(document.getElementById('telegram_timeout').value || 180),
    morning_reminder_time:document.getElementById('telegram_morning_reminder_time').value,
  };
  return telegramAction('/api/telegram/settings', payload);
}
function stopTelegram() { return telegramAction('/api/telegram/settings', {enabled:false}); }
function testTelegramConnection() { return telegramAction('/api/telegram/test', {}); }
let memoryPage = 1;
let memoryBrowsing = false;
function browseMemories(all=false) {
  if (memoryBusy) return;
  memoryBrowsing = true;
  if (all) document.getElementById('memory_filter').value = '';
  document.getElementById('memory_items').innerHTML = '';
  return loadMemoryPage(1);
}
function useMemoryFilter() {
  const id = document.getElementById('memory_filter').value;
  if (!id || memoryBusy) return;
  document.getElementById('memory_owner').value = id;
  return changeMemoryOwner();
}
let memoryTotalPages = 1;
let memoryRequestSequence = 0;
let memoryBusy = false;
function memoryOwnerId(inputId = 'test_memory_user_id') {
  let owner = document.getElementById(inputId).value.trim() || localStorage.getItem('llmRoutingMemoryUserId');
  if (!owner) owner = `browser-${Date.now()}-${Math.random().toString(36).slice(2)}`;
  localStorage.setItem('llmRoutingMemoryUserId', owner);
  document.getElementById('test_memory_user_id').value = owner;
  document.getElementById('memory_owner').value = owner;
  return owner;
}
function openMemoryTab() {
  document.getElementById('memory_owner').value =
    document.getElementById('test_memory_user_id').value.trim() || localStorage.getItem('llmRoutingMemoryUserId') || '';
  memoryOwnerId('memory_owner');
  return browseMemories(true);
}
function changeMemoryOwner() {
  if (memoryBusy) return;
  memoryBrowsing = false;
  memoryOwnerId('memory_owner');
  document.getElementById('memory_search_result').textContent = '';
  document.getElementById('memory_search_photos').innerHTML = '';
  setMarkdownContent('memory_result', '');
  document.getElementById('memory_items').innerHTML = '';
  document.getElementById('memory_status').textContent = '기억을 불러옵니다.';
  return loadMemoryPage(1);
}
function memorySize(bytes) {
  return Number(bytes) === 0 ? '0 B' : `${(Number(bytes) / 1024 / 1024).toFixed(3)} MiB (${Number(bytes).toLocaleString()} B)`;
}
function showSearchPhotos(container, owner, photos) {
  container.innerHTML = photos.map(item => {
    const url = '/api/memories/photo?user_id='+encodeURIComponent(owner)+'&memory_id='+encodeURIComponent(item.id);
    return `<figure style="display:inline-block;margin:8px">
      <a href="${esc(url)}" target="_blank" rel="noopener"><img loading="lazy" src="${esc(url)}"
        style="max-width:200px;max-height:160px" alt="검색 결과 ${esc(item.number)}번 원본"></a>
      <figcaption>${esc(item.number)}번 · <a href="${esc(url)}&amp;download=1" download>원본 다운로드</a></figcaption></figure>`;
  }).join('');
}
async function searchSavedMemories() {
  if (memoryBusy) return;
  const owner = memoryOwnerId('memory_owner');
  const query = document.getElementById('memory_search').value.trim().replace(/^기억\\s*검색(?:[\\s:：,]+|$)/u, '');
  const output = document.getElementById('memory_search_result');
  const photos = document.getElementById('memory_search_photos');
  photos.innerHTML = '';
  output.textContent = '기억 검색 중…';
  setMemoryBusy(true);
  try {
    const data = await api('/api/memories', {method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({action:'search',user_id:owner,query})});
    if (document.getElementById('memory_owner').value.trim() !== owner) return;
    output.textContent = '기억 ID: '+owner+'\\n'+data.response;
    showSearchPhotos(photos,owner,data.memory.photos);
  } catch (err) { output.textContent = err.message; }
  finally { setMemoryBusy(false); }
}
function memoryPhotoControls(item, owner) {
  const url = `/api/memories/photo?user_id=${encodeURIComponent(owner)}&memory_id=${encodeURIComponent(item.id)}`;
  return `<button data-preview-url="${esc(url)}" aria-expanded="false" style="padding:4px">
    <img loading="lazy" decoding="async" src="${esc(url)}" alt="사진 썸네일" width="120" height="90" style="display:block;object-fit:contain">
    <span>미리보기</span></button>
    <a class="memory-download" href="${esc(url)}&amp;download=1" download>원본 다운로드</a>`;
}
function toggleMemoryPhoto(button) {
  const box = button.closest('article').querySelector('.memory-preview');
  box.hidden = !box.hidden;
  button.querySelector('span').textContent = box.hidden ? '미리보기' : '미리보기 닫기';
  button.setAttribute('aria-expanded', String(!box.hidden));
  box.replaceChildren();
  if (box.hidden) return;
  const image = document.createElement('img');
  image.alt = '저장된 사진 원본';
  image.style.cssText = 'display:block;max-width:100%;max-height:65vh;margin:12px auto';
  image.onerror = () => {
    if (image.parentNode === box) box.textContent = '원본을 불러올 수 없습니다. 목록을 새로고침해 주세요.';
  };
  box.append(image);
  image.src = button.dataset.previewUrl;
}
function renderMemoryPage(data) {
  const categorySelect = document.getElementById('memory_category');
  document.getElementById('category_paths').innerHTML = (data.categories || []).filter(row => row.name !== '미분류').map(row => `<option value="${esc(row.name)}"></option>`).join('');
  const selectedCategory = data.category || '';
  const categories = [...(data.categories || [])];
  if (selectedCategory && !categories.some(row => row.name === selectedCategory)) categories.push({name:selectedCategory,count:0});
  categorySelect.innerHTML = '<option value="">전체 분류</option>' + categories.map(row => `<option value="${esc(row.name)}">${esc(row.name)} · ${row.count}건</option>`).join('');
  categorySelect.value = selectedCategory;
  memoryPage = Number(data.page || 1);
  memoryTotalPages = Number(data.total_pages || 1);
  document.getElementById('memory_prev').disabled = memoryPage <= 1;
  document.getElementById('memory_next').disabled = memoryPage >= memoryTotalPages;
  document.getElementById('memory_page_info').textContent = `${memoryPage} / ${memoryTotalPages} 페이지`;
  document.getElementById('memory_count_info').textContent = `저장 ${data.total_count || 0}개 · 페이지당 ${data.page_size || 25}개`;
  if (data.owners) {
    const filter = document.getElementById('memory_filter');
    const total = data.owners.reduce((sum,row)=>sum+row.count,0);
    filter.innerHTML = `<option value="">전체 기억 · ID ${data.owners.length}개 · ${total}건</option>` +
      data.owners.map(row=>`<option value="${esc(row.id)}">${esc(row.id)} · ${row.count}건</option>`).join('');
    filter.value = data.user_id || '';
    document.getElementById('memory_count_info').textContent =
      (data.user_id || '전체 기억') + ' · ' + document.getElementById('memory_count_info').textContent;
  }
  const files = data.files || [];
  document.getElementById('memory_storage_info').textContent =
    `공유 저장소 전체: ${files.length}개 파일 · ${memorySize(data.total_bytes || 0)} · 파일당 최대 ${memorySize(data.max_file_bytes || 2097152)} · 빈 파일 ${files.filter(file => file.bytes === 0).length}개`;
  document.getElementById('memory_files').textContent = files.map(file => `${file.name}: ${memorySize(file.bytes)}`).join('\\n');
  document.getElementById('memory_items').innerHTML = (data.items || []).map(item =>
    `<article class="history-item" ${item.metadata?.pending_content_delete ? 'style="background:#f1f1f1;color:#666"' : ''}><div class="history-item-header">
      ${item.metadata?.pending_content_delete ? '<strong>삭제 예정</strong>' : ''}
      ${item.metadata?.ocr_deleted ? '<span>OCR 삭제됨</span>' :
        `<label><input type="checkbox" class="memory-write" style="width:auto;min-height:0" data-content-id="${esc(item.id)}" data-owner="${esc(item.user_id || data.user_id)}" data-kind="${item.metadata?.kind === 'photo_ocr' ? 'photo' : 'text'}" data-updated-at="${esc(item.updated_at)}"> ${item.metadata?.kind==='photo_ocr'?'OCR':'TXT'} 선택</label>`}
      <strong>#${esc(item.number)}</strong><span>${esc(new Date(item.created_at * 1000).toLocaleString())}</span>
      <span>${esc(item.user_id || data.user_id)} · ${item.metadata?.kind==='photo_ocr'?'사진 OCR':'텍스트'}</span>
      <span>분류: ${esc(item.category_label || '미분류')}</span>
      ${item.metadata?.kind === 'photo_ocr' ? '' : `<button class="memory-write" data-memory-edit="${esc(item.id)}" data-owner="${esc(item.user_id || data.user_id)}" data-category="${esc(item.category_label === '미분류' ? '' : item.category_label || '')}" data-updated-at="${esc(item.updated_at)}" ${memoryBusy ? 'disabled' : ''}>수정</button>`}
      ${item.metadata?.kind !== 'photo_ocr' ? '' : item.original_bytes == null ? '<span>원본 없음</span>' :
        `<span>원본 ${memorySize(item.original_bytes)}</span>
        ${memoryPhotoControls(item, item.user_id || data.user_id)}
        <button class="memory-write" data-photo-original="${esc(item.id)}" data-owner="${esc(item.user_id || data.user_id)}" ${memoryBusy ? 'disabled' : ''}>원본만 삭제</button>`}
      ${memoryBrowsing ? '' : `<button class="memory-write" data-memory-delete="${esc(item.id)}" ${memoryBusy ? 'disabled' : ''}>${item.metadata?.kind==='photo_ocr'?'기억 전체 삭제':'삭제'}</button>`}
    </div><div class="memory-preview" hidden></div>
    ${item.metadata?.business_card ? `<dl style="display:grid;grid-template-columns:auto 1fr;gap:6px 14px;overflow-wrap:anywhere">${Object.entries({name:'이름',company:'회사명',title:'직급',phone:'전화번호',email:'이메일',address:'주소'}).map(([key,label]) => `<dt>${label}</dt><dd style="margin:0">${esc(item.metadata.business_card[key] || '—')}</dd>`).join('')}</dl>${item.metadata.source_url ? `<div>출처 URL · ${esc(item.metadata.source_url)}</div>` : ''}<strong>OCR 원문</strong>` : ''}<div class="history-content" ${item.metadata?.pending_content_delete ? 'style="text-decoration:line-through"' : ''}>${esc(item.content)}</div></article>`).join('') ||
    '<div class="panel model-status">저장된 기억이 없습니다.</div>';
}
async function loadMemoryPage(page = 1) {
  const owner = memoryOwnerId('memory_owner');
  const filterId = memoryBrowsing ? document.getElementById('memory_filter').value : owner;
  const sequence = ++memoryRequestSequence;
  document.getElementById('memory_count_info').textContent = '기억 불러오는 중...';
  try {
    const data = await api(`/api/memories?user_id=${encodeURIComponent(filterId)}&page=${Math.max(1, Number(page || 1))}&browse=1&kind=${encodeURIComponent(document.getElementById('memory_kind').value||'all')}&category=${encodeURIComponent(document.getElementById('memory_category').value || '')}`);
    if (sequence !== memoryRequestSequence || document.getElementById('memory_owner').value.trim() !== owner) return;
    renderMemoryPage(data);
    if (typeof loadCategoryUsage === "function") loadCategoryUsage();
  } catch (err) {
    if (sequence === memoryRequestSequence && document.getElementById('memory_owner').value.trim() === owner)
      document.getElementById('memory_count_info').textContent = `기억 조회 실패: ${err.message || err}`;
  }
}
function setMemoryBusy(busy) {
  memoryBusy = busy;
  document.getElementById('memory_owner').disabled = busy;
  document.getElementById('memory_filter').disabled = busy;
  document.getElementById('memory_kind').disabled = busy;
  document.getElementById('memory_category').disabled = busy;
  document.getElementById('memory_bulk_category').disabled = busy;
  document.getElementById('memory_bulk_new_category').disabled = busy;
  document.querySelectorAll('#memory .memory-write').forEach(button => { button.disabled = busy; });
}
async function runMemoryAction(action, memoryId = '') {
  if (memoryBusy) return;
  const owner = memoryOwnerId('memory_owner');
  const content = document.getElementById('memory_content').value.trim();
  const query = document.getElementById('memory_delete_query').value.trim();
  if (action === 'remember' && !content) { document.getElementById('memory_status').textContent = '기억할 내용을 입력하세요.'; return; }
  if (action === 'delete_preview' && !memoryId && !query) { document.getElementById('memory_status').textContent = '삭제할 문구를 입력하세요.'; return; }
  setMemoryBusy(true);
  document.getElementById('memory_status').textContent = action === 'summary' ? '기억 요약 중...' : '처리 중...';
  const readOutput = action === 'raw' ? 'memory_raw_output' : action === 'summary' ? 'memory_summary_output' : '';
  if (readOutput) {
    delete document.getElementById(readOutput).dataset.markdown;
    document.getElementById(action === 'raw' ? 'memory_raw_owner' : 'memory_summary_owner').textContent = `기억 ID: ${owner}`;
    document.getElementById(readOutput).textContent = action === 'raw' ? 'DB 원본 조회 중...' : '기억 요약 중...';
  }
  const post = body => api('/api/memories', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({user_id:owner, ...body})});
  try {
    let data = await post({action, content, query, memory_id:memoryId});
    if (data.memory?.confirmation_required) {
      setMarkdownContent('memory_result', data.response);
      const approved = window.confirm(`${data.response}\\n\\n확인: 위 기억 삭제 / 취소: 삭제하지 않음`);
      data = await post({action:approved ? 'delete_confirm' : 'delete_cancel', token:data.memory.confirmation_token});
    }
    if (document.getElementById('memory_owner').value.trim() === owner) {
      if (action === 'raw') document.getElementById('memory_raw_output').textContent = data.response || '기억한 내용이 없습니다.';
      if (action === 'summary') setMarkdownContent('memory_summary_output', data.response || '기억한 내용이 없습니다.');
      if (!readOutput) setMarkdownContent('memory_result', data.response || '완료했습니다.');
      document.getElementById('memory_status').textContent = '완료';
      if (action === 'remember' && document.getElementById('memory_content').value.trim() === content)
        document.getElementById('memory_content').value = '';
      await loadMemoryPage(action === 'remember' ? 1 : memoryPage);
    }
  } catch (err) {
    document.getElementById('memory_status').textContent = `처리 실패: ${err.message || err}`;
    if (readOutput) {
      delete document.getElementById(readOutput).dataset.markdown;
      document.getElementById(readOutput).textContent = `처리 실패: ${err.message || err}`;
    }
  } finally {
    setMemoryBusy(false);
  }
}
function editMemoryText(button) {
  if (memoryBusy) return;
  const article = button.closest('article');
  if (article.querySelector('.memory-editor')) return;
  const original = article.querySelector('.history-content').textContent;
  const editor = document.createElement('div');
  editor.className = 'memory-editor';
  const input = document.createElement('textarea');
  input.value = original;
  input.rows = 5;
  const categoryLabel = document.createElement('label');
  categoryLabel.textContent = '분류';
  const category = document.createElement('select');
  const currentCategory = button.dataset.category || '';
  const categories = new Set([...document.getElementById('memory_category').options].map(option => option.value).filter(value => value && value !== '미분류'));
  if (currentCategory) categories.add(currentCategory);
  category.append(new Option('미분류', ''));
  for (const name of [...categories].sort()) category.append(new Option(name, name));
  category.append(new Option('새 분류 입력', '__new__'));
  category.value = currentCategory;
  categoryLabel.append(category);
  const newCategory = document.createElement('input');
  newCategory.placeholder = '새 분류: 업무/출장 (논문 또는 업무/출장)';
  newCategory.hidden = true;
  category.onchange = () => { newCategory.hidden = category.value !== '__new__'; };
  const save = document.createElement('button');
  save.textContent = '저장';
  save.className = 'memory-write';
  const cancel = document.createElement('button');
  cancel.textContent = '취소';
  cancel.onclick = () => editor.remove();
  save.onclick = async () => {
    if (memoryBusy) return;
    if (!input.value.trim()) { alert('수정할 내용을 입력하세요.'); return; }
    const selectedCategory = category.value === '__new__' ? newCategory.value.trim() : category.value;
    if (category.value === '__new__' && !selectedCategory) { alert('새 분류를 논문 또는 업무/출장처럼 입력하세요.'); return; }
    setMemoryBusy(true);
    cancel.disabled = true;
    try {
      await api('/api/memories', {method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action:'edit_text',user_id:button.dataset.owner,memory_id:button.dataset.memoryEdit,
          content:input.value,expected_content:original,category:selectedCategory,
          expected_updated_at:Number(button.dataset.updatedAt)})});
      document.getElementById('memory_selection_status').textContent = '내용과 분류를 저장했습니다. 현재 분류 필터와 다르면 목록에서 제외됩니다.';
      await loadMemoryPage(memoryPage);
    } catch (error) { document.getElementById('memory_selection_status').textContent = `수정 실패 · ${error.message}`; }
    finally { cancel.disabled = false; setMemoryBusy(false); }
  };
  editor.append(input, categoryLabel, newCategory, save, cancel);
  article.append(editor);
  input.focus();
}
document.getElementById('memory_items').addEventListener('click', event => {
  const button = event.target.closest('[data-memory-edit]');
  if (button) editMemoryText(button);
});
async function renameMemoryCategory() {
  if (memoryBusy) return;
  const status = document.getElementById('memory_selection_status');
  const source = document.getElementById('memory_category').value;
  if (!source || source === '미분류') { status.textContent = '이름을 변경할 분류를 먼저 선택하세요. 미분류는 개별·일괄 분류 변경을 사용하세요.'; return; }
  const entered = window.prompt(`새 분류 이름을 입력하세요. 현재: ${source} (예: 논문 또는 연구/논문)`);
  if (entered === null) return;
  const target = entered.trim();
  if (!target || target === source) { status.textContent = '기존 분류와 다른 새 이름을 입력하세요.'; return; }
  const owner = memoryBrowsing ? document.getElementById('memory_filter').value : memoryOwnerId('memory_owner');
  const payload = {user_id:owner,source_category:source,target_category:target};
  setMemoryBusy(true);
  let applied = false;
  try {
    const preview = await api('/api/memories', {method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({...payload,action:'rename_category_preview'})});
    if (!preview.count) { status.textContent = '해당 범위에 이름을 변경할 TXT 메모가 없습니다.'; return; }
    const merge = preview.merging ? ' 새 분류가 이미 있어 해당 분류에 합쳐집니다.' : '';
    if (!window.confirm(`${owner || '전체 기억 ID'}: ${source} → ${target}. ${preview.owner_count}개 기억 ID의 TXT ${preview.count}건(하위 분류 ${preview.child_count || 0}건 포함)에 적용합니다. 모든 페이지·유형의 해당 분류와 하위 경로를 함께 변경하고 원문은 유지합니다.${merge}`)) return;
    const result = await api('/api/memories', {method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({...payload,action:'rename_category',confirmed:true,signature:preview.signature})});
    const select = document.getElementById('memory_category');
    if (![...select.options].some(option => option.value === target)) select.append(new Option(target,target));
    select.value = target;
    applied = true;
    status.textContent = `${result.count}건 분류 이름 변경 완료 · ${source} → ${target}`;
  } catch (error) { status.textContent = `분류 이름 변경 실패 (일부 반영되었을 수 있습니다) · ${error.message}`; }
  finally { if (applied) await loadMemoryPage(1); else await loadMemoryPage(memoryPage); setMemoryBusy(false); }
}
function selectedTextMemoryRows() {
  const rows = [...document.querySelectorAll('#memory_items [data-content-id]:checked')];
  if (!rows.length) throw new Error('분류를 변경할 TXT 메모를 선택하세요.');
  if (rows.some(row => row.dataset.kind !== 'text')) throw new Error('TXT 메모만 선택하세요. OCR 선택을 해제해 주세요.');
  return rows;
}
function openBulkMemoryCategory() {
  if (memoryBusy) return;
  try { selectedTextMemoryRows(); }
  catch (error) { document.getElementById('memory_selection_status').textContent = error.message; return; }
  const select = document.getElementById('memory_bulk_category');
  select.replaceChildren(new Option('미분류', ''));
  const categories = new Set([...document.getElementById('memory_category').options].map(option => option.value).filter(value => value && value !== '미분류'));
  for (const name of [...categories].sort()) select.append(new Option(name, name));
  select.append(new Option('새 분류 입력', '__new__'));
  document.getElementById('memory_bulk_new_category').value = '';
  document.getElementById('memory_bulk_new_category').hidden = true;
  document.getElementById('memory_bulk_category_panel').hidden = false;
}
async function applyBulkMemoryCategory() {
  if (memoryBusy) return;
  const status = document.getElementById('memory_selection_status');
  let rows;
  try { rows = selectedTextMemoryRows(); }
  catch (error) { status.textContent = error.message; return; }
  const value = document.getElementById('memory_bulk_category').value;
  const category = value === '__new__' ? document.getElementById('memory_bulk_new_category').value.trim() : value;
  if (value === '__new__' && !category) { status.textContent = '새 분류를 입력하세요.'; return; }
  if (category) {
    const parts = category.split('/');
    if ((parts.length < 1 || parts.length > 2) || category === '미분류' || parts.some(part => !part || [...part].length > 64 || ['.', '..'].includes(part) || /[\\s\\\\]/.test(part))) {
      status.textContent = '분류는 논문 또는 업무/출장처럼 입력하세요. 미분류는 목록에서 선택하세요.';
      return;
    }
  }
  const selected = rows.map(row => ({owner:row.dataset.owner, id:row.dataset.contentId,
    original:row.closest('article').querySelector('.history-content').textContent,
    updatedAt:Number(row.dataset.updatedAt)}));
  if (!window.confirm(`선택한 TXT ${selected.length}건의 분류를 ${category || '미분류'}로 변경할까요? 원문은 유지합니다.`)) return;
  setMemoryBusy(true);
  let done = 0;
  try {
    for (const item of selected) {
      await api('/api/memories', {method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action:'edit_text',user_id:item.owner,memory_id:item.id,content:item.original,
          expected_content:item.original,expected_updated_at:item.updatedAt,category})});
      done++;
    }
    status.textContent = `${done}건 분류 변경 완료 · ${category || '미분류'}`;
    document.getElementById('memory_bulk_category_panel').hidden = true;
  } catch (error) { status.textContent = `${done}건 변경 후 중단 · ${error.message}. 나머지 항목은 다시 확인해 주세요.`; }
  finally { await loadMemoryPage(memoryPage); setMemoryBusy(false); }
}
async function markMemorySelection() {
  if (memoryBusy) return;
  const rows = [...document.querySelectorAll('#memory_items [data-content-id]:checked')];
  const status = document.getElementById('memory_selection_status');
  if (!rows.length) { status.textContent = '삭제 예정으로 표시할 TXT 또는 OCR을 선택하세요.'; return; }
  setMemoryBusy(true);
  let done = 0;
  try {
    for (const row of rows) {
      await api('/api/memories', {method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action:'mark_content_deletion',user_id:row.dataset.owner,memory_id:row.dataset.contentId})});
      done++;
    }
    status.textContent = `${done}건 삭제 예정 표시 완료 (내용은 아직 삭제하지 않았습니다)`;
  } catch (error) { status.textContent = `${done}건 표시 후 중단 · ${error.message}`; }
  finally { await loadMemoryPage(memoryPage); setMemoryBusy(false); }
}
async function deletePendingMemoryContent() {
  if (memoryBusy) return;
  const userId = memoryBrowsing ? document.getElementById('memory_filter').value : memoryOwnerId('memory_owner');
  const kind = document.getElementById('memory_kind').value || 'all';
  const category = document.getElementById('memory_category').value || '';
  if (!window.confirm(`${userId || '전체 기억 ID'}의 현재 유형·분류(${category || '전체 분류'}) 필터에 해당하는 삭제 예정 TXT·OCR을 모든 페이지에서 삭제할까요? 사진 원본은 유지합니다. 복구할 수 없습니다.`)) return;
  setMemoryBusy(true);
  try {
    const result = await api('/api/memories', {method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({action:'delete_pending_content',user_id:userId,kind,category,confirmed:true})});
    document.getElementById('memory_selection_status').textContent = `${result.deleted_count}건 삭제 완료`;
  } catch (error) { document.getElementById('memory_selection_status').textContent = `삭제 중 오류 (일부 처리되었을 수 있습니다) · ${error.message}`; }
  finally { await loadMemoryPage(memoryPage); setMemoryBusy(false); }
}
async function deleteMemorySelection() {
  if (memoryBusy) return;
  const rows = [...document.querySelectorAll('#memory_items [data-content-id]:checked')];
  const status = document.getElementById('memory_selection_status');
  if (!rows.length) { status.textContent = '삭제할 TXT 또는 OCR을 선택하세요.'; return; }
  const list = rows.map(row=>row.dataset.owner+' · '+row.closest('article').querySelector('.history-content').textContent.slice(0,60));
  if (!window.confirm(`선택한 ${rows.length}건을 삭제할까요? 텍스트 기억은 삭제하고 사진은 원본을 남긴 채 OCR 내용과 TXT만 삭제합니다.\\n${list.join('\\n')}`)) return;
  setMemoryBusy(true);
  let done = 0;
  try {
    for (const row of rows) {
      await api('/api/memories',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action:'delete_selected_content',user_id:row.dataset.owner,memory_id:row.dataset.contentId,confirmed:true})});
      done++;
    }
    status.textContent = `${done}건 삭제 완료`;
  } catch (error) {
    status.textContent = `${done}건 삭제 후 중단 · ${error.message}`;
  } finally {
    await loadMemoryPage(memoryPage);
    setMemoryBusy(false);
  }
}
async function deletePhotoOriginal(button) {
  if (memoryBusy) return;
  const {owner, photoOriginal} = button.dataset;
  const preview = button.closest('article').querySelector('.history-content').textContent.slice(0,120);
  if (!window.confirm(`${owner}의 사진 원본만 삭제할까요?\\n${preview}\\nOCR TXT와 기억은 유지됩니다. 삭제한 파일은 복구할 수 없습니다.`)) return;
  setMemoryBusy(true);
  try {
    const result = await api('/api/memories', {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({action:'delete_photo_original', user_id:owner, memory_id:photoOriginal, confirmed:true})});
    await loadMemoryPage(memoryPage);
    document.getElementById('memory_status').textContent = result.response;
  } catch (error) {
    document.getElementById('memory_status').textContent = error.message;
  } finally { setMemoryBusy(false); }
}
document.getElementById('memory_items').addEventListener('click', event => {
  const preview = event.target.closest('[data-preview-url]');
  if (preview) return toggleMemoryPhoto(preview);
  const photo = event.target.closest('[data-photo-original]');
  if (photo) return deletePhotoOriginal(photo);
  const button = event.target.closest('[data-memory-delete]');
  if (button) runMemoryAction('delete_preview', button.dataset.memoryDelete);
});
function loadPromptHistoryEnabled() {
  try {
    return sessionStorage.getItem('llmRoutingRememberPromptHistory') === 'true';
  } catch (_err) {
    return false;
  }
}
function promptHistoryEnabled() {
  return document.getElementById('test_remember_history').checked;
}
function applyPromptTestHistoryData(data) {
  promptTestHistory = Array.isArray(data.messages) ? data.messages : [];
  promptTestHistoryCounts = {...promptTestHistoryCounts, ...data};
  updatePromptHistoryStatus();
}
async function loadPromptTestHistory() {
  try {
    applyPromptTestHistoryData(await api('/api/prompt-test-history'));
  } catch (err) {
    document.getElementById('test_history_status').textContent = `히스토리 조회 실패: ${String(err)}`;
  }
}
function promptHistoryRoleLabel(role) {
  return role === 'assistant' ? '어시스턴트' : (role === 'user' ? '사용자' : '시스템');
}
function renderPromptHistoryPage(data) {
  promptHistoryPage = Number(data.page || 1);
  promptHistoryTotalPages = Number(data.total_pages || 1);
  document.getElementById('history_page_info').textContent =
    `${promptHistoryPage} / ${promptHistoryTotalPages} 페이지`;
  document.getElementById('history_prev').disabled = promptHistoryPage <= 1;
  document.getElementById('history_next').disabled = promptHistoryPage >= promptHistoryTotalPages;
  document.getElementById('history_count_info').textContent =
    `전체 ${data.total_count || 0}개 · 현재 ${data.current_count || 0}개 · 백업 ${data.backup_count || 0}개 · 페이지당 ${data.page_size || 25}개`;
  document.getElementById('history_file_paths').textContent =
    `현재 히스토리: ${data.current_path || '-'}\n백업 히스토리: ${data.backup_path || '-'}`;
  const items = Array.isArray(data.items) ? data.items : [];
  document.getElementById('history_items').innerHTML = items.length
    ? items.map(item => `<article class="history-item">
        <div class="history-item-header">
          <strong>#${esc(item.number || '')}</strong>
          <span class="history-role ${esc(item.role || '')}">${esc(promptHistoryRoleLabel(item.role))}</span>
          <span>${esc(item.saved_at || '-')}</span>
          <span>${esc(item.target_name || item.target_id || '-')}</span>
          <span>${esc(item.model || '-')}</span>
        </div>
        <div class="history-content">${esc(item.content || '')}</div>
      </article>`).join('')
    : '<div class="panel model-status">저장된 히스토리가 없습니다.</div>';
}
let historySequence = 0;
async function loadPromptHistoryPage(page = 1) {
  const sequence = ++historySequence;
  const source = document.getElementById('history_source').value;
  document.getElementById('history_items').innerHTML = '';
  document.getElementById('history_file_paths').textContent = '';
  document.getElementById('history_count_info').textContent = '히스토리 불러오는 중...';
  try {
    if (source !== 'legacy') {
      const data = await api(`/api/call-history?source=${encodeURIComponent(source)}&page=${Math.max(1,Number(page)||1)}`);
      if (sequence !== historySequence) return;
      renderPromptHistoryPage({...data,items:[]});
      document.getElementById('history_count_info').textContent = `총 ${data.total_count}건 · 페이지당 ${data.page_size}건`;
      document.getElementById('history_file_paths').textContent = '';
      document.getElementById('history_items').innerHTML = data.items.map(row=>`<article class="history-item">
        <div class="history-item-header"><strong>#${Number(row.id)} · ${esc(row.route)}</strong>
        <span>${esc(new Date(row.saved*1000).toLocaleString())}</span><span>${esc(row.target)} · ${esc(row.model)}</span></div>
        <strong>프롬프트</strong><div class="history-content">${esc(row.prompt || '텍스트 없음')}</div>
        <strong>${row.error?'오류':'회신'}</strong><div class="history-content">${esc(row.error || row.response)}</div>
        </article>`).join('') || '<p>해당 경로의 호출 기록이 없습니다.</p>';
      return;
    }
    const data = await api(`/api/prompt-test-history/items?page=${Math.max(1, Number(page || 1))}`);
    if (sequence === historySequence) renderPromptHistoryPage(data);
  } catch (err) {
    if (sequence !== historySequence) return;
    document.getElementById('history_count_info').textContent = `히스토리 조회 실패: ${String(err)}`;
  }
}
function changePromptHistoryPage(direction) {
  const nextPage = Math.min(promptHistoryTotalPages, Math.max(1, promptHistoryPage + direction));
  if (nextPage !== promptHistoryPage) loadPromptHistoryPage(nextPage);
}
function updatePromptHistoryStatus() {
  const enabled = promptHistoryEnabled();
  const counts = promptTestHistoryCounts;
  const detail = `현재 ${counts.current_count}/${counts.current_limit}개 · 백업 ${counts.backup_count}/${counts.backup_limit}개 · 합계 ${counts.total_count}/${counts.total_limit}개`;
  document.getElementById('test_history_status').textContent = enabled
    ? detail
    : `대화 문맥 사용 안 함 · 저장 ${detail}`;
  const currentPath = counts.current_path || '-';
  const backupPath = counts.backup_path || '-';
  document.getElementById('test_history_paths').textContent =
    `현재 히스토리: ${currentPath}\n백업 히스토리: ${backupPath}`;
  document.getElementById('test_clear_history').disabled = Number(counts.total_count || 0) === 0;
}
async function togglePromptHistory() {
  const enabled = promptHistoryEnabled();
  try {
    sessionStorage.setItem('llmRoutingRememberPromptHistory', String(enabled));
  } catch (_err) {
    // The checkbox and in-memory history still work without session storage.
  }
  if (enabled) await loadPromptTestHistory();
  updatePromptHistoryStatus();
}
async function clearPromptHistory() {
  const button = document.getElementById('test_clear_history');
  button.disabled = true;
  try {
    const data = await api('/api/prompt-test-history', {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({action:'clear'})
    });
    applyPromptTestHistoryData(data);
    await loadPromptHistoryPage(1);
  } catch (err) {
    document.getElementById('test_history_status').textContent = `히스토리 삭제 실패: ${String(err)}`;
  } finally {
    updatePromptHistoryStatus();
  }
}
let promptAttachments = [];
function addPromptAttachments(files) {
  const incoming = Array.from(files);
  const all = [...promptAttachments.map(item => item.file), ...incoming];
  if (all.length > 10 || all.filter(file => !isPdf(file)).reduce((sum, file) => sum + file.size, 0) > 20 * 1024 * 1024) throw new Error('첨부는 최대 10개, PDF 외 합계 20 MiB까지 가능합니다.');
  for (const file of incoming) {
    if (isPdf(file) || isHwpx(file)) continue;
    if (!(file.type.startsWith('text/') || promptImageType(file) || /\\.(txt|md|csv|json|log|py|js|yaml|yml)$/i.test(file.name))) throw new Error(`지원하지 않는 파일: ${file.name}`);
  }
  for (const file of incoming) promptAttachments.push({file, url: file.type.startsWith('image/') ? URL.createObjectURL(file) : ''});
  renderPromptAttachments();
}
function renderPromptAttachments() {
  const container = document.getElementById('test_attachments');
  container.replaceChildren();
  promptAttachments.forEach((item, index) => {
    const row = document.createElement('div');
    if (item.url) {
      const image = document.createElement('img');
      image.src = item.url;
      image.alt = item.file.name;
      image.style.cssText = 'max-width:160px;max-height:100px;display:block';
      row.append(image);
    }
    row.append(document.createTextNode(`${item.file.name} (${Math.ceil(item.file.size / 1024)} KiB) `));
    const remove = document.createElement('button');
    remove.textContent = '삭제';
    remove.onclick = () => {
      if (item.url) URL.revokeObjectURL(item.url);
      promptAttachments.splice(index, 1);
      renderPromptAttachments();
    };
    row.append(remove);
    container.append(row);
  });
}
function clearPromptAttachments() {
  for (const item of promptAttachments) if (item.url) URL.revokeObjectURL(item.url);
  promptAttachments = [];
  document.getElementById('test_files').value = '';
  renderPromptAttachments();
}
document.getElementById('test_files').addEventListener('change', event => {
  try { addPromptAttachments(event.target.files); } catch (err) { alert(err.message); }
  event.target.value = '';
});
for (const id of ['test_prompt', 'test_paste_zone']) document.getElementById(id).addEventListener('paste', event => {
  const files = Array.from(event.clipboardData?.items || []).filter(item => item.type.startsWith('image/')).map(item => item.getAsFile()).filter(Boolean);
  if (!files.length) return;
  event.preventDefault();
  try { addPromptAttachments(files); } catch (err) { alert(err.message); }
});
async function readPromptClipboard() {
  try {
    if (!navigator.clipboard?.read) throw new Error('HTTPS/localhost에서 사용하거나 Ctrl+V / Cmd+V로 붙여넣으세요.');
    const files = [];
    for (const item of await navigator.clipboard.read()) {
      const type = item.types.find(type => /^image\\/(png|jpeg|webp|gif)$/.test(type));
      if (type) files.push(new File([await item.getType(type)], `clipboard_${Date.now()}`, {type}));
    }
    if (!files.length) throw new Error('클립보드에 이미지가 없습니다.');
    addPromptAttachments(files);
  } catch (err) { alert(`클립보드 읽기 실패: ${err.message}. Ctrl+V / Cmd+V도 사용할 수 있습니다.`); }
}
async function promptTestPayload(clientId) {
  let prompt = document.getElementById('test_prompt').value;
  const images = [];
  const files = [];
  for (const {file} of [...promptAttachments]) {
    if (isPdf(file)) continue;
    if (isHwpx(file)) files.push({name:file.name, content_base64:await promptFileBase64(file)});
    else if (promptImageType(file)) images.push(file.type.startsWith('image/')
      ? (await imageData(file)).dataUrl : `data:${promptImageType(file)};base64,${await promptFileBase64(file)}`);
    else {
      let text;
      try { text = new TextDecoder('utf-8', {fatal:true}).decode(await file.arrayBuffer()); }
      catch (_err) { throw new Error(`${file.name}: UTF-8 텍스트 파일로 저장해 주세요.`); }
      if (text.includes(String.fromCharCode(0))) throw new Error(`${file.name}: 바이너리 파일은 지원하지 않습니다.`);
      prompt += `\\n\\n[첨부 텍스트: ${file.name}]\\n${text}\\n[첨부 끝]`;
    }
  }
  if (!prompt.trim() && images.length) prompt = '첨부 이미지를 설명해 주세요.';
  if (!prompt.trim() && promptAttachments.some(item => isPdf(item.file) || isHwpx(item.file))) prompt = '첨부 문서를 설명해 주세요.';
  const payload = {client_id: clientId};
  // Persist the memory owner across tabs, reloads and server restarts.
  // Keep UI memories separate from other browsers using the same admin login.
  payload.user_id = memoryOwnerId();
  if (images.length) payload.images = images;
  if (files.length) payload.files = files;
  if (!promptHistoryEnabled() || !prompt.trim()) {
    payload.prompt = prompt;
    return payload;
  }
  payload.messages = [
    ...promptTestHistory.map(message => ({role: message.role, content: message.content})),
    {role: 'user', content: prompt}
  ];
  return payload;
}
async function rememberPromptExchange(prompt, response, data) {
  if (!promptHistoryEnabled()) return;
  const metadata = {target_id:data.target_id || '', target_name:data.target_name || '', model:data.model || ''};
  try {
    const saved = await api('/api/prompt-test-history', {
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({action:'append', messages:[
        {role:'user', content:prompt, ...metadata},
        {role:'assistant', content:String(response || ''), ...metadata}
      ]})
    });
    applyPromptTestHistoryData(saved);
  } catch (err) {
    document.getElementById('test_history_status').textContent = `응답 완료 · 히스토리 저장 실패: ${String(err)}`;
  }
}
function metric(label, value) { return `<div class="metric"><div class="label">${esc(label)}</div><div class="value">${esc(value)}</div></div>`; }
function formatDuration(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds || 0)));
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (days) return `${days}D ${hours}H ${minutes}M`;
  if (hours) return `${hours}H ${minutes}M ${secs}S`;
  if (minutes) return `${minutes}M ${secs}S`;
  return `${secs}S`;
}
function formatSeconds(seconds) {
  const value = Number(seconds || 0);
  return value > 0 ? `${value.toFixed(2)}s` : '-';
}
function latestTargetActivity(targets, metrics) {
  return targets
    .map(t => metrics[t.id] || {})
    .filter(m => m.last_seen_at)
    .map(m => m.last_seen_at)
    .sort()
    .pop() || '-';
}
function latestTargetMetric(targets, metrics) {
  return targets
    .map(t => metrics[t.id] || {})
    .filter(m => m.last_seen_at)
    .sort((a,b) => String(a.last_seen_at).localeCompare(String(b.last_seen_at)))
    .pop() || {};
}
function routerRunningSeconds() {
  const startedMs = Date.parse(state.started_at || '');
  return Number.isFinite(startedMs) ? (Date.now() - startedMs) / 1000 : 0;
}
async function api(path, options) {
  const res = await fetch(path, options);
  if (res.status === 401) {
    window.location.href = '/';
    throw new Error('login required');
  }
  const data = await res.json();
  if (!res.ok) {
    const error = new Error(data.error || res.statusText);
    error.data = data;
    throw error;
  }
  return data;
}
let credentialInfo = {};
function credentialFields() {
  const form = document.getElementById('credentialsForm');
  const relay = form.elements.kind.value === 'relay';
  form.elements.login.disabled = !relay;
  form.elements.login.required = relay;
  form.elements.login.value = credentialInfo.login || '';
  form.elements.new_password.value = form.elements.confirm_password.value = '';
  document.getElementById('relayLoginLabel').hidden = !relay;
  document.getElementById('relayLoginLabel').style.display = relay ? 'grid' : 'none';
  document.getElementById('credentialHelp').textContent = relay
    ? (credentialInfo.configured ? '전용 계정 사용 중. ' : '현재 메인 암호 방식입니다. ') +
      '저장 즉시 기존 중계 인증이 종료됩니다. 연결하는 쪽의 LLM 리스트에서 접근 ID와 PASS도 갱신하세요.'
    : credentialInfo.managed ? '서버 환경변수로 관리 중입니다. 메인 암호는 서버에서 변경하세요.'
    : '첫 번째 메인 암호를 변경합니다. 모든 웹 세션이 종료되며 기존 메인 암호를 쓰는 API 설정도 갱신해야 합니다.';
  document.getElementById('credentialResult').textContent = '';
  form.querySelector('[type=submit]').disabled = !relay && credentialInfo.managed;
}
async function openCredentials() {
  const dialog = document.getElementById('credentialsDialog');
  const form = document.getElementById('credentialsForm');
  try {
    credentialInfo = await api('/api/credentials');
    form.reset();
    dialog.onclose = () => form.reset();
    credentialFields();
    dialog.showModal();
  } catch (err) { alert(err.message); }
}
async function saveCredentials(event) {
  event.preventDefault();
  const form = event.target;
  const payload = Object.fromEntries(new FormData(form));
  const status = document.getElementById('credentialResult');
  const button = form.querySelector('[type=submit]');
  button.disabled = form.elements.kind.disabled = true;
  try {
    await api('/api/credentials', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    if (payload.kind === 'admin') { location.replace('/'); return; }
    credentialInfo.login = payload.login.trim();
    credentialInfo.configured = true;
    form.elements.current_password.value = '';
    credentialFields();
    status.textContent = '전용 계정을 저장했습니다. 연결하는 라우터에도 새 정보를 입력하세요.';
  } catch (err) { status.textContent = err.message; }
  finally { button.disabled = form.elements.kind.disabled = false; }
}
async function logout() {
  await api('/api/logout', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
  window.location.href = '/';
}
async function refresh() {
  // UI rendering must not bypass the independent adaptive probe schedules.
  state = await api('/api/status?probe=0');
  renderTargets(); renderTargetHistory(); renderService(); renderLocal(); renderTestTargets(); renderGcpStatus();
  renderImageTargets();
  syncConnectionMonitors();
}
function renderConnectionIndicator(tab, result) {
  const waiting = result.state === 'checking';
  const modelClass = waiting ? 'unknown' : result.model_status === 'partial' ? 'partial' : result.model_ok ? 'green' : 'red';
  const gpuClass = waiting ? 'unknown' : result.gpu_status === 'partial' ? 'partial' : result.gpu_ok == null ? 'unknown' : result.gpu_ok ? 'green' : 'red';
  const modelText = waiting ? '확인 중' : result.model_status ? ({all:'전체 정상', partial:`일부 정상 (${result.model_connected}/${result.total})`, failed:'전체 실패'}[result.model_status]) : result.model_ok ? '연결 정상' : '연결 실패';
  const gpuText = waiting ? '확인 중' : result.gpu_managed ? '클라우드 관리' : result.gpu_status ? ({all:'전체 정상', partial:`일부 정상 (${result.gpu_connected}/${result.total}) · 실패 ${result.gpu_failed} · 미확인 ${result.gpu_unknown}`, failed:`연결 실패 ${result.gpu_failed} · 미확인 ${result.gpu_unknown}`, unknown:`미확인 (${result.gpu_unknown}/${result.total})`}[result.gpu_status]) : result.gpu_ok == null ? '미확인' : result.gpu_ok ? '연결 정상' : '연결 실패';
  const timing = waiting ? '선택한 연결을 확인합니다.' : `확인 간격 ${result.interval / 1000}초 · 연속 정상 ${result.streak}/5 · 마지막 ${new Date(result.checked_at).toLocaleTimeString()} · 다음 ${new Date(result.next_at).toLocaleTimeString()}`;
  const details = [result.message, result.gpu_message, ...(result.items || []).map(item => `${item.message} / ${item.gpu_message}`)].filter(Boolean).join(' · ');
  document.getElementById(`connection_${tab}`).innerHTML = `<div class="connection-lamps"><button type="button" class="connection-lamp ${modelClass}" onclick="connectionMonitors.${tab}.refresh()" title="클릭하면 즉시 재확인">● 모델 ${modelText}</button><button type="button" class="connection-lamp ${gpuClass}" onclick="connectionMonitors.${tab}.refresh()" title="클릭하면 즉시 재확인">● GPU ${gpuText}</button><span>${esc(timing)}</span></div><div class="connection-detail">${esc(details)}</div>`;
}
const connectionMonitors = Object.fromEntries(['test','ocr','imagegen','gcp'].map(tab => [tab, new AdaptiveConnectionMonitor({
  probe:(spec, signal) => api('/api/connection-status', {method:'POST', signal, headers:{'Content-Type':'application/json'}, body:JSON.stringify(spec)}),
  render:result => renderConnectionIndicator(tab, result)
})]));
function syncConnectionMonitors(force = false) {
  const testId = document.getElementById('test_target').value;
  const ocrId = document.getElementById('ocr_target').value;
  const specs = {
    test:{kind:'prompt', target_id:testId, model:testId ? document.getElementById('test_model').value : ''},
    ocr:{kind:'ocr', target_id:ocrId}, imagegen:{kind:'image'}, gcp:{kind:'gcp'}
  };
  const targets = (state.targets || []).map(target => [target.id, target.host, target.port, target.model, target.api_type, target.selected_gpu, target.enabled]);
  const gcp = state.google_ai_studio || {};
  for (const [tab, spec] of Object.entries(specs)) {
    const key = JSON.stringify([spec, tab === 'imagegen' ? imageConversationServer : tab === 'gcp' || spec.target_id === gcp.target_id ? [gcp.configured,gcp.model_id,gcp.base_url] : targets]);
    connectionMonitors[tab].configure(key, spec, force);
  }
}
function renderImageTargets() {
  const select = document.getElementById('image_target');
  const previous = select.value;
  const targets = (state.targets || []).filter(target => target.enabled);
  select.innerHTML = '<option value="">등록 서버 선택</option>' + targets.map(target => `<option value="${esc(target.id)}">${esc(target.name)} · ${esc(target.host)}</option>`).join('');
  if (targets.some(target => target.id === previous)) select.value = previous;
}
function applyImageTarget() {
  const target = (state.targets || []).find(item => item.id === document.getElementById('image_target').value);
  if (!target) return;
  document.getElementById('image_host').value = target.host;
  document.getElementById('image_port').value = '26010';
  document.getElementById('image_connection').textContent = '주소를 적용했습니다. FLUX API 키를 입력하고 연결을 저장하세요.';
}
async function loadImageSettings() {
  try {
    const data = await api('/api/image-generation/settings');
    document.getElementById('image_host').value = data.host;
    document.getElementById('image_port').value = data.port;
    document.getElementById('image_key').value = '';
    activateImageConversation(data);
    document.getElementById('image_connection').textContent = data.api_key_configured ? '연결 설정과 키가 저장되어 있습니다.' : '이미지 생성 모델 IP, 포트, API 키를 입력하고 저장하세요.';
  } catch (err) { document.getElementById('image_connection').textContent = String(err); }
}
async function saveImageSettings() {
  const status = document.getElementById('image_connection');
  try {
    const payload = {host:document.getElementById('image_host').value, port:Number(document.getElementById('image_port').value), api_key:document.getElementById('image_key').value};
    const saved = await api('/api/image-generation/settings', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
    activateImageConversation(saved);
    connectionMonitors.imagegen.refresh();
    document.getElementById('image_key').value = '';
    const health = await api('/api/image-generation/health');
    status.textContent = `연결 성공 · ${health.model} · ${health.supports_image_editing ? '이전 그림 이어서 수정 지원' : '이어서 수정하려면 FLUX 업데이트·재시작 필요'} · 모델은 생성 요청 시 적재됩니다.`;
  } catch (err) { status.textContent = String(err); }
}
async function generateImage() {
  const status = document.getElementById('image_status');
  if (imageConversationBusy) return;
  const prompt = document.getElementById('image_prompt').value.trim();
  if (!prompt) { status.textContent = '그릴 그림 설명을 입력하세요.'; return; }
  setImageBusy(true);
  document.getElementById('image_result').textContent = '';
  const started = performance.now();
  try {
    const payload = {prompt, width:Number(document.getElementById('image_width').value), height:Number(document.getElementById('image_height').value)};
    const seed = document.getElementById('image_seed').value;
    if (seed !== '') payload.seed = Number(seed);
    if (document.getElementById('image_continue').checked && imageParentId) payload.parent_job_id = imageParentId;
    status.textContent = payload.parent_job_id ? '이전 그림과 프롬프트를 전달해 수정 요청 중...' : '새 그림 생성 요청 중...';
    const created = await api('/api/image-generation/jobs', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
    const job = created.job;
    localStorage.setItem('llmRoutingImageJob', job.id);
    localStorage.setItem('llmRoutingImageJobServer', imageConversationServer);
    localStorage.setItem(imageTurnsKey() + ':lastJob', job.id);
    await waitForGeneratedImage(job, started);
  } catch (err) { status.textContent = String(err); }
  finally { setImageBusy(false); }
}
async function waitForGeneratedImage(job, started = performance.now()) {
  while (!['completed','failed'].includes(job.status)) {
    document.getElementById('image_status').textContent = `이미지 생성 중 · ${Math.floor((performance.now()-started)/1000)}초 · 모델 적재/생성 진행은 FLUX 실행 터미널에서 확인할 수 있습니다.`;
    await new Promise(resolve => setTimeout(resolve, 2000));
    job = (await api(`/api/image-generation/jobs/${encodeURIComponent(job.id)}`)).job;
  }
  if (job.status === 'failed') throw new Error(job.error || '이미지 생성 실패');
  showGeneratedImage(job);
}
async function resumeImageJob() {
  if (imageConversationBusy) return;
  const legacyServer = localStorage.getItem('llmRoutingImageJobServer');
  const id = localStorage.getItem(imageTurnsKey() + ':lastJob') || (!imageConversationServer || legacyServer === imageConversationServer ? localStorage.getItem('llmRoutingImageJob') : '');
  const status = document.getElementById('image_status');
  if (!id) { status.textContent = '이 브라우저에서 생성한 최근 작업이 없습니다.'; return; }
  setImageBusy(true);
  try {
    status.textContent = '최근 생성 작업 확인 중...';
    const data = await api(`/api/image-generation/jobs/${encodeURIComponent(id)}`);
    await waitForGeneratedImage(data.job);
  } catch (err) { status.textContent = String(err); }
  finally { setImageBusy(false); }
}
function imageTurnsKey() { return `llmRoutingImageTurns:${imageConversationServer || 'local'}`; }
function activateImageConversation(config) {
  const server = `${config.host}:${config.port}`;
  if (server === imageConversationServer || imageConversationBusy) return;
  imageConversationServer = server;
  // Migrate the pre-conversation single recent job to the first active server.
  if (!localStorage.getItem('llmRoutingImageJobServer') && localStorage.getItem('llmRoutingImageJob')) {
    localStorage.setItem(imageTurnsKey() + ':lastJob', localStorage.getItem('llmRoutingImageJob'));
    localStorage.setItem('llmRoutingImageJobServer', server);
  }
  imageTurns = [];
  imageParentId = '';
  document.getElementById('image_continue').checked = true;
  try {
    const saved = JSON.parse(localStorage.getItem(imageTurnsKey()) || '{}');
    imageTurns = (Array.isArray(saved.turns) ? saved.turns : []).filter(turn => /^[0-9a-f]{32}$/.test(turn.id) && typeof turn.prompt === 'string').slice(-30);
    imageParentId = imageTurns.some(turn => turn.id === saved.parent_id) ? saved.parent_id : (imageTurns.at(-1)?.id || '');
    document.getElementById('image_continue').checked = saved.continue !== false;
  } catch (_err) { /* Ignore malformed browser history. */ }
  document.getElementById('image_result').textContent = '';
  renderImageTurns();
  syncConnectionMonitors();
}
function saveImageTurns() {
  try {
    localStorage.setItem(imageTurnsKey(), JSON.stringify({turns:imageTurns, parent_id:imageParentId, continue:document.getElementById('image_continue').checked}));
  } catch (_err) {
    document.getElementById('image_turn_status').textContent = '브라우저 이력 저장에 실패했습니다. 현재 페이지에서는 계속 사용할 수 있습니다.';
  }
}
function setImageBusy(busy) {
  imageConversationBusy = busy;
  for (const id of ['image_generate','image_save','image_resume','image_new','image_continue','image_prompt','image_width','image_height','image_seed']) {
    document.getElementById(id).disabled = busy;
  }
  document.querySelectorAll('#image_turns button').forEach(button => { button.disabled = busy; });
}
function renderImageTurns() {
  const continuing = document.getElementById('image_continue').checked;
  const reference = imageTurns.find(turn => turn.id === imageParentId);
  document.getElementById('image_reference').innerHTML = continuing && reference
    ? `<p>수정 기준 그림 · 다음 프롬프트와 함께 전달합니다.</p><img src="/api/image-generation/images/${reference.id}.jpg" alt="수정 기준 그림" style="max-width:180px;max-height:180px"><p style="white-space:pre-wrap">이전 프롬프트: ${esc(reference.prompt)}</p>`
    : '기준 그림 없이 새 그림을 생성합니다.';
  document.getElementById('image_turn_status').textContent = `${imageTurns.length}개 생성 결과 · 원하는 그림에서 이어서 수정하거나 프롬프트를 다시 불러올 수 있습니다. 브라우저에 최근 30개를 기억합니다.`;
  document.getElementById('image_turns').innerHTML = imageTurns.map((turn, index) => {
    const url = `/api/image-generation/images/${turn.id}.jpg`;
    return `<article class="panel"><strong>${index + 1}번째 결과${turn.id === imageParentId ? ' · 현재 기준' : ''}</strong><p style="white-space:pre-wrap">${esc(turn.prompt)}</p><img src="${url}" alt="${index + 1}번째 생성 그림" loading="lazy" style="max-width:100%;max-height:240px"><p><a href="${url}?download=1" download="flux-${turn.id}.jpg">JPG 다운로드</a></p><button type="button" onclick="useImageTurn('${turn.id}')" ${imageConversationBusy ? 'disabled' : ''}>이 그림에서 이어하기</button><button type="button" onclick="reuseImagePrompt('${turn.id}')" ${imageConversationBusy ? 'disabled' : ''}>프롬프트 불러오기</button></article>`;
  }).join('');
}
function useImageTurn(id) {
  if (imageConversationBusy || !imageTurns.some(turn => turn.id === id)) return;
  imageParentId = id;
  document.getElementById('image_continue').checked = true;
  document.getElementById('image_prompt').value = '';
  saveImageTurns(); renderImageTurns();
  document.getElementById('image_prompt').focus();
}
function reuseImagePrompt(id) {
  if (imageConversationBusy) return;
  const turn = imageTurns.find(item => item.id === id);
  if (turn) { document.getElementById('image_prompt').value = turn.prompt; document.getElementById('image_prompt').focus(); }
}
function newImageConversation() {
  if (imageConversationBusy) return;
  imageTurns = []; imageParentId = '';
  document.getElementById('image_continue').checked = true;
  document.getElementById('image_prompt').value = '';
  document.getElementById('image_result').textContent = '';
  document.getElementById('image_status').textContent = '새 그림 대화를 시작합니다. 첫 그림 설명을 입력하세요.';
  localStorage.removeItem(imageTurnsKey() + ':lastJob');
  localStorage.removeItem('llmRoutingImageJob');
  saveImageTurns(); renderImageTurns();
}
function showGeneratedImage(job) {
  // Construct our own authenticated router URL; never use a backend-supplied URL.
  if (!/^[0-9a-f]{32}$/.test(job.id)) throw new Error('잘못된 이미지 작업 ID');
  const url = `/api/image-generation/images/${job.id}.jpg`;
  document.getElementById('image_result').innerHTML = `<img src="${url}" alt="생성한 이미지" style="max-width:100%;height:auto;display:block"><p><a href="${url}?download=1" download="flux-${job.id}.jpg">JPG 다운로드</a></p>`;
  document.getElementById('image_status').textContent = `완료 · ${job.width}×${job.height} · Seed ${job.seed} · ${job.elapsed_seconds || 0}초`;
  const turn = {id:job.id, prompt:String(job.prompt || ''), width:job.width, height:job.height, seed:job.seed, parent_job_id:job.parent_job_id || ''};
  imageTurns = [...imageTurns.filter(item => item.id !== job.id), turn].slice(-30);
  imageParentId = job.id;
  document.getElementById('image_prompt').value = '';
  saveImageTurns(); renderImageTurns();
}
function renderGcpStatus() {
  const config = state.google_ai_studio || {};
  const configured = Boolean(config.configured);
  const keyStatus = document.getElementById('gcp_key_status');
  keyStatus.textContent = configured ? '설정됨' : '미설정';
  keyStatus.className = `value ${configured ? 'ok' : 'error'}`;
  document.getElementById('gcp_model').textContent = config.model_id || '-';
  document.getElementById('gcp_base_url').textContent = config.base_url || '-';
  document.getElementById('gcp_test_button').disabled = !configured;
  document.getElementById('gcp_config_notice').textContent = configured
    ? `API Key가 설정되어 있습니다 (${config.key_source || 'configured'}). ${config.model_id || ''} 모델을 테스트할 수 있습니다.`
    : `API Key가 없습니다. cloud_gcp/gcp_settings.json의 api_key 또는 GEMINI_API_KEY 환경변수를 설정하세요.${config.error ? ' ' + config.error : ''}`;
}
let remoteGpuRows = [];
let remoteGpuRequest = 0;
let remoteRouterKey = '';
const remoteField = key => document.getElementById('remote_gpu_' + key);

function syncRemoteRouters(targets) {
  const peers = targets.filter(t => t.enabled && t.api_type === 'llm_routing');
  // Connection state can change without any edits to the router list.
  document.body.classList.toggle('multi-connected', peers.some(t => state.metrics?.[t.id]?.status === 'ok'));
  const key = JSON.stringify(peers.map(t => [t.id, t.name, t.host, t.port]));
  if (key === remoteRouterKey) return;
  remoteRouterKey = key;
  const select = remoteField('router');
  const current = select.value;
  remoteField('panel').hidden = !peers.length;
  select.innerHTML = '<option value="">조회할 라우터 선택</option>' + peers.map(t =>
    `<option value="${esc(t.id)}">${esc(t.name)} · ${esc(t.host)}:${esc(t.port)}</option>`).join('');
  select.value = peers.some(t => t.id === current) ? current : '';
  loadRemoteGpus(true);
}

async function loadRemoteGpus(reset = false) {
  const id = remoteField('router').value;
  const request = ++remoteGpuRequest;
  const filter = remoteField('filter');
  const previous = reset ? '' : filter.value;
  const summary = remoteField('summary');
  remoteGpuRows = [];
  remoteField('table').hidden = true;
  remoteField('rows').innerHTML = '';
  filter.innerHTML = '<option value="">전체 서버</option>';
  filter.value = '';
  filter.disabled = true;
  remoteField('refresh').disabled = true;
  summary.className = '';
  if (!id) {
    summary.textContent = '라우터를 선택하면 해당 라우터에 등록된 GPU 서버의 상태를 조회합니다.';
    return;
  }
  summary.textContent = '원격 라우터에서 서버 상태를 조회하는 중입니다…';
  try {
    const data = await api('/api/remote-gpu-status', {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({target_id:id})});
    if (request !== remoteGpuRequest) return;
    remoteGpuRows = data.targets;
    filter.innerHTML += remoteGpuRows.map(t =>
      `<option value="${esc(t.id)}">#${esc(t.api_number)} · ${esc(t.name)} · ${esc(t.model)}</option>`).join('');
    filter.value = remoteGpuRows.some(t => t.id === previous) ? previous : '';
    filter.disabled = !remoteGpuRows.length;
    renderRemoteGpus();
  } catch (err) {
    if (request !== remoteGpuRequest) return;
    summary.className = 'error';
    summary.textContent = '조회 실패 · ' + err.message;
  } finally {
    if (request === remoteGpuRequest) remoteField('refresh').disabled = false;
  }
}

function renderRemoteGpus() {
  const selected = remoteField('filter').value;
  const rows = remoteGpuRows.filter(t => !selected || t.id === selected);
  const states = {ok:['ok','연결 정상'], error:['error','연결 오류'], empty:['warn','가용 모델 없음'],
    disabled:['','사용 안 함'], unknown:['warn','미확인']};
  remoteField('summary').textContent = remoteGpuRows.length
    ? `등록 ${remoteGpuRows.length}대 · 연결 정상 ${remoteGpuRows.filter(t => t.status === 'ok').length}대 · 표시 ${rows.length}대`
    : '원격 라우터에 등록된 GPU 서버가 없습니다.';
  remoteField('table').hidden = !rows.length;
  remoteField('rows').innerHTML = rows.map(t => {
    const [cls, label] = states[t.status] || states.unknown;
    const checked = t.checked_at ? new Date(t.checked_at * 1000).toLocaleString('sv-SE',{timeZone:'Asia/Seoul'}) : '—';
    return `<tr><td class="${cls}">${label}</td><td>#${esc(t.api_number)} · ${esc(t.name)}</td>
      <td>${esc(t.host)}:${esc(t.port)}<br><small>${esc(t.api_type)}</small></td>
      <td>${esc(t.model || '—')}</td><td>${esc(t.gpu)}</td><td>${esc(checked)}</td></tr>`;
  }).join('');
}

const clientGroups = new Map();
function clientCards(peer, data) {
  const rows = data.targets;
  const router = data.router || {};
  const sum = key => rows.reduce((total, row) => total + Number(row[key] || 0), 0);
  const labels = {ok:'연결 정상', error:'연결 오류', disabled:'사용 안 함', empty:'가용 모델 없음', unknown:'미확인'};
  const field = (label, value) => `<dt>${label}</dt><dd>${esc(value ?? '—')}</dd>`;
  const summary = [
    metric('등록 LLM', rows.length), metric('연결 정상', rows.filter(t=>t.status==='ok').length),
    metric('실행 중', sum('active_requests')), metric('대기 요청', sum('pending_queue')),
    metric('전체 처리 프롬프트', sum('total_prompts')), metric('누적 LLM 동작시간', formatDuration(sum('total_response_seconds')))
  ].join('');
  const cards = rows.map(t => `<div class="runtime-card">
    <h3><span class="api-number">#${esc(t.api_number ?? '—')}</span>${esc(t.name || t.id)}</h3>
    <dl>
      <dt>상태</dt><dd class="${t.status==='ok'?'ok':t.status==='error'?'error':'warn'}">${labels[t.status] || '미확인'}</dd>
      ${field('서버 주소', t.host+':'+t.port)}
      ${field('모델', t.model || '—')}
      ${field('GPU', t.gpu)}
      ${field('서비스 uptime', t.uptime || '—')}
      ${field('누적 동작시간', t.total_response_seconds == null ? '—' : formatDuration(t.total_response_seconds))}
      ${field('최근 동작시간', formatSeconds(t.last_response_seconds))}
      ${field('최근 동작시각', t.last_seen_at || '—')}
      ${field('Queue', t.queue_state)}
      ${field('실행 / 대기', (t.active_requests ?? '—')+' / '+(t.pending_queue ?? '—'))}
    </dl></div>`).join('');
  return `<div class="grid">${summary}</div><div class="runtime-cards">
    <div class="runtime-card router-card"><h3>LLM Router</h3><dl>
      ${field('라우터', peer.name || peer.id)}
      ${field('주소', peer.host+':'+peer.port)}
      ${field('uptime', router.uptime)}
      ${field('시작 시각', router.started_at && new Date(router.started_at).toLocaleString())}
      ${field('조회 시각', new Date().toLocaleTimeString())}
    </dl></div>${cards || '<p>등록된 GPU 서버가 없습니다.</p>'}</div>`;
}

async function refreshClients() {
  if (!document.getElementById('multiClient').classList.contains('active')) return;
  const container = document.getElementById('clientGroups');
  const peers = (state.targets || []).filter(t => t.enabled && t.api_type === 'llm_routing');
  const keys = peers.map(t => JSON.stringify([t.id,t.host,t.port,t.name]));
  for (const [key, group] of clientGroups) {
    if (!keys.includes(key)) { group.node.remove(); clientGroups.delete(key); }
  }
  if (!peers.length) {
    container.textContent = 'LLM 리스트에서 Multi-connect 라우터를 등록하고 사용 설정하세요.';
    return;
  }
  if (!clientGroups.size) container.textContent = '';
  await Promise.all(peers.map(async (peer, index) => {
    const key = keys[index];
    let group = clientGroups.get(key);
    if (!group) {
      const node = document.createElement('div');
      node.innerHTML = '<h3></h3><div role="status">연결 상태 조회 중…</div>';
      node.firstElementChild.textContent = (peer.name || peer.id)+' · '+peer.host+':'+peer.port;
      container.appendChild(node);
      group = {node, busy:false};
      clientGroups.set(key, group);
    }
    if (group.busy) return;
    group.busy = true;
    const panel = group.node.lastElementChild;
    try {
      const data = await api('/api/remote-gpu-status', {method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({target_id:peer.id})});
      panel.innerHTML = clientCards(peer,data);
    } catch (error) {
      panel.textContent = '원격 라우터 조회 실패 · '+error.message;
    } finally { group.busy = false; }
  }));
}

function renderTargets() {
  const targets = state.targets || [];
  syncRemoteRouters(targets);
  refreshClients();
  const metrics = state.metrics || {};
  const local = state.local || {};
  const duplicateIds = new Set(state.duplicate_target_ids || []);
  const duplicateCount = duplicateIds.size;
  const totalProcessingSeconds = targets.reduce((n,t)=>n+Number(metrics[t.id]?.total_response_seconds||0),0);
  const latestResponseSeconds = Number(latestTargetMetric(targets, metrics).last_response_seconds || 0);
  document.getElementById('targetMetrics').innerHTML = [
    metric('등록 LLM', targets.length),
    metric('활성 LLM', targets.filter(t => t.enabled).length),
    metric('로컬 IP', local.primary_ip || '-'),
    metric('라우터 uptime', state.uptime || ''),
    metric('라우터 시작', state.started_at ? new Date(state.started_at).toLocaleString() : '-'),
    metric('중복 항목', duplicateCount),
    metric('전체 pending queue', targets.reduce((n,t)=>n+(metrics[t.id]?.pending_queue||0),0)),
    metric('전체 처리 prompt', targets.reduce((n,t)=>n+(metrics[t.id]?.total_prompts||0),0)),
    metric('누적 LLM 동작시간', formatDuration(totalProcessingSeconds)),
    metric('최근 LLM 동작시간', formatSeconds(latestResponseSeconds)),
    metric('최근 LLM 동작시각', latestTargetActivity(targets, metrics))
  ].join('');
  document.getElementById('runtimeCards').innerHTML = [
    `<div class="runtime-card router-card">
      <h3>LLM Router</h3>
      <dl>
        <dt>uptime</dt><dd>${esc(state.uptime || '-')}</dd>
        <dt>로컬 IP</dt><dd>${esc(local.primary_ip || '-')}</dd>
        <dt>서비스 URL</dt><dd>${esc(local.service_url || '-')}</dd>
        <dt>동작시간</dt><dd>${esc(formatDuration(routerRunningSeconds()))}</dd>
        <dt>시작 시각</dt><dd>${esc(state.started_at ? new Date(state.started_at).toLocaleString() : '-')}</dd>
        <dt>최근 LLM 동작</dt><dd>${esc(latestTargetActivity(targets, metrics))}</dd>
      </dl>
    </div>`,
    ...targets.map(t => {
      const m = metrics[t.id] || {};
      const cls = m.status === 'ok' ? 'ok' : (m.status === 'error' ? 'error' : 'warn');
      const selectedGpuDevice = m.selected_gpu_device || t.selected_gpu_label || m.gpu_info || t.gpu_info || '-';
      return `<div class="runtime-card">
        <h3><span class="api-number">#${esc(t.api_number || '-')}</span>${esc(t.name || t.model || t.id)}</h3>
        <dl>
          <dt>API 번호</dt><dd>#${esc(t.api_number || '-')}</dd>
          <dt>모델</dt><dd>${esc(t.model || '-')}</dd>
          <dt>GPU</dt><dd>${esc(selectedGpuDevice)}</dd>
          <dt>상태</dt><dd><span class="${cls}">${esc(m.status || 'unknown')}</span></dd>
          <dt>사용 여부</dt><dd>${esc(t.enabled ? '사용' : '비사용')}</dd>
          <dt>서비스 uptime</dt><dd>${esc(m.uptime || '-')}</dd>
          <dt>누적 동작시간</dt><dd>${esc(formatDuration(m.total_response_seconds || 0))}</dd>
          <dt>최근 동작시간</dt><dd>${esc(formatSeconds(m.last_response_seconds || 0))}</dd>
          <dt>최근 동작시각</dt><dd>${esc(m.last_seen_at || '-')}</dd>
          <dt>Queue</dt><dd>${esc(m.queue_state || 'idle')} ${m.active_requests||0}/${m.pending_queue||0}</dd>
        </dl>
      </div>`;
    })
  ].join('');
  document.getElementById('duplicateNotice').textContent = duplicateCount
    ? `중복된 LLM 서버 항목 ${duplicateCount}개가 있습니다. 같은 API/IP/PORT/모델/GPU 조합은 노란색으로 표시됩니다.`
    : '';
  document.getElementById('targetRows').innerHTML = targets.map(t => {
    const m = metrics[t.id] || {};
    const cls = m.status === 'ok' ? 'ok' : (m.status === 'error' ? 'error' : 'warn');
    const selectedGpuDevice = m.selected_gpu_device || t.selected_gpu_label || m.gpu_info || t.gpu_info || '';
    const ifconfigIps = m.ifconfig_ips ? `<br><small>ifconfig: ${esc(m.ifconfig_ips)}</small>` : '';
    const duplicateBadge = duplicateIds.has(t.id) ? '<br><span class="duplicate-badge">중복</span>' : '';
    return `<tr class="${duplicateIds.has(t.id) ? 'duplicate-row' : ''}">
      <td><span class="${cls}">${esc(m.status || 'unknown')}</span><br>${t.enabled ? 'enabled' : 'disabled'}${duplicateBadge}</td>
      <td><strong>#${esc(t.api_number || '-')}</strong><br><small>/api/generate/${esc(t.api_number || '')}</small></td>
      <td>${esc(t.name)}<br><small>${esc(t.id)}</small></td>
      <td>${esc(t.host)}:${esc(t.port)}<br><small>${esc(t.api_type)}${t.proxy_port ? ` / proxy :${esc(t.proxy_port)}` : ''}</small>${ifconfigIps}</td>
      <td>${esc(t.model)}</td>
      <td>${esc(m.gpu_type || t.gpu_type)}<br><small>${esc(selectedGpuDevice)}</small><br><small>selected: ${esc(t.selected_gpu || 'auto')}</small></td>
      <td>${esc(m.queue_state || 'idle')}<br>active ${m.active_requests||0}, pending ${m.pending_queue||0}/${m.queue_max_per_target||10}</td>
      <td>${m.total_prompts||0}</td>
      <td>누적 ${esc(formatDuration(m.total_response_seconds||0))}<br><small>최근 ${esc(formatSeconds(m.last_response_seconds||0))}</small><br><small>${esc(m.last_seen_at||'-')}</small></td>
      <td>평균 ${esc(formatSeconds(m.average_response_seconds||0))}<br><small>${esc(m.last_error||'')}</small></td>
      <td><button onclick='editTarget(${JSON.stringify(t)})'>편집</button> <button onclick="setTargetEnabled('${t.id}', ${t.enabled ? 'false' : 'true'})">${t.enabled ? '사용 안함' : '사용'}</button> <button class="danger" onclick="deleteTarget('${t.id}')">삭제</button></td>
    </tr>`;
  }).join('');
}
function historyLabel(item) {
  const title = item.name || item.model || 'LLM';
  const address = `${item.host || ''}:${item.port || ''}`;
  const model = item.model ? ` / ${item.model}` : '';
  const gpu = item.selected_gpu ? ` / GPU ${item.selected_gpu}` : '';
  return `${title} - ${address}${model}${gpu}`;
}
function renderTargetHistory() {
  const select = document.getElementById('target_history');
  const currentValue = select.value;
  const history = state.target_history || [];
  select.innerHTML = '<option value="">저장된 입력 히스토리</option>' + history.map((item, index) => {
    const savedAt = item.saved_at ? ` (${item.saved_at})` : '';
    return `<option value="${index}">${esc(historyLabel(item) + savedAt)}</option>`;
  }).join('');
  if (currentValue && Number(currentValue) < history.length) {
    select.value = currentValue;
  }
}
function renderService() {
  const service = state.service || {};
  const clients = service.clients || [];
  const targets = state.targets || [];
  const metrics = state.metrics || {};
  const totalPending = targets.reduce((n,t)=>n+(metrics[t.id]?.pending_queue||0),0);
  const totalActive = targets.reduce((n,t)=>n+(metrics[t.id]?.active_requests||0),0);
  document.getElementById('serviceMetrics').innerHTML = [
    metric('접속 prompt 클라이언트', service.client_count || 0),
    metric('전체 클라이언트 요청', clients.reduce((n,c)=>n+(c.prompt_count||0),0)),
    metric('Active 요청', totalActive),
    metric('Pending prompts', totalPending),
    metric('총 QPS', clients.reduce((n,c)=>n+(c.qps||0),0).toFixed(3)),
    metric('상태 갱신 주기', `${state.status_refresh_seconds || 10}s`),
    metric('라우터 uptime', state.uptime || '')
  ].join('');
  document.getElementById('serviceTargetRows').innerHTML = targets.map(t => {
    const m = metrics[t.id] || {};
    const stateText = m.activity_state || m.queue_state || 'idle';
    const cls = m.status === 'ok' ? 'ok' : (m.status === 'error' ? 'error' : 'warn');
    const stateCls = stateText === 'active' ? 'ok' : (stateText === 'pending' ? 'warn' : '');
    const probeText = m.last_health_probe_at ? new Date(Number(m.last_health_probe_at) * 1000).toLocaleTimeString() : '-';
    const ifconfigIps = m.ifconfig_ips ? `<br><small>ifconfig: ${esc(m.ifconfig_ips)}</small>` : '';
    return `<tr>
      <td>${esc(t.name)}<br><small>${esc(t.id)}</small></td>
      <td>${esc(t.host)}:${esc(t.port)}<br><small>${esc(t.api_type)}${t.proxy_port ? ` / proxy :${esc(t.proxy_port)}` : ''}</small>${ifconfigIps}</td>
      <td>${esc(t.model || 'server-default')}</td>
      <td><span class="${cls}">${esc(m.status || 'unknown')}</span><br><span class="${stateCls}">${esc(stateText)}</span></td>
      <td>${m.active_requests || 0}</td>
      <td>${m.pending_queue || 0}/${m.queue_max_per_target || 10}</td>
      <td>${Number(m.last_response_seconds || 0).toFixed(2)}s<br><small>${esc(m.last_error || '')}</small></td>
      <td>${esc(probeText)}<br><small>${esc(m.last_seen_at || '')}</small></td>
    </tr>`;
  }).join('');
  document.getElementById('clientRows').innerHTML = clients.map(c => `<tr><td>${esc(c.client)}</td><td>${c.prompt_count}</td><td>${c.qps}</td><td>${c.last_response_seconds}s</td><td>${esc(c.last_seen)}</td></tr>`).join('');
}
function renderLocal() {
  const local = state.local || {};
  const webdav = local.webdav_report || {};
  document.getElementById('localMetrics').innerHTML = [
    metric('호스트', local.hostname || ''),
    metric('로컬 IP', local.primary_ip || '-'),
    metric('IPv4 주소', (local.ipv4_addresses || []).join(', ') || '-'),
    metric('서비스 URL', local.service_url || '-'),
    metric('CPU cores', local.cpu_count || 0),
    metric('Load avg', (local.load_average || []).join(', ')),
    metric('로컬 GPU', local.gpu_summary || ''),
    metric('GPU source', local.gpu_source || ''),
    metric('서비스 uptime', local.service_uptime || '')
  ].join('');
  document.getElementById('webdavStatus').textContent = JSON.stringify(webdav, null, 2);
  document.getElementById('gpuStatus').textContent = local.gpu_status || '';
  document.getElementById('accessLog').textContent = JSON.stringify(local.access_log || [], null, 2);
}
async function testWebdavSettings() {
  const box = document.getElementById('webdavStatus');
  box.textContent = 'WebDAV 설정을 확인 중입니다...';
  try {
    const data = await api('/api/webdav-test', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
    box.textContent = JSON.stringify(data, null, 2);
    await refresh();
  } catch (err) {
    box.textContent = String(err);
  }
}
function renderTestTargets() {
  const select = document.getElementById('test_target');
  const ocrSelect = document.getElementById('ocr_target');
  const previousValue = select.value || selectedTestTargetId;
  const previousOcrValue = ocrSelect.value;
  const enabledTargets = (state.targets || []).filter(t=>t.enabled);
  const gcp = state.google_ai_studio || {};
  const selectableTargets = [...enabledTargets];
  if (gcp.configured && gcp.target_id) {
    selectableTargets.push({id:gcp.target_id, name:'Google AI Studio', model:gcp.model_id});
  }
  select.innerHTML = '<option value="">자동 선택</option>' + selectableTargets.map(t => `<option value="${esc(t.id)}">${esc(t.name)} (${esc(t.model)})</option>`).join('');
  ocrSelect.innerHTML = '<option value="">자동 선택</option>' + enabledTargets.map(t => `<option value="${esc(t.id)}">${esc(t.name)} (${esc(t.model)})</option>`).join('');
  if (previousValue && selectableTargets.some(t => t.id === previousValue)) {
    select.value = previousValue;
  } else {
    select.value = '';
    selectedTestTargetId = '';
    localStorage.removeItem('llmRoutingTestTargetId');
  }
  ocrSelect.value = enabledTargets.some(t => t.id === previousOcrValue) ? previousOcrValue : '';
  renderAutoTargetRows(enabledTargets);
  loadPromptTestModels();
}
async function loadPromptTestModels(force = false) {
  const targetId = document.getElementById('test_target').value;
  const target = (state.targets || []).find(item => item.id === targetId);
  const gcp = state.google_ai_studio || {};
  const isGcp = Boolean(targetId && targetId === gcp.target_id && gcp.configured);
  const key = JSON.stringify([targetId, target?.host, target?.port, target?.api_type, target?.model, isGcp ? gcp.model_id : '']);
  if (!force && key === testModelLookupKey) return;
  testModelLookupKey = key;
  const sequence = ++testModelLookupSequence;
  const select = document.getElementById('test_model');
  const status = document.getElementById('test_model_status');
  const storageKey = `llmRoutingTestModel:${targetId}`;
  const previousModel = localStorage.getItem(storageKey) || target?.model || '';
  select.disabled = true;
  select.innerHTML = '<option value="">모델 목록 조회 중...</option>';
  if (!targetId) {
    select.innerHTML = '<option value="">자동 선택된 서버의 등록 모델 사용</option>';
    status.textContent = '모델을 직접 선택하려면 서버를 먼저 선택하세요.';
    return;
  }
  if (isGcp) {
    select.innerHTML = `<option value="${esc(gcp.model_id)}">${esc(gcp.model_id)}</option>`;
    status.textContent = 'Google AI Studio 설정에 등록된 모델을 사용합니다.';
    return;
  }
  status.textContent = '선택한 서버의 모델 목록을 조회 중입니다...';
  try {
    const data = await api('/api/models', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({target_id:targetId})});
    // Ignore a late response after another server/lookup has been selected.
    if (sequence !== testModelLookupSequence) return;
    const models = [...new Set((data.models || []).filter(model => typeof model === 'string' && model))];
    if (!models.length) throw new Error('서버에 사용 가능한 모델이 없습니다. 다운로드 후 새로고침하세요.');
    select.innerHTML = models.map(model => `<option value="${esc(model)}">${esc(model)}</option>`).join('');
    select.value = models.includes(previousModel) ? previousModel : models[0];
    select.disabled = false;
    localStorage.setItem(storageKey, select.value);
    status.textContent = `${models.length}개 모델 · 선택한 모델로 이번 요청을 전송합니다. 이미지 첨부 시 비전 지원 모델을 선택하세요.`;
    syncConnectionMonitors();
  } catch (err) {
    if (sequence !== testModelLookupSequence) return;
    select.innerHTML = '<option value="">모델 조회 실패</option>';
    status.textContent = String(err);
  }
}
function renderAutoTargetRows(enabledTargets) {
  const metrics = state.metrics || {};
  document.getElementById('autoTargetSummary').textContent = enabledTargets.length
    ? `자동 선택 후보 ${enabledTargets.length}개`
    : '자동 선택 가능한 활성 LLM이 없습니다.';
  document.getElementById('autoTargetRows').innerHTML = enabledTargets.map(t => {
    const m = metrics[t.id] || {};
    const gpuType = m.gpu_type || t.gpu_type || '';
    const gpuInfo = m.selected_gpu_device || t.selected_gpu_label || m.gpu_info || t.gpu_info || '';
    return `<tr>
      <td>${esc(t.name)}<br><small>${esc(t.id)}</small></td>
      <td>${esc(t.host)}:${esc(t.port)}<br><small>${esc(t.api_type)}${t.proxy_port ? ` / proxy :${esc(t.proxy_port)}` : ''}</small></td>
      <td>${esc(t.model || '')}</td>
      <td>${esc(gpuType)}<br><small>${esc(t.selected_gpu_label || gpuInfo)}</small><br><small>selected: ${esc(t.selected_gpu || 'auto')}</small></td>
      <td>${esc(m.queue_state || 'idle')}<br>active ${m.active_requests || 0}, pending ${m.pending_queue || 0}/${m.queue_max_per_target || 10}</td>
    </tr>`;
  }).join('');
}
function setModelOptions(models, selectedModel = '') {
  const select = document.getElementById('model_select');
  const currentModel = selectedModel || document.getElementById('model').value;
  select.innerHTML = '<option value="">모델 목록</option>' + models.map(model => `<option value="${esc(model)}">${esc(model)}</option>`).join('');
  if (currentModel && models.includes(currentModel)) {
    select.value = currentModel;
  }
}
function setGpuOptions(gpus, selectedGpu = '') {
  const select = document.getElementById('selected_gpu');
  const currentGpu = selectedGpu || select.value;
  select.innerHTML = '<option value="">GPU 자동 선택</option>' + gpus.map(gpu => `<option value="${esc(gpu.value)}">${esc(gpu.label || gpu.value)}</option>`).join('');
  if (currentGpu && gpus.some(gpu => gpu.value === currentGpu)) {
    select.value = currentGpu;
  } else if (currentGpu) {
    select.innerHTML += `<option value="${esc(currentGpu)}">GPU ${esc(currentGpu)} (저장됨)</option>`;
    select.value = currentGpu;
  }
}
function updateRelayForm() {
  const relay = document.getElementById('api_type').value === 'llm_routing';
  document.getElementById('relay_help').hidden = !relay;
  document.getElementById('password').placeholder = relay ? '원격 전용 암호 또는 기존 메인 암호' : 'PASS';
  for (const key of ['proxy_port','selected_gpu','gpu_type','gpu_info']) {
    document.getElementById(key).disabled = relay;
  }
}
async function editTarget(t) {
  for (const key of ['target_id','name','host','port','proxy_port','model','api_type','gpu_type','gpu_info','selected_gpu','selected_gpu_label','access_id','password','notes']) {
    const id = key === 'target_id' ? 'target_id' : key;
    const value = key === 'target_id' ? t.id : t[key];
    document.getElementById(id).value = value || '';
  }
  document.getElementById('enabled').checked = Boolean(t.enabled);
  updateRelayForm();
  setModelOptions([], t.model || '');
  setGpuOptions([], t.selected_gpu || '');
  document.getElementById('model_status').textContent = '편집할 서버의 모델/GPU 목록을 조회합니다...';
  await loadModels(true);
}
function applyTargetHistory() {
  const select = document.getElementById('target_history');
  const item = (state.target_history || [])[Number(select.value)];
  if (!item) return;
  const keepTargetId = document.getElementById('target_id').value;
  for (const key of ['name','host','port','proxy_port','model','api_type','gpu_type','gpu_info','selected_gpu','selected_gpu_label','access_id','password','notes']) {
    document.getElementById(key).value = item[key] || '';
  }
  document.getElementById('target_id').value = keepTargetId;
  document.getElementById('enabled').checked = item.enabled !== false;
  updateRelayForm();
  setModelOptions([], item.model || '');
  setGpuOptions([], item.selected_gpu || '');
  document.getElementById('model_status').textContent = '히스토리 입력값을 적용했습니다.';
}
function clearForm() {
  for (const id of ['target_id','name','host','port','proxy_port','model','gpu_type','gpu_info','selected_gpu_label','access_id','password','notes']) document.getElementById(id).value = '';
  document.getElementById('api_type').value = 'ollama';
  updateRelayForm();
  document.getElementById('enabled').checked = true;
  setModelOptions([]);
  setGpuOptions([]);
  document.getElementById('model_status').textContent = '';
}
async function loadModels(preserveSelectionOnError = false) {
  const status = document.getElementById('model_status');
  const payload = {};
  for (const id of ['host','port','api_type','access_id','password']) payload[id] = document.getElementById(id).value;
  if (payload.api_type === 'llm_routing' && payload.password === '********') {
    const saved = state.targets.find(t => t.id === document.getElementById('target_id').value);
    if (!saved || saved.api_type !== payload.api_type || saved.host !== payload.host || saved.port !== Number(payload.port) || (saved.access_id || '') !== payload.access_id.trim()) {
      status.textContent = '주소나 ID에 맞는 원격 라우터 암호를 다시 입력하세요.';
      return;
    }
    payload.target_id = saved.id;
  }
  status.textContent = '모델 목록을 조회 중입니다...';
  try {
    const data = await api('/api/models', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
    setModelOptions(data.models || []);
    setGpuOptions(data.gpus || []);
    const gpuText = (data.gpus || []).length ? `, GPU ${(data.gpus || []).length}개` : '';
    status.textContent = payload.api_type === 'llm_routing'
      ? '원격 라우터에 연결했습니다. auto로 두면 원격 라우터가 모델을 선택합니다.'
      : `${(data.models || []).length}개 모델${gpuText}를 찾았습니다.`;
  } catch (err) {
    if (!preserveSelectionOnError) {
      setModelOptions([]);
      setGpuOptions([]);
    }
    status.textContent = String(err);
  }
}
async function saveTarget() {
  const payload = {};
  for (const id of ['target_id','name','host','port','proxy_port','model','api_type','gpu_type','gpu_info','selected_gpu','access_id','password','notes']) payload[id === 'target_id' ? 'id' : id] = document.getElementById(id).value;
  const gpuSelect = document.getElementById('selected_gpu');
  payload.selected_gpu_label = gpuSelect.value ? (gpuSelect.options[gpuSelect.selectedIndex]?.textContent || '') : '';
  const selectedMatch = payload.selected_gpu_label.match(/^\\s*GPU\\s+([^:\\s]+)/i);
  if (payload.selected_gpu && selectedMatch && selectedMatch[1] !== payload.selected_gpu) {
    payload.selected_gpu_label = '';
  }
  payload.enabled = document.getElementById('enabled').checked;
  try {
    await api('/api/targets', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
  } catch (err) {
    document.getElementById('model_status').textContent = err.message;
    return;
  }
  clearForm(); await refresh();
  syncConnectionMonitors(true);
}
async function setTargetEnabled(id, enabled) {
  await api('/api/target-enabled', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id, enabled})});
  await refresh();
}
async function deleteTarget(id) {
  await api('/api/delete-target', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id})});
  await refresh();
}
function showOcrSource(panelId) {
  document.querySelectorAll('.ocr-source-tab').forEach(tab => {
    const active = tab.dataset.ocrSource === panelId;
    tab.classList.toggle('active', active);
    tab.setAttribute('aria-selected', String(active));
  });
  document.querySelectorAll('.ocr-source-panel').forEach(panel => panel.classList.toggle('active', panel.id === panelId));
  if (panelId === 'ocr_clipboard_panel') document.getElementById('ocr_paste_zone').focus();
}
function imageFromClipboardEvent(event) {
  const item = Array.from(event.clipboardData?.items || []).find(value => String(value.type || '').startsWith('image/'));
  return item ? item.getAsFile() : null;
}
async function imageData(file) {
  if (!file) throw new Error('OCR에 사용할 이미지를 먼저 선택하거나 붙여넣어 주세요.');
  if (!String(file.type || '').startsWith('image/')) throw new Error('이미지 파일만 사용할 수 있습니다.');
  if (file.size > 15 * 1024 * 1024) throw new Error('이미지 크기는 15MB 이하여야 합니다.');
  return await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = String(reader.result || '');
      resolve({dataUrl, base64: dataUrl.includes(',') ? dataUrl.split(',', 2)[1] : dataUrl});
    };
    reader.onerror = () => reject(reader.error || new Error('이미지를 읽지 못했습니다.'));
    reader.readAsDataURL(file);
  });
}
async function setOcrImage(file, sourceLabel) {
  const data = await imageData(file);
  ocrImageFile = file;
  document.getElementById('ocr_preview').innerHTML = `<img src="${data.dataUrl}" alt="OCR preview">`;
  document.getElementById('ocr_status').textContent = `${sourceLabel}: ${file.name || 'clipboard image'} (${Math.ceil(file.size / 1024)}KB)`;
}
async function readOcrClipboard() {
  const status = document.getElementById('ocr_status');
  try {
    if (!navigator.clipboard?.read) throw new Error('clipboard read unavailable');
    const items = await navigator.clipboard.read();
    for (const item of items) {
      const type = item.types.find(value => value.startsWith('image/'));
      if (!type) continue;
      const blob = await item.getType(type);
      await setOcrImage(new File([blob], `clipboard_${Date.now()}.png`, {type}), '클립보드 이미지');
      return;
    }
    throw new Error('클립보드에 이미지가 없습니다.');
  } catch (err) {
    document.getElementById('ocr_paste_zone').focus();
    status.textContent = `${String(err)} Ctrl+V 또는 Cmd+V로 붙여넣어 주세요.`;
  }
}
async function runOcr() {
  const status = document.getElementById('ocr_status');
  const startedAt = performance.now();
  status.textContent = '이미지를 준비하는 중입니다...';
  setMarkdownContent('ocr_result', '');
  document.getElementById('ocr_raw_result').textContent = 'Running...';
  try {
    const dataUrl = await imageData(ocrImageFile);
    const prompt = document.getElementById('ocr_prompt').value.trim();
    if (!prompt) throw new Error('OCR 지시문을 입력해 주세요.');
    const payload = {
      prompt,
      images: [dataUrl.base64],
      target_id: document.getElementById('ocr_target').value,
      client_id: 'web-ui-ocr'
    };
    status.textContent = 'OCR 처리 중...';
    const data = await api('/api/generate', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
    const elapsed = (performance.now() - startedAt) / 1000;
    setMarkdownContent('ocr_result', data.response || 'OCR 결과가 없습니다.');
    document.getElementById('ocr_raw_result').textContent = JSON.stringify(data, null, 2);
    status.textContent = `OCR 완료: ${elapsed.toFixed(2)}초 / ${selectedTargetLabel(data)}`;
  } catch (err) {
    const elapsed = (performance.now() - startedAt) / 1000;
    const message = err.data?.error || String(err);
    setMarkdownContent('ocr_result', message);
    document.getElementById('ocr_raw_result').textContent = err.data ? JSON.stringify(err.data, null, 2) : String(err);
    status.textContent = `OCR 오류 (${elapsed.toFixed(2)}초)`;
  }
  await refresh();
}
function clearOcr() {
  ocrImageFile = null;
  document.getElementById('ocr_image').value = '';
  document.getElementById('ocr_preview').textContent = '선택된 이미지가 없습니다.';
  document.getElementById('ocr_status').textContent = '대기';
  setMarkdownContent('ocr_result', '');
  document.getElementById('ocr_raw_result').textContent = '';
}
async function sendPrompt() {
  const select = document.getElementById('test_target');
  selectedTestTargetId = select.value;
  if (selectedTestTargetId) {
    localStorage.setItem('llmRoutingTestTargetId', selectedTestTargetId);
  } else {
    localStorage.removeItem('llmRoutingTestTargetId');
  }
  if (promptHistoryEnabled()) await loadPromptTestHistory();
  const prompt = document.getElementById('test_prompt').value;
  const searching = /^기억\\s*검색(?:[\\s:：,]|$)/u.test(prompt.trim());
  const requestTargetId = selectedTestTargetId;
  let payload;
  try {
    const modelSelect = document.getElementById('test_model');
    const gcpTargetId = (state.google_ai_studio || {}).target_id;
    const memoryCommand = searching || /^(?:(?:기억해|기억킬)(?:[\\s:：,]|$)|기억\\s?내용$)/u.test(prompt.trim());
    if (!memoryCommand && requestTargetId && requestTargetId !== gcpTargetId && (modelSelect.disabled || !modelSelect.value)) {
      throw new Error('모델 목록 조회 완료 후 사용할 모델을 선택하세요. 조회 실패 시 모델 목록을 새로고침하세요.');
    }
    const selectedModel = requestTargetId ? modelSelect.value : '';
    payload = searching ? {user_id:memoryOwnerId(), prompt} : {...await promptTestPayload('web-ui'), target_id: requestTargetId};
    if (selectedModel) payload.model = selectedModel;
  }
  catch (err) { document.getElementById('test_status').textContent = err.message; return; }
  const startedAt = performance.now();
  let elapsedTimer = window.setInterval(() => {
    document.getElementById('test_elapsed').textContent = `${((performance.now() - startedAt) / 1000).toFixed(1)}s`;
  }, 100);
  document.getElementById('test_status').textContent = '전송 중';
  document.getElementById('test_selected_target').textContent = `${select.options[select.selectedIndex]?.textContent || '자동 선택'} / ${payload.model || '서버 등록 모델'}`;
  document.getElementById('test_response_time').textContent = '-';
  setAnswer('');
  document.getElementById('test_result').textContent = 'Running...';
  try {
    if (!searching) payload = await resolveStoredDocumentFiles(payload);
    let data = searching ? await api('/api/generate', {method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({user_id:payload.user_id,prompt})}) : await sendPromptPages('/api/generate', payload);
    if (data.memory?.confirmation_required) {
      setAnswer(data.response || '삭제 대상을 확인해 주세요.');
      const approved = window.confirm(`${data.response}\n\n확인: 위 기억 삭제 / 취소: 삭제하지 않음`);
      data = await api('/api/generate', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({user_id:payload.user_id, client_id:payload.client_id,
          prompt:`기억킬 ${approved ? '확인' : '취소'} ${data.memory.confirmation_token}`})
      });
    }
    const elapsedSeconds = (performance.now() - startedAt) / 1000;
    document.getElementById('test_status').textContent = '완료';
    document.getElementById('test_elapsed').textContent = `${elapsedSeconds.toFixed(2)}s`;
    document.getElementById('test_response_time').textContent = `${Number(data.response_seconds || elapsedSeconds).toFixed(2)}s`;
    document.getElementById('test_selected_target').textContent = selectedTargetLabel(data);
    if (data.memory?.action === 'search') {
      const answer = document.getElementById('test_answer');
      answer.dataset.markdown = data.response;
      answer.classList.add('source-mode');
      answer.textContent = data.response;
      showSearchPhotos(document.getElementById('test_search_photos'),payload.user_id,data.memory.photos);
    } else setAnswer(promptResponseDetails(data));
    document.getElementById('test_result').textContent = JSON.stringify(data, null, 2);
    if (!searching) await rememberPromptExchange(prompt, data.response, data);
  } catch (err) {
    const elapsedSeconds = (performance.now() - startedAt) / 1000;
    document.getElementById('test_status').textContent = '오류';
    document.getElementById('test_elapsed').textContent = `${elapsedSeconds.toFixed(2)}s`;
    document.getElementById('test_response_time').textContent = '-';
    const errorData = err.data || {};
    document.getElementById('test_selected_target').textContent = errorData.llm_dispatch_target
      ? `${errorData.llm_dispatch_target.target_name || ''} / ${errorData.last_model || errorData.llm_dispatch_target.model || ''}`
      : '-';
    setAnswer((errorData.routing_messages || [String(err)]).join('\\n'));
    document.getElementById('test_result').textContent = err.data
      ? JSON.stringify(err.data, null, 2)
      : String(err);
  } finally {
    window.clearInterval(elapsedTimer);
  }
  await refresh();
}
function selectedTargetLabel(data) {
  return `${data.target_name || ''} / ${data.model || ''} / ${data.target_host || ''}:${data.target_port || ''} / GPU ${data.selected_gpu || 'auto'}`;
}
function renderCompareResults(results) {
  document.getElementById('compareRows').innerHTML = results.map(item => {
    const cls = item.ok ? 'ok' : 'error';
    const status = item.ok ? 'ok' : 'error';
    const response = item.ok ? (item.response || '') : (item.error || '');
    const selectedGpu = item.selected_gpu_device || item.selected_gpu_label || item.selected_gpu || 'auto';
    return `<tr>
      <td><span class="${cls}">${esc(status)}</span></td>
      <td>${esc(item.target_name)}<br><small>${esc(item.target_id)}</small></td>
      <td>${esc(item.model || '')}</td>
      <td>${esc(item.gpu_type || '')}<br><small>${esc(selectedGpu)}</small></td>
      <td>${Number(item.response_seconds || 0).toFixed(2)}s</td>
      <td><div class="compare-response">${esc(response)}</div></td>
    </tr>`;
  }).join('');
}
function promptResponseDetails(data) {
  const selectedGpu = data.selected_gpu_device || data.selected_gpu_label || data.selected_gpu || 'auto';
  const routingMessages = (data.routing_messages || []).map(message => `> ${message}`);
  const lines = [
    `### ${data.target_name || ''}`,
    `- Target: ${data.target_host || ''}:${data.target_port || ''}`,
    `- API: ${data.api_type || ''}`,
    `- Model: ${data.model || ''}`,
    ...(data.upstream_target ? [`- 원격 실행 대상: ${data.upstream_target.target_name} / ${data.upstream_target.selected_gpu_device || 'auto'}`] : []),
    `- GPU: ${`${data.gpu_type || ''} ${data.gpu_info || ''}`.trim()}`,
    `- Selected GPU: ${selectedGpu}`,
    `- Elapsed: ${Number(data.response_seconds || 0).toFixed(2)}s`,
    '',
    ...routingMessages,
    ...(routingMessages.length ? [''] : []),
    data.response || ''
  ];
  return lines.join('\\n');
}
async function compareAllPrompts() {
  if (promptHistoryEnabled()) await loadPromptTestHistory();
  let payload;
  try { payload = await promptTestPayload('web-ui-compare'); }
  catch (err) { document.getElementById('test_status').textContent = err.message; return; }
  const startedAt = performance.now();
  let elapsedTimer = window.setInterval(() => {
    document.getElementById('test_elapsed').textContent = `${((performance.now() - startedAt) / 1000).toFixed(1)}s`;
  }, 100);
  document.getElementById('test_status').textContent = '전체 비교 중';
  document.getElementById('test_response_time').textContent = '-';
  setAnswer('');
  document.getElementById('test_result').textContent = 'Running comparison...';
  document.getElementById('compareRows').innerHTML = '';
  try {
    const data = await sendPromptPages('/api/compare', payload);
    const elapsedSeconds = (performance.now() - startedAt) / 1000;
    const results = data.results || [];
    const successCount = results.filter(item => item.ok).length;
    document.getElementById('test_status').textContent = `비교 완료 ${successCount}/${results.length}`;
    document.getElementById('test_elapsed').textContent = `${elapsedSeconds.toFixed(2)}s`;
    document.getElementById('test_response_time').textContent = `${Number(data.response_seconds || elapsedSeconds).toFixed(2)}s`;
    document.getElementById('test_selected_target').textContent = `${successCount}/${results.length}개 완료`;
    setAnswer(results.map(item => `### ${item.target_name} / ${item.model || ''}\\n- Target: ${item.target_host || ''}:${item.target_port || ''}\\n- GPU: ${item.selected_gpu_device || item.selected_gpu_label || item.selected_gpu || 'auto'}\\n\\n${item.ok ? (item.response || '') : ('ERROR: ' + (item.error || ''))}`).join('\\n\\n---\\n\\n'));
    document.getElementById('test_result').textContent = JSON.stringify(data, null, 2);
    renderCompareResults(results);
  } catch (err) {
    const elapsedSeconds = (performance.now() - startedAt) / 1000;
    document.getElementById('test_status').textContent = '비교 오류';
    document.getElementById('test_elapsed').textContent = `${elapsedSeconds.toFixed(2)}s`;
    document.getElementById('test_response_time').textContent = '-';
    document.getElementById('test_selected_target').textContent = '-';
    setAnswer('');
    document.getElementById('test_result').textContent = String(err);
  } finally {
    window.clearInterval(elapsedTimer);
  }
  await refresh();
}
function clearPromptTest() {
  document.getElementById('test_status').textContent = '대기';
  document.getElementById('test_elapsed').textContent = '-';
  document.getElementById('test_response_time').textContent = '-';
  document.getElementById('test_selected_target').textContent = '-';
  setAnswer('');
  document.getElementById('test_result').textContent = '';
  document.getElementById('compareRows').innerHTML = '';
}
async function sendGcpPrompt() {
  const config = state.google_ai_studio || {};
  if (!config.configured) {
    document.getElementById('gcp_test_result').textContent = 'Google AI Studio API Key가 설정되지 않았습니다.';
    return;
  }
  const payload = {
    prompt: document.getElementById('gcp_test_prompt').value,
    client_id: 'web-ui-gcp-test',
    thinking_level: 'minimal'
  };
  const startedAt = performance.now();
  const button = document.getElementById('gcp_test_button');
  button.disabled = true;
  document.getElementById('gcp_test_status').textContent = '전송 중';
  document.getElementById('gcp_test_elapsed').textContent = '-';
  document.getElementById('gcp_test_answer').innerHTML = '';
  document.getElementById('gcp_test_result').textContent = 'Running...';
  try {
    const data = await api('/api/gcp/generate', {
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify(payload)
    });
    const elapsedSeconds = (performance.now() - startedAt) / 1000;
    document.getElementById('gcp_test_status').textContent = '완료';
    document.getElementById('gcp_test_elapsed').textContent = `${Number(data.response_seconds || elapsedSeconds).toFixed(2)}s`;
    document.getElementById('gcp_base_url').textContent = data.base_url || config.base_url || '-';
    document.getElementById('gcp_test_answer').innerHTML = renderMarkdown(
      `**API base_url:** ${data.base_url || config.base_url || '-'}\n\n${data.response || ''}`
    );
    document.getElementById('gcp_test_result').textContent = JSON.stringify(data, null, 2);
  } catch (err) {
    document.getElementById('gcp_test_status').textContent = '오류';
    document.getElementById('gcp_test_elapsed').textContent = `${((performance.now() - startedAt) / 1000).toFixed(2)}s`;
    document.getElementById('gcp_test_answer').innerHTML = '';
    document.getElementById('gcp_test_result').textContent = String(err);
  } finally {
    button.disabled = !Boolean((state.google_ai_studio || {}).configured);
  }
}
function clearGcpTest() {
  document.getElementById('gcp_test_status').textContent = '대기';
  document.getElementById('gcp_test_elapsed').textContent = '-';
  document.getElementById('gcp_test_answer').innerHTML = '';
  document.getElementById('gcp_test_result').textContent = '';
}
refresh();
setInterval(refresh, 10000);
document.getElementById('test_target').addEventListener('change', (event) => {
  selectedTestTargetId = event.target.value;
  if (selectedTestTargetId) {
    localStorage.setItem('llmRoutingTestTargetId', selectedTestTargetId);
  } else {
    localStorage.removeItem('llmRoutingTestTargetId');
  }
  loadPromptTestModels();
  syncConnectionMonitors();
});
document.getElementById('test_model').addEventListener('change', (event) => {
  const targetId = document.getElementById('test_target').value;
  if (targetId) localStorage.setItem(`llmRoutingTestModel:${targetId}`, event.target.value);
  syncConnectionMonitors();
});
document.getElementById('ocr_target').addEventListener('change', () => syncConnectionMonitors());
window.addEventListener('pagehide', () => Object.values(connectionMonitors).forEach(monitor => monitor.stop()));
window.addEventListener('pageshow', event => { if (event.persisted) syncConnectionMonitors(true); });
document.getElementById('test_remember_history').checked =
  loadPromptHistoryEnabled();
loadPromptTestHistory();
document.querySelectorAll('.ocr-source-tab').forEach(tab => {
  tab.addEventListener('click', () => showOcrSource(tab.dataset.ocrSource));
});
document.getElementById('ocr_image').addEventListener('change', async event => {
  const file = event.target.files?.[0] || null;
  try {
    if (file) await setOcrImage(file, '업로드 이미지');
  } catch (err) {
    document.getElementById('ocr_status').textContent = String(err);
  }
});
document.getElementById('ocr_paste_zone').addEventListener('paste', async event => {
  const file = imageFromClipboardEvent(event);
  if (!file) {
    document.getElementById('ocr_status').textContent = '붙여넣은 내용에 이미지가 없습니다.';
    return;
  }
  event.preventDefault();
  try {
    await setOcrImage(file, '클립보드 이미지');
  } catch (err) {
    document.getElementById('ocr_status').textContent = String(err);
  }
});
document.getElementById('model_select').addEventListener('change', (event) => {
  if (event.target.value) {
    document.getElementById('model').value = event.target.value;
  }
});
for (const id of ['host','port','api_type','access_id','password']) {
  document.getElementById(id).addEventListener('change', () => {
    if (id === 'api_type') {
      updateRelayForm();
      if (document.getElementById(id).value === 'llm_routing') {
        const port = document.getElementById('port');
        if (!port.value) port.value = '4004';
        document.getElementById('model').value = 'auto';
        for (const key of ['access_id','proxy_port','selected_gpu','selected_gpu_label','gpu_type','gpu_info']) document.getElementById(key).value = '';
      } else if (document.getElementById('model').value === 'auto') {
        document.getElementById('model').value = '';
      }
    }
    setModelOptions([]);
    setGpuOptions([]);
    document.getElementById('model_status').textContent = '';
  });
}
</script>
<script src="/stored_documents.js"></script>
<script src="/document_library.js"></script>
<script src="/photo_memory_settings.js"></script>
<script src="/storage_limits.js"></script>
<script src="/service_activity.js"></script>
</body>
</html>
"""


class RoutingHandler(BaseHTTPRequestHandler):
    server_version = "LLMRouting/0.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def session_token(self) -> str:
        cookie_header = self.headers.get("Cookie", "")
        for item in cookie_header.split(";"):
            if "=" not in item:
                continue
            name, value = item.strip().split("=", 1)
            if name == SESSION_COOKIE_NAME:
                return value
        return ""

    def is_authenticated(self) -> bool:
        return valid_session(self.session_token())

    def require_auth(self) -> bool:
        if self.is_authenticated():
            return True
        self.write_json({"ok": False, "error": "login required"}, HTTPStatus.UNAUTHORIZED)
        return False

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}

    def write_json(self, data: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers",
            "Content-Type, Authorization, X-LLM-Routing-Password, X-LLM-Routing-Timeout, "
            "X-LLM-Routing-Request-Timeout, X-API-Key",
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def start_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Connection", "close")
        self.end_headers()

    def write_sse_event(self, event: str, data: dict[str, Any]) -> None:
        self.wfile.write(sse_event_bytes(event, data))
        self.wfile.flush()

    def write_prompt_sse(self, payload: dict[str, Any], openai_compatible: bool = False) -> None:
        if not prompt_text(payload).strip():
            raise ValueError("prompt or messages is required.")
        local = handle_memory_command(payload, MEMORY_DB_PATH)
        if local is not None and not local["memory"].get("requires_summary"):
            self.start_sse()
            try:
                self.write_sse_event("response", openai_chat_response(local) if openai_compatible else local)
                self.write_sse_event("done", {"ok": True})
            finally:
                self.close_connection = True
            return
        target = choose_target(payload)
        dispatch_metadata = dispatch_target_fields(target)
        dispatch_info = dispatch_info_fields(target, dispatch_metadata)

        self.start_sse()
        try:
            # This is deliberately flushed before queueing or waiting for the
            # backend so clients receive the routing decision immediately.
            self.write_sse_event("dispatch_info", dispatch_info)
            result = route_prompt(self, payload, selected_target=target)
            response = openai_chat_response(result) if openai_compatible else result
            self.write_sse_event("response", response)
            self.write_sse_event("done", {"ok": True})
        except PromptDispatchError as exc:
            self.write_sse_event(
                "error",
                {
                    "ok": False,
                    "error": str(exc),
                    **dispatch_count_fields(exc.dispatch_count),
                    **dispatch_metadata,
                    **dispatch_info,
                    **getattr(exc, "response_fields", {}),
                },
            )
        except QueueFullError as exc:
            self.write_sse_event(
                "error",
                {
                    "ok": False,
                    "error": str(exc),
                    **dispatch_count_fields(0),
                    **dispatch_metadata,
                    **dispatch_info,
                },
            )
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # noqa: BLE001
            self.write_sse_event(
                "error",
                {
                    "ok": False,
                    "error": str(exc),
                    **dispatch_count_fields(0),
                    **dispatch_metadata,
                    **dispatch_info,
                },
            )
        finally:
            self.close_connection = True

    def write_login_cookie(self, token: str) -> None:
        self.send_header(
            "Set-Cookie",
            f"{SESSION_COOKIE_NAME}={token}; Path=/; Max-Age={SESSION_TTL_SECONDS}; HttpOnly; SameSite=Lax",
        )

    def clear_login_cookie(self) -> None:
        self.send_header("Set-Cookie", f"{SESSION_COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")

    def write_html(self, body: str) -> None:
        encoded = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:
        parsed_path = urllib.parse.urlparse(self.path)
        request_path = parsed_path.path.rstrip("/") or "/"
        if request_path in {"/storage_limits.js", "/photo_memory_settings.js", "/stored_documents.js", "/service_activity.js", "/document_library.js", "/connection_monitor.js", "/response_renderer.js", "/pdf_prompt.js", "/vendor/pdfjs/pdf.min.mjs", "/vendor/pdfjs/pdf.worker.min.mjs", "/vendor/mermaid/mermaid.min.js"}:
            body = (APP_DIR / request_path.lstrip("/")).read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/" or self.path.startswith("/?"):
            self.write_html(INDEX_HTML if self.is_authenticated() else LOGIN_HTML)
            return
        if self.path == "/health":
            self.write_json({"ok": True, "uptime": seconds_to_uptime(time.time() - STARTED_AT), "instance_id": SERVER_INSTANCE_ID})
            return
        if request_path == "/api/credentials":
            if not self.require_auth():
                return
            record = credentials.read_relay(relay_path())
            self.write_json({"configured": record is not None, "login": (record or {}).get("login", ""),
                             "managed": bool(os.getenv("LLM_ROUTING_ADMIN_PASSWORD", "").strip())})
            return
        if request_path == "/api/server/restart":
            if not self.require_auth():
                return
            self.write_json(get_restart_manager().status())
            return
        if request_path == "/api/status":
            if getattr(self, "headers", {}).get(RELAY_HEADER):
                if not relay_authenticated(self, {}):
                    self.write_json({"ok": False, "error": "invalid api password"}, HTTPStatus.UNAUTHORIZED)
                    return
                if self.headers.get(RELAY_HEADER) == "inventory":
                    view = gpu_inventory_view(status_payload(probe_health=False), local=True)
                    self.write_json(dict(view, inventory=True, instance_id=SERVER_INSTANCE_ID))
                else:
                    self.write_json(relay_status())
                return
            if self.is_authenticated() or prompt_api_authenticated(self, {}):
                skip_probe = urllib.parse.parse_qs(parsed_path.query).get("probe") == ["0"]
                self.write_json(status_payload(probe_health=False) if skip_probe else status_payload())
            else:
                self.write_json(api_status_payload())
            return
        if self.path == "/api/gcp/status":
            self.write_json(gcp_status_payload())
            return
        if request_path.startswith("/api/image-generation/"):
            if not self.require_auth():
                return
            client = ImageGenerationClient()
            try:
                if request_path == "/api/image-generation/settings":
                    self.write_json(client.public_settings())
                elif request_path == "/api/image-generation/health":
                    self.write_json(client.health())
                elif match := re.fullmatch(r"/api/image-generation/jobs/([0-9a-f]{32})", request_path):
                    self.write_json(client.job(match[1]))
                elif match := re.fullmatch(r"/api/image-generation/images/([0-9a-f]{32})\.jpg", request_path):
                    body = client.image(match[1])
                    download = urllib.parse.parse_qs(parsed_path.query).get("download") == ["1"]
                    disposition = "attachment" if download else "inline"
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Disposition", f'{disposition}; filename="flux-{match[1]}.jpg"')
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.write_json({"ok": False, "error": "not found"}, HTTPStatus.NOT_FOUND)
            except (ValueError, RuntimeError, OSError) as exc:
                self.write_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_GATEWAY)
            return
        if request_path == "/api/service/priorities":
            if not self.require_auth():
                return
            ranks = routing_priorities()
            self.write_json({"ok": True, "targets": [
                {"id": t.id, "name": t.name, "model": t.model, "gpu": selected_gpu_device(t),
                 "host": t.host, "port": t.port, "enabled": t.enabled, "rank": ranks.get(t.id)}
                for t in load_targets()]})
            return
        if request_path == "/api/service/activity":
            if not self.require_auth():
                return
            self.write_json({**SERVICE_ACTIVITY.snapshot(), "failovers": failover_history()[:50]})
            return
        if request_path.startswith("/api/documents"):
            if not self.require_auth():
                return
            try:
                library = get_document_library()
                query = urllib.parse.parse_qs(parsed_path.query)
                if request_path == "/api/documents":
                    self.write_json(library.page(int((query.get("page") or ["1"])[0])))
                elif match := re.fullmatch(r"/api/documents/jobs/([0-9a-f]{32})", request_path):
                    self.write_json(library.job(match[1]))
                elif match := re.fullmatch(r"/api/documents/results/([0-9a-f]{32})(/download)?", request_path):
                    result = library.result(match[1])
                    if not match[2]:
                        self.write_json(result)
                    else:
                        body = result["result"]["text"].encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/plain; charset=utf-8")
                        self.send_header("Content-Disposition", f'attachment; filename="{match[1]}.txt"')
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(body)
                elif match := re.fullmatch(r"/api/documents/uploads/([0-9a-f]{32})", request_path):
                    source = library.source(match[1])
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote(source["name"], safe=""))
                    self.send_header("Content-Length", str(len(source["content"])))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    self.wfile.write(source["content"])
                else:
                    self.write_json({"ok": False, "error": "잘못된 문서 경로입니다."}, 404)
            except (ValueError, OSError) as exc:
                self.write_json({"ok": False, "error": str(exc)}, 400)
            return
        if request_path == '/api/memory-backups/download':
            if not self.require_auth():
                return
            identifier = urllib.parse.parse_qs(parsed_path.query).get('id', [''])[0]
            started = False
            try:
                with memory_backups.download(MEMORY_DB_PATH, identifier) as send:
                    started = True
                    self.close_connection = True
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/zip')
                    self.send_header('Content-Disposition', f'attachment; filename="{identifier}.zip"')
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('Connection', 'close')
                    self.end_headers()
                    send(self.wfile)
            except (OSError, ValueError) as exc:
                if not started:
                    self.write_json({'ok':False,'error':str(exc)},400)
                else:
                    self.log_error('Backup download interrupted: %s', exc)
            return
        if request_path == '/api/memory-backups':
            if not self.require_auth():
                return
            self.write_json({'ok':True,'items':memory_backups.listing(MEMORY_DB_PATH)})
            return
        if request_path == '/api/storage-limits/db-history':
            if not self.require_auth():
                return
            query = urllib.parse.parse_qs(parsed_path.query)
            try:
                self.write_json(memory_versions.history_page(memory_layout.root_for(MEMORY_DB_PATH),
                                int(query.get('page', ['1'])[0]), query.get('event', [''])[0]))
            except ValueError as exc:
                self.write_json({'ok':False,'error':str(exc)}, HTTPStatus.BAD_REQUEST)
            except (OSError, sqlite3.Error):
                self.write_json({'ok':False,'error':'DB 코드 이력을 읽지 못했습니다.'}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        if request_path == '/api/storage-limits/category-usage':
            if not self.require_auth():
                return
            self.write_json({'ok':True,'rows':ExplicitMemoryStore(MEMORY_DB_PATH).category_usage()})
            return
        if request_path in {'/api/storage-limits/memory','/api/storage-limits/documents','/api/storage-limits/categories'}:
            if not self.require_auth():
                return
            if request_path.endswith('/categories'):
                self.write_json({'ok':True,'limits':ExplicitMemoryStore(MEMORY_DB_PATH).category_limits()})
                return
            store = ExplicitMemoryStore(MEMORY_DB_PATH) if request_path.endswith('/memory') else get_document_library()
            self.write_json({'ok':True,'limits':store.limits()})
            return
        if request_path == "/api/telegram/photo-limits":
            if not self.require_auth():
                return
            self.write_json({'ok':True,'limits':get_telegram_bridge().photo_memory.limits()})
            return
        if request_path == "/api/telegram":
            if not self.require_auth():
                return
            try:
                self.write_json({"ok": True, **get_telegram_bridge().status()})
            except (ValueError, OSError) as exc:
                self.write_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        if request_path == "/api/telegram/messages":
            if not self.require_auth():
                return
            try:
                query = urllib.parse.parse_qs(parsed_path.query)
                page = int((query.get("page") or ["1"])[0])
                self.write_json(get_telegram_bridge().history.page(page))
            except (ValueError, OSError) as exc:
                self.write_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        if request_path == "/api/telegram/users":
            if not self.require_auth():
                return
            try:
                self.write_json(get_telegram_bridge().users())
            except (ValueError, OSError) as exc:
                self.write_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        if request_path == "/api/memories/photo":
            if not self.require_auth():
                return
            query = urllib.parse.parse_qs(parsed_path.query)
            try:
                image = memory_photo(MEMORY_DB_PATH, query.get("user_id", [""])[0],
                                     query.get("memory_id", [""])[0])
                content = image.read_bytes()
            except (OSError, ValueError):
                self.write_json({"error": "사진 원본이 없습니다."}, 404)
                return
            disposition = "attachment" if query.get("download") == ["1"] else "inline"
            self.send_response(200)
            self.send_header("Content-Type", "image/" + ("jpeg" if image.suffix == ".jpg" else image.suffix[1:]))
            self.send_header("Content-Disposition", f'{disposition}; filename="{image.name}"')
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.end_headers()
            self.wfile.write(content)
            return
        if request_path == "/api/memories":
            if not self.require_auth():
                return
            query = urllib.parse.parse_qs(parsed_path.query)
            try:
                owner = str((query.get("user_id") or query.get("client_id") or [""])[0]).strip()
                page = int((query.get("page") or ["1"])[0])
                self.write_json(memory_page(MEMORY_DB_PATH, owner, page, browse=query.get("browse") == ["1"], kind=query.get("kind", ["all"])[0], category=query.get('category', [''])[0]))
            except (TypeError, ValueError) as exc:
                self.write_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                self.write_json({"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        if self.path == "/api/prompt-test-history":
            if not self.require_auth():
                return
            self.write_json(prompt_test_history_payload())
            return
        if request_path == "/api/call-history":
            if not self.require_auth():
                return
            query = urllib.parse.parse_qs(parsed_path.query)
            try:
                self.write_json(call_history.page(LOG_DIR / "calls.sqlite3", query.get("source", [""])[0],
                                                  int(query.get("page", ["1"])[0])))
            except ValueError as exc:
                self.write_json({"error": str(exc)}, 400)
            return
        if request_path == "/api/prompt-test-history/items":
            if not self.require_auth():
                return
            query = urllib.parse.parse_qs(parsed_path.query)
            try:
                page = int((query.get("page") or ["1"])[0])
            except (TypeError, ValueError):
                page = 1
            self.write_json(prompt_test_history_page_payload(page))
            return
        self.write_json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers",
            "Content-Type, Authorization, X-LLM-Routing-Password, X-LLM-Routing-Timeout, "
            "X-LLM-Routing-Request-Timeout, X-API-Key",
        )
        self.end_headers()

    def restore_uploaded_memory_backup(self) -> None:
        preview = urllib.parse.urlparse(self.path).path.endswith('/upload-preview')
        self.close_connection = True
        if not self.require_auth():
            return
        origin = self.headers.get('Origin')
        if origin and urllib.parse.urlparse(origin).netloc != self.headers.get('Host'):
            self.write_json({'ok':False,'error':'허용되지 않은 요청 출처입니다.'},403)
            return
        password = urllib.parse.unquote(self.headers.get('X-Memory-Restore-Password', ''))
        if len(password) > 4096 or not valid_admin_password(password):
            self.write_json({'ok':False,'error':'접속 메인 암호가 올바르지 않습니다.'},403)
            return
        if not preview and self.headers.get('X-Memory-Restore-Confirmed') != 'true':
            raise ValueError('전체 기억 복원을 먼저 확인하세요.')
        expected_digest = self.headers.get('X-Memory-Archive-Digest', '')
        if not preview and not re.fullmatch('[0-9a-f]{64}', expected_digest):
            raise ValueError('ZIP 미리보기로 생성 시각과 메모 수를 먼저 확인하세요.')
        length = int(self.headers.get('Content-Length') or 0)
        if self.headers.get('Transfer-Encoding') or not 0 < length <= memory_backups.MAX_UPLOAD_BYTES:
            self.write_json({'ok':False,'error':'ZIP 업로드는 Content-Length가 필요하며 최대 2 GiB입니다.'},413)
            return
        if self.headers.get_content_type() not in ('application/zip', 'application/octet-stream'):
            raise ValueError('백업 ZIP 파일을 업로드하세요.')
        parent = MEMORY_DB_PATH.resolve().parent
        previous_timeout = self.connection.gettimeout()
        try:
            self.connection.settimeout(120)
            with tempfile.TemporaryDirectory(dir=parent, prefix='.memory-upload-') as temporary:
                archive_path = Path(temporary) / 'backup.zip'
                with archive_path.open('xb') as upload:
                    os.chmod(archive_path, 0o600)
                    remaining = length
                    while remaining:
                        block = self.rfile.read(min(1024**2, remaining))
                        if not block:
                            raise ValueError('ZIP 업로드가 끝나기 전에 연결이 종료되었습니다.')
                        upload.write(block)
                        remaining -= len(block)
                try:
                    if urllib.parse.urlparse(self.path).path.endswith('/upload-settings'):
                        with STATE_LOCK:
                            backup = memory_backups.restore_uploaded_settings(MEMORY_DB_PATH,archive_path,
                                config_path=CONFIG_PATH,expected_digest=expected_digest,
                                servers=self.headers.get('X-Restore-Servers')=='true',
                                priorities=self.headers.get('X-Restore-Priorities')=='true')
                    else:
                        backup = memory_backups.restore_uploaded(MEMORY_DB_PATH, archive_path,
                            preview=preview, expected_digest=None if preview else expected_digest,config_path=CONFIG_PATH)
                except (sqlite3.Error, KeyError, TypeError) as exc:
                    raise ValueError('백업 ZIP 형식 또는 DB 무결성을 확인하세요.') from exc
            self.write_json({'ok':True, 'preview' if preview else 'backup':backup})
        finally:
            self.connection.settimeout(previous_timeout)

    def do_POST(self) -> None:
        try:
            if urllib.parse.urlparse(self.path).path in ('/api/memory-backups/upload-restore', '/api/memory-backups/upload-preview', '/api/memory-backups/upload-settings'):
                self.restore_uploaded_memory_backup()
                return
            if urllib.parse.urlparse(self.path).path == "/api/documents/resolve":
                if not self.require_auth(): return
                if int(self.headers.get('Content-Length') or 0)>65536:
                    self.close_connection = True
                    self.write_json({'ok':False,'error':'프롬프트가 너무 큽니다.'},413)
                    return
                self.write_json(get_document_library().resolve(self.read_json().get('prompt','')))
                return
            document_delete = re.fullmatch(r"/api/documents/results/([0-9a-f]{32})/delete", urllib.parse.urlparse(self.path).path.rstrip("/"))
            if document_delete:
                if not self.require_auth():
                    return
                origin = self.headers.get("Origin")
                if origin and urllib.parse.urlparse(origin).netloc != self.headers.get("Host"):
                    self.write_json({"ok": False, "error": "허용되지 않은 요청 출처입니다."}, 403)
                    return
                if int(self.headers.get("Content-Length") or 0) > 4096:
                    self.close_connection = True
                    self.write_json({"ok": False, "error": "삭제 요청이 너무 큽니다."}, 413)
                    return
                payload = self.read_json()
                self.write_json(get_document_library().delete(document_delete[1], confirmed=payload.get("confirmed"), mode=payload.get("mode", "all")))
                return
            if urllib.parse.urlparse(self.path).path.rstrip("/") == "/api/documents/jobs":
                if not self.require_auth():
                    return
                origin = self.headers.get("Origin")
                if origin and urllib.parse.urlparse(origin).netloc != self.headers.get("Host"):
                    self.write_json({"ok": False, "error": "허용되지 않은 요청 출처입니다."}, 403)
                    return
                if int(self.headers.get("Content-Length") or 0) > 28 * 1024 * 1024:
                    self.close_connection = True
                    self.write_json({"ok": False, "error": "파일은 최대 20MiB입니다."}, 413)
                    return
                self.write_json(get_document_library().submit(self.read_json()), 202)
                return
            payload = self.read_json()
            request_path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
            numbered_generate = re.fullmatch(
                r"/(?:api/)?generate/(\d+)(/stream)?",
                request_path,
            )
            if numbered_generate:
                payload["api_number"] = int(numbered_generate.group(1))
            if self.path == "/api/login":
                token = login_session(str(payload.get("password") or ""))
                if token:
                    body = json.dumps({"ok": True}, ensure_ascii=False).encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.write_login_cookie(token)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.write_json({"ok": False, "error": "invalid password"}, HTTPStatus.UNAUTHORIZED)
                return
            if self.path == "/api/logout":
                body = json.dumps({"ok": True}, ensure_ascii=False).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.clear_login_cookie()
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path in {
                "/api/generate",
                "/generate",
                "/api/chat",
                "/api/generate/stream",
                "/generate/stream",
                "/api/chat/stream",
            } or numbered_generate:
                authenticate = relay_authenticated if self.headers.get(RELAY_HEADER) else prompt_api_authenticated
                if not authenticate(self, payload):
                    self.write_json({"ok": False, "error": "invalid api password"}, HTTPStatus.UNAUTHORIZED)
                    return
                if self.headers.get(RELAY_HEADER):
                    self.write_json(route_prompt(self, payload, direct_only=True))
                    return
                if request_path.endswith("/stream") or payload.get("stream") is True:
                    self.write_prompt_sse(payload)
                    return
                self.write_json(route_prompt(self, payload))
                return
            if self.path == "/api/bedrock/generate":
                if not prompt_api_authenticated(self, payload):
                    self.write_json({"ok": False, "error": "invalid api password"}, HTTPStatus.UNAUTHORIZED)
                    return
                if payload.get("stream") is True:
                    raise ValueError("Bedrock endpoint currently supports non-streaming requests only.")
                self.write_json(route_bedrock_prompt(self, payload))
                return
            if self.path == "/api/gcp/generate":
                if not prompt_api_authenticated(self, payload):
                    self.write_json({"ok": False, "error": "invalid api password"}, HTTPStatus.UNAUTHORIZED)
                    return
                if payload.get("stream") is True:
                    raise ValueError("GCP endpoint currently supports non-streaming requests only.")
                self.write_json(route_gcp_prompt(self, payload))
                return
            if self.path == "/v1/chat/completions":
                if not prompt_api_authenticated(self, payload):
                    self.write_json({"ok": False, "error": "invalid api password"}, HTTPStatus.UNAUTHORIZED)
                    return
                if payload.get("stream") is True:
                    self.write_prompt_sse(payload, openai_compatible=True)
                    return
                self.write_json(openai_chat_response(route_prompt(self, payload)))
                return
            if not self.require_auth():
                return
            if request_path == "/api/credentials":
                origin = self.headers.get("Origin")
                if (self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json"
                        or (origin and urllib.parse.urlparse(origin).netloc != self.headers.get("Host"))):
                    self.write_json({"error": "허용되지 않은 요청입니다."}, 403)
                    return
                change_credentials(payload)
                self.write_json({"ok": True})
                return
            if request_path in ('/api/memory-backups','/api/memory-backups/restore','/api/memory-backups/delete'):
                origin = self.headers.get('Origin')
                if origin and urllib.parse.urlparse(origin).netloc != self.headers.get('Host'):
                    self.write_json({'ok':False,'error':'허용되지 않은 요청 출처입니다.'},403)
                    return
                try:
                    if request_path.endswith(('/restore','/delete')):
                        if not valid_admin_password(str(payload.pop('password','') or '')):
                            self.write_json({'ok':False,'error':'접속 메인 암호가 올바르지 않습니다.'},403)
                            return
                        if payload.get('confirmed') is not True:
                            raise ValueError('작업 확인이 필요합니다.')
                        if request_path.endswith('/delete'):
                            backup = memory_backups.delete(MEMORY_DB_PATH,payload.get('id'))
                        else:
                            backup = memory_backups.restore(MEMORY_DB_PATH,payload.get('id'),config_path=CONFIG_PATH)
                    else:
                        backup = memory_backups.create(MEMORY_DB_PATH,config_path=CONFIG_PATH)
                except (sqlite3.Error, KeyError, TypeError) as exc:
                    raise ValueError('백업 형식 또는 DB 무결성을 확인하세요.') from exc
                self.write_json({'ok':True,'backup':backup})
                return
            if request_path == "/api/service/priorities":
                origin = self.headers.get("Origin")
                if origin and urllib.parse.urlparse(origin).netloc != self.headers.get("Host"):
                    self.write_json({"ok": False, "error": "허용되지 않은 요청 출처입니다."}, 403)
                    return
                save_routing_priorities(payload.get("ranks"))
                self.write_json({"ok": True})
                return
            if request_path == "/api/server/restart":
                manager = get_restart_manager()
                result, launch = manager.prepare()
                try:
                    self.write_json(result, HTTPStatus.ACCEPTED)
                finally:
                    if launch:
                        manager.launch(self.server.shutdown)
                return
            if request_path in {'/api/storage-limits/memory','/api/storage-limits/documents','/api/storage-limits/categories'}:
                origin = self.headers.get('Origin')
                if origin and urllib.parse.urlparse(origin).netloc != self.headers.get('Host'):
                    self.write_json({'ok':False,'error':'허용되지 않은 요청 출처입니다.'},HTTPStatus.FORBIDDEN)
                    return
                if not valid_admin_password(str(payload.pop('password','') or '')):
                    self.write_json({'ok':False,'error':'접속 메인 암호가 올바르지 않습니다.'},HTTPStatus.FORBIDDEN)
                    return
                if request_path.endswith('/categories'):
                    limits = ExplicitMemoryStore(MEMORY_DB_PATH).save_category_limits(payload)
                    self.write_json({'ok':True,'limits':limits})
                    return
                store = ExplicitMemoryStore(MEMORY_DB_PATH) if request_path.endswith('/memory') else get_document_library()
                self.write_json({'ok':True,'limits':store.save_limits(payload)})
                return
            if request_path == "/api/telegram/photo-limits":
                origin = self.headers.get('Origin')
                if origin and urllib.parse.urlparse(origin).netloc != self.headers.get('Host'):
                    self.write_json({'ok':False,'error':'허용되지 않은 요청 출처입니다.'},HTTPStatus.FORBIDDEN)
                    return
                if not valid_admin_password(str(payload.pop('password', '') or '')):
                    self.write_json({'ok':False,'error':'접속 메인 암호가 올바르지 않습니다.'}, HTTPStatus.FORBIDDEN)
                    return
                self.write_json({'ok':True,'limits':get_telegram_bridge().photo_memory.save_limits(payload)})
                return
            if request_path == "/api/telegram/users":
                self.write_json(get_telegram_bridge().manage_user(payload))
                return
            if request_path == "/api/telegram/settings":
                bridge = get_telegram_bridge()
                target_id = str(payload.get("target_id", bridge.settings()["target_id"]) or "")
                if target_id and payload.get("enabled", bridge.settings()["enabled"]):
                    target = target_by_id(target_id)
                    if target is None or not target.enabled:
                        raise ValueError("사용할 수 있는 Telegram 라우팅 대상을 선택하세요.")
                result = bridge.save(payload)
                bridge.start()
                self.write_json({"ok": True, **result})
                return
            if request_path == "/api/telegram/test":
                self.write_json(get_telegram_bridge().test_connection())
                return
            if request_path == "/api/memories":
                if payload.get("action") in {"delete_photo_original", "delete_selected_content", "mark_content_deletion", "delete_pending_content", "edit_text", "rename_category_preview", "rename_category"}:
                    origin = self.headers.get("Origin")
                    if origin and urllib.parse.urlparse(origin).netloc != self.headers.get("Host"):
                        self.write_json({"error": "허용되지 않은 요청 출처입니다."}, 403)
                        return
                if payload.get("action") == "summary":
                    owner = str(payload.get("user_id") or payload.get("client_id") or "").strip()
                    if not owner:
                        raise ValueError("기억 ID가 필요합니다.")
                    self.write_json(route_prompt(self, {"user_id": owner, "client_id": "memory-ui", "prompt": "기억내용"}))
                else:
                    self.write_json(memory_action(MEMORY_DB_PATH, payload))
                return
            if self.path == "/api/remote-gpu-status":
                self.write_json(remote_gpu_inventory(str(payload.get("target_id") or "")))
                return
            if self.path == "/api/connection-status":
                self.write_json(connection_status_payload(payload))
                return
            if self.path == "/api/image-generation/settings":
                self.write_json({"ok": True, **ImageGenerationClient().save(payload)})
                return
            if self.path == "/api/image-generation/jobs":
                self.write_json(ImageGenerationClient().submit(payload), HTTPStatus.ACCEPTED)
                return
            if self.path == "/api/prompt-test-history":
                action = str(payload.get("action") or "append").strip().lower()
                if action == "clear":
                    self.write_json(clear_prompt_test_history())
                elif action == "append":
                    self.write_json(append_prompt_test_history(payload))
                else:
                    raise ValueError("action must be 'append' or 'clear'.")
                return
            if self.path == "/api/compare":
                self.write_json(compare_prompt(self, payload))
                return
            if self.path == "/api/webdav-test":
                self.write_json(test_webdav_settings())
                return
            if self.path == "/api/targets":
                self.write_json({"ok": True, "target": self.upsert_target(payload)})
                return
            if self.path == "/api/target-enabled":
                self.write_json({"ok": True, "target": self.set_target_enabled(payload)})
                return
            if self.path == "/api/delete-target":
                self.write_json({"ok": True, "deleted": self.delete_target(str(payload.get("id") or ""))})
                return
            if self.path == "/api/models":
                target = target_from_lookup_payload(payload)
                self.write_json({"ok": True, **fetch_target_options(target)})
                return
            self.write_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
        except PromptDispatchError as exc:
            self.write_json(
                {
                    "ok": False,
                    "error": str(exc),
                    **dispatch_count_fields(exc.dispatch_count),
                    **dispatch_target_fields(exc.target),
                    **dispatch_info_fields(exc.target),
                    **getattr(exc, "response_fields", {}),
                },
                HTTPStatus.BAD_GATEWAY,
            )
        except QueueFullError as exc:
            self.write_json(
                {
                    "ok": False,
                    "error": str(exc),
                    **dispatch_count_fields(0),
                    **dispatch_target_fields(exc.target),
                    **dispatch_info_fields(exc.target),
                },
                HTTPStatus.TOO_MANY_REQUESTS,
            )
        except ValueError as exc:
            self.write_json({"ok": False, "error": str(exc), **dispatch_count_fields(0)}, HTTPStatus.BAD_REQUEST)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace").strip()
            detail = f"Backend HTTP {exc.code}: {exc.reason}"
            if body:
                detail = f"{detail}\n{body[:2000]}"
            self.write_json({"ok": False, "error": detail, **dispatch_count_fields(1)}, HTTPStatus.BAD_GATEWAY)
        except (RuntimeError, urllib.error.URLError, TimeoutError, OSError) as exc:
            self.write_json(
                {"ok": False, "error": f"Backend request failed: {exc}", **dispatch_count_fields(1)},
                HTTPStatus.BAD_GATEWAY,
            )
        except Exception as exc:  # noqa: BLE001
            self.write_json({"ok": False, "error": str(exc), **dispatch_count_fields(0)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def upsert_target(self, payload: dict[str, Any]) -> dict[str, Any]:
        target_id = str(payload.get("id") or uuid.uuid4().hex)
        name = str(payload.get("name") or payload.get("model") or "LLM").strip()
        host = str(payload.get("host") or "").strip()
        if not host:
            raise ValueError("host is required.")
        port = int(payload.get("port") or 0)
        if port <= 0:
            raise ValueError("port is required.")
        targets = load_targets()
        existing_target = next((target for target in targets if target.id == target_id), None)
        used_api_numbers = {
            target.api_number for target in targets if target.id != target_id
        }
        requested_number = int(payload.get("api_number") or 0)
        api_number = requested_number or (
            existing_target.api_number if existing_target else max(used_api_numbers, default=0) + 1
        )
        if api_number <= 0:
            raise ValueError("api_number must be a positive integer.")
        if api_number in used_api_numbers:
            raise ValueError(f"api_number is already assigned: {api_number}")
        submitted_password = str(payload.get("password") or "")
        if submitted_password == MASKED_SECRET:
            if existing_target and "llm_routing" in (existing_target.api_type, payload.get("api_type")) and (
                existing_target.host != host or existing_target.port != port or existing_target.api_type != payload.get("api_type")
                or existing_target.access_id != str(payload.get("access_id") or "").strip()
            ):
                raise ValueError("서버 주소, 종류 또는 접근 ID를 변경하면 접속 암호를 다시 입력하세요.")
            submitted_password = existing_target.password if existing_target else ""
        if payload.get("api_type") == "llm_routing":
            if not submitted_password:
                raise ValueError("원격 라우터의 전용 ID·암호 또는 기존 접속 메인 암호를 입력하세요.")
            if any(c in host for c in "/?#@") or not 1 <= port <= 65535:
                raise ValueError("원격 라우터 IP 또는 호스트와 포트를 나누어 입력하세요.")
            payload = dict(payload, model=str(payload.get("model") or "").strip() or "auto",
                           selected_gpu="", selected_gpu_label="", proxy_port=0)
        new_target = LLMTarget(
            id=target_id,
            name=name,
            host=host,
            port=port,
            api_number=api_number,
            proxy_port=int(payload.get("proxy_port") or 0),
            model=str(payload.get("model") or "").strip(),
            api_type=str(payload.get("api_type") or "ollama").strip(),
            gpu_info=str(payload.get("gpu_info") or "").strip(),
            gpu_type=str(payload.get("gpu_type") or "").strip(),
            selected_gpu=str(payload.get("selected_gpu") or "").strip(),
            selected_gpu_label=str(payload.get("selected_gpu_label") or "").strip(),
            access_id=str(payload.get("access_id") or "").strip(),
            password=submitted_password,
            enabled=bool_value(payload.get("enabled"), True),
            weight=max(1, int(payload.get("weight") or 1)),
            notes=str(payload.get("notes") or "").strip(),
        )
        replaced = False
        for index, target in enumerate(targets):
            if target.id == target_id:
                targets[index] = new_target
                replaced = True
                break
        if not replaced:
            targets.append(new_target)
        save_targets(targets)
        with STATE_LOCK:
            TARGET_MODEL_LIST_CACHE.pop(target_id, None)
            if new_target.api_type == "llm_routing" or (existing_target and existing_target.api_type == "llm_routing"):
                TARGET_RUNTIME.pop(target_id, None)
        remember_target_history(new_target)
        sync_ollama_proxy_servers()
        return mask_secrets_for_api(new_target.__dict__)

    def set_target_enabled(self, payload: dict[str, Any]) -> dict[str, Any]:
        target_id = str(payload.get("id") or "").strip()
        if not target_id:
            raise ValueError("id is required.")
        targets = load_targets()
        for target in targets:
            if target.id == target_id:
                target.enabled = bool_value(payload.get("enabled"), target.enabled)
                save_targets(targets)
                if not target.enabled:
                    sync_queue_metric(target.id)
                return target.__dict__
        raise ValueError(f"target not found: {target_id}")

    def delete_target(self, target_id: str) -> bool:
        if not target_id:
            raise ValueError("id is required.")
        targets = load_targets()
        filtered = [target for target in targets if target.id != target_id]
        save_targets(filtered)
        with STATE_LOCK:
            TARGET_RUNTIME.pop(target_id, None)
            TARGET_MODEL_LIST_CACHE.pop(target_id, None)
        sync_ollama_proxy_servers()
        return len(filtered) != len(targets)


def main() -> int:
    global HOST, PORT

    parser = argparse.ArgumentParser(description="Route prompt requests to multiple LLM backends.")
    parser.add_argument("--host", default=HOST)
    parser.add_argument("--port", type=int, default=PORT)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--memory-history', action='store_true', help='기억 DB 코드 버전 이력 조회')
    mode.add_argument('--check-memory', action='store_true', help='기억 저장소 상태만 검사하고 종료')
    mode.add_argument('--migrate-memory', action='store_true', help='서버 실행 없이 기억 저장소 이전 및 검증')
    args = parser.parse_args()
    HOST = args.host
    PORT = args.port
    try:
        if args.memory_history:
            memory_startup.print_history(MEMORY_DB_PATH)
            return 0
        if args.check_memory:
            memory_startup.startup(MEMORY_DB_PATH, check_only=True)
            return 0
        if not args.migrate_memory:
            show_startup_version()
        with memory_startup.router_lock(MEMORY_DB_PATH, APP_DIR/'server.pid'):
            memory_layout.progress('라우터 잠금 확보 · 포트 예약 후 필수 DB 검사를 수행합니다.')
            # Claim the port before migration, but do not listen or start workers yet.
            with ThreadingHTTPServer((args.host, args.port), RoutingHandler, bind_and_activate=False) as httpd:
                httpd.server_bind()
                memory_startup.startup(MEMORY_DB_PATH)
                if args.migrate_memory:
                    memory_layout.progress('이전·검증 전용 모드 완료 · HTTP 및 Telegram은 시작하지 않습니다.')
                    return 0
                return serve_router(httpd, args)
    except (OSError, sqlite3.Error, RuntimeError, ValueError, KeyError) as exc:
        print(f'LLM Routing 시작/검사 실패: {exc}', file=sys.stderr, flush=True)
        return 1


def serve_router(httpd, args):
    ensure_default_config()
    persist_assigned_api_numbers()
    ensure_admin_password()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    httpd.server_activate()
    start_webdav_reporter()
    get_telegram_bridge().start_on_server_start()
    sync_ollama_proxy_servers()
    print(f"LLM Routing listening on http://{args.host}:{args.port}", flush=True)
    show_startup_password()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("Stopping LLM Routing", flush=True)
    finally:
        get_telegram_bridge().stop()
        with STATE_LOCK:
            proxy_servers = [server for server, _, _ in PROXY_SERVERS.values()]
            PROXY_SERVERS.clear()
        for server in proxy_servers:
            server.shutdown()
            server.server_close()
        httpd.server_close()
    if get_restart_manager().ready:
        get_restart_manager().exec_run_script(args.host, httpd.server_address[1])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
