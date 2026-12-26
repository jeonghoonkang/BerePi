from __future__ import annotations

import json
import os
import platform
import posixpath
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from update_settings import write_private_settings
from time_utils import SEOUL
from Power_check import power_report
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, unquote, urlparse
from urllib.request import HTTPBasicAuthHandler, HTTPPasswordMgrWithDefaultRealm, HTTPSHandler, Request, build_opener
import xml.etree.ElementTree as ET

try:
    import requests
except ImportError:  # pragma: no cover - fallback for minimal Python environments
    requests = None  # type: ignore


APP_DIR = Path(__file__).resolve().parent
SETTINGS_PATH = APP_DIR / "settings.json"
STATE_PATH = APP_DIR / "state.json"
DISK_HISTORY_PATH = APP_DIR / "disk_history.json"
DISK_ALERT_STATE_PATH = APP_DIR / "disk_alert_state.json"
MIN_DISK_BYTES = 100_000_000_000  # 100 GB (decimal), based on df filesystem total
REQUEST_TIMEOUT = 60
WEBDAV_NS = {"d": "DAV:"}
RETENTION_MONTHS = 36
MIN_REMOTE_FREE_BYTES = 5_000_000_000  # 5 GB: begin rolling report replacement
DEFAULT_INTERVAL_MINUTES = 30
UTC = timezone.utc

ALL_SECTIONS = [
    "cpu",
    "network",
    "gpu",
    "disk",
    "user_services",
    "screen",
    "crontab",
    "docker",
]


@dataclass
class WebDAVConfig:
    hostname: str
    root: str
    username: str
    password: str
    verify_ssl: bool = True
    sub: Any = ""


class SimpleRequestException(Exception):
    pass


class WebDAVConnectionError(ValueError):
    """Raised when WebDAV connection or authentication fails."""
    pass


class WebDAVStorageError(ValueError):
    """Raised when safe upload space cannot be established."""


class SimpleResponse:
    def __init__(self, status_code: int, text: str, content: bytes):
        self.status_code = status_code
        self.text = text
        self.content = content

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300

    def raise_for_status(self) -> None:
        if not self.ok:
            raise SimpleRequestException(f"HTTP {self.status_code}: {self.text[:300]}")


class SimpleSession:
    def __init__(self, config: WebDAVConfig):
        # Nextcloud challenges with a named realm; credentials are configured
        # without a realm, so the password manager must support that fallback.
        auth_handler = HTTPBasicAuthHandler(HTTPPasswordMgrWithDefaultRealm())
        auth_handler.add_password(
            realm=None,
            uri=config.hostname,
            user=config.username,
            passwd=config.password,
        )
        handlers: list[Any] = [auth_handler]
        if not config.verify_ssl:
            import ssl

            handlers.append(HTTPSHandler(context=ssl._create_unverified_context()))
        self.opener = build_opener(*handlers)

    def request(self, method: str, url: str, headers: dict[str, str] | None = None, data: str | bytes | None = None, timeout: int = REQUEST_TIMEOUT) -> SimpleResponse:
        payload = data.encode("utf-8") if isinstance(data, str) else data
        req = Request(url, data=payload, headers=headers or {}, method=method)
        try:
            with self.opener.open(req, timeout=timeout) as response:
                content = response.read()
                text = content.decode("utf-8", errors="replace")
                return SimpleResponse(response.getcode(), text, content)
        except HTTPError as exc:
            # Match requests: callers inspect expected statuses such as MKCOL 405,
            # and raise_for_status() still rejects authentication/server failures.
            with exc:
                content = exc.read()
                return SimpleResponse(exc.code, content.decode("utf-8", errors="replace"), content)
        except Exception as exc:  # noqa: BLE001
            raise SimpleRequestException(str(exc)) from exc

    def put(self, url: str, data: bytes, headers: dict[str, str] | None = None, timeout: int = REQUEST_TIMEOUT) -> SimpleResponse:
        return self.request("PUT", url, headers=headers, data=data, timeout=timeout)

    def delete(self, url: str, timeout: int = REQUEST_TIMEOUT) -> SimpleResponse:
        return self.request("DELETE", url, timeout=timeout)


REQUEST_ERRORS = (requests.RequestException,) if requests is not None else (SimpleRequestException,)


def friendly_webdav_error_message() -> str:
    """Return a user-facing WebDAV connection error message."""
    return "WebDAV 접속에 실패했습니다. URL이 잘못되었거나, WebDAV root 경로 또는 ID/비밀번호를 확인해 주세요."


BUILD_VERSION = 20261210


def default_settings() -> dict[str, Any]:
    return {
        "build_version": BUILD_VERSION,
        "webdav": {
            "hostname": "https://nextcloud.example.com",
            "root": "/remote.php/dav/files/username",
            "sub": "",
            "username": "username",
            "password": "app-password-or-token",
            "verify_ssl": True,
        },
        "telegram": {
            "enabled": False,
            "executable": "telegram-send",
            "config_path": "",
            "timeout_seconds": 60,
        },
        "metadata": {
            "ddns_name": "gw.example.net",
            "ssh_port": "22",
            "intro_text": "장비 상태 자동 보고 예시",
            "memo": "",
        },
        "schedule": {
            "interval_minutes": DEFAULT_INTERVAL_MINUTES,
        },
        "iptime": {
            "enabled": True,
            "config_path": "../list_ip/setting.conf",
            "router_ip": "",
            "user_id": "",
            "user_pw": "",
            "ping_count": 3,
            "timeout_seconds": 10,
        },
        "include": {key: True for key in ALL_SECTIONS},
    }


def load_json_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def resolve_settings_path(settings_path: str | Path | None = None) -> Path:
    """Resolve a settings file path, defaulting to the app-local settings file."""
    if settings_path is None:
        return SETTINGS_PATH
    return Path(settings_path).expanduser().resolve()


def load_settings(settings_path: str | Path | None = None) -> dict[str, Any]:
    base = default_settings()
    loaded = load_json_file(resolve_settings_path(settings_path))
    return deep_merge(base, loaded)


def save_settings(settings: dict[str, Any], settings_path: str | Path | None = None) -> None:
    target_path = resolve_settings_path(settings_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({**settings, "build_version": BUILD_VERSION},
                         ensure_ascii=False, indent=2, sort_keys=True)
    write_private_settings(target_path, payload)


def load_state() -> dict[str, Any]:
    return load_json_file(STATE_PATH)


def save_state(state: dict[str, Any]) -> None:
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def run_command(command: list[str] | str, timeout: int = 20) -> str:
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=isinstance(command, str),
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return f"[command unavailable] {exc}"

    output = (result.stdout or "").strip()
    error = (result.stderr or "").strip()
    if output:
        return output
    if error:
        return error
    return ""


def as_bool(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in {"0", "false", "no", "off"}


def normalize_root(root: str) -> str:
    return root.strip("/")


def get_effective_root(config: WebDAVConfig) -> str:
    return normalize_root(config.root)


def normalize_remote_path(path: str) -> str:
    return path.strip("/")


def normalize_webdav_subs(value: Any) -> list[str]:
    raw_values = value if isinstance(value, list) else [value]
    subs: list[str] = []
    for raw_value in raw_values:
        normalized = normalize_remote_path(str(raw_value or "").strip())
        if normalized not in subs:
            subs.append(normalized)
    return subs


def upload_webdav_subs(config: WebDAVConfig) -> list[str]:
    subs = normalize_webdav_subs(config.sub)
    return subs if subs else [""]


def format_webdav_sub(value: Any) -> str:
    return "\n".join(normalize_webdav_subs(value))


def parse_webdav_sub_input(value: str) -> str | list[str]:
    subs = normalize_webdav_subs(value.splitlines())
    if len(subs) <= 1:
        return subs[0] if subs else ""
    return subs


def compose_webdav_url(config: WebDAVConfig, remote_path: str = "") -> str:
    host = config.hostname.rstrip("/")
    root = get_effective_root(config)
    path = normalize_remote_path(remote_path)
    if root and path:
        encoded = "/".join(quote(part) for part in path.split("/") if part)
        return f"{host}/{root}/{encoded}"
    if root:
        return f"{host}/{root}"
    if path:
        encoded = "/".join(quote(part) for part in path.split("/") if part)
        return f"{host}/{encoded}"
    return host


def build_session(config: WebDAVConfig) -> Any:
    if requests is None:
        return SimpleSession(config)  # type: ignore[return-value]
    session = requests.Session()
    session.auth = (config.username, config.password)
    session.verify = config.verify_ssl
    return session


def propfind(session: requests.Session, url: str, depth: str = "1") -> ET.Element:
    response = session.request(
        "PROPFIND",
        url,
        headers={"Depth": depth},
        data=(
            '<?xml version="1.0" encoding="utf-8" ?>'
            '<d:propfind xmlns:d="DAV:"><d:prop>'
            "<d:resourcetype/><d:getlastmodified/><d:creationdate/><d:getcontentlength/>"
            "<d:quota-available-bytes/>"
            "</d:prop></d:propfind>"
        ),
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    return ET.fromstring(response.text)


def parse_webdav_time(value: str | None) -> datetime | None:
    if not value:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%a, %d %b %Y %H:%M:%S %Z"):
        try:
            parsed = datetime.strptime(value, fmt)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed
        except ValueError:
            continue
    return None


def ensure_sub_directory(session: requests.Session, config: WebDAVConfig) -> None:
    # sub 디렉토리는 tinyGW 아래에 동적으로 위임되어 ensure_remote_directories 에서 재귀적으로 생성됩니다.
    pass


def ensure_remote_directories(session: requests.Session, config: WebDAVConfig, remote_dir: str) -> None:
    normalized = normalize_remote_path(remote_dir)
    if not normalized:
        return
    current = ""
    for part in normalized.split("/"):
        current = f"{current}/{part}".strip("/")
        response = session.request("MKCOL", compose_webdav_url(config, current), timeout=REQUEST_TIMEOUT)
        if response.status_code not in {201, 301, 405}:
            response.raise_for_status()


def upload_remote_file(config: WebDAVConfig, remote_path: str, data: bytes, content_type: str = "text/markdown; charset=utf-8") -> list[str]:
    session = build_session(config)
    ensure_sub_directory(session, config)
    parent_dir = posixpath.dirname(normalize_remote_path(remote_path))
    ensure_remote_directories(session, config, parent_dir)
    deleted = prepare_remote_space(config, remote_path, len(data))
    response = session.put(
        compose_webdav_url(config, remote_path),
        data=data,
        headers={"Content-Type": content_type},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    return deleted


def get_remote_available_bytes(config: WebDAVConfig, remote_dir: str, *, verbose: bool = False) -> int:
    """Read Nextcloud serverinfo freespace in bytes (not user quota)."""
    url = (config.hostname.rstrip("/")
           + "/ocs/v2.php/apps/serverinfo/api/v1/info?format=json&skipApps=true&skipUpdate=true")
    session = build_session(config)
    if verbose:
        print("[dry-run] GET Nextcloud serverinfo API (nextcloud.system.freespace)", flush=True)
    response = session.request("GET", url, headers={"OCS-APIRequest": "true", "Accept": "application/json"},
                               timeout=REQUEST_TIMEOUT)
    if verbose:
        print(f"  HTTP status: {response.status_code}", flush=True)
    if response.status_code in (401, 403):
        raise WebDAVStorageError("Nextcloud serverinfo 접근 권한이 없습니다. WebDAV 설정 계정에 관리자 권한이 필요합니다.")
    if response.status_code == 404:
        raise WebDAVStorageError("Nextcloud serverinfo API를 찾을 수 없습니다. serverinfo 앱 활성화 및 hostname의 Nextcloud 설치 경로를 확인하세요.")
    response.raise_for_status()
    try:
        ocs = json.loads(response.text)["ocs"]
        if str(ocs["meta"]["statuscode"]) not in {"100", "200"}:
            raise ValueError("OCS failure")
        value = ocs["data"]["nextcloud"]["system"]["freespace"]
    except (ValueError, KeyError, TypeError) as exc:
        raise WebDAVStorageError("Nextcloud serverinfo 응답에서 nextcloud.system.freespace를 확인할 수 없어 전송을 중단합니다.") from exc
    if verbose:
        print(f"  nextcloud.system.freespace: {value!r}", flush=True)
    if type(value) is not int or value < 0:
        raise WebDAVStorageError("Nextcloud serverinfo의 nextcloud.system.freespace가 유효한 0 이상의 정수 바이트가 아니므로 전송을 중단합니다.")
    return value


def dry_run_remote_quota(settings: dict[str, Any]) -> int:
    """Probe server free space for configured targets without writes."""
    errors = validate_settings(settings)
    if errors:
        raise ValueError(" / ".join(errors))
    config = build_webdav_config(settings)
    print("[dry-run] WebDAV 용량 조회만 실행합니다 (파일 생성/삭제/업로드 없음).", flush=True)
    print_webdav_wait_warning()
    failed = False
    for directory in build_host_remote_dirs(config):
        print(f"[dry-run] 대상 폴더: /{directory}", flush=True)
        try:
            available = get_remote_available_bytes(config, directory, verbose=True)
        except REQUEST_ERRORS:
            print("[dry-run] 조회 실패: WebDAV 연결/HTTP 오류. 주소, 경로, 인증 및 접근 권한을 확인하세요.", flush=True)
            failed = True
        except (WebDAVStorageError, ET.ParseError) as exc:
            print(f"[dry-run] 조회 실패: {exc}", flush=True)
            failed = True
        else:
            print(f"[dry-run] 조회 성공: 서버 여유={available:,} bytes "
                  f"({available / 1_000_000_000:.3f} GB), "
                  f"5GB 이하={'예' if available <= MIN_REMOTE_FREE_BYTES else '아니오'}", flush=True)
    return 1 if failed else 0


def sender_report_timestamp(entry: dict[str, Any], host_dir: str) -> datetime | None:
    """Identify Markdown reports written by sender.py in this node's directory."""
    path = entry["remote_path"]
    if (entry["is_collection"] or posixpath.dirname(path) != normalize_remote_path(host_dir)
            or posixpath.normpath(path) != path):
        return None
    name = posixpath.basename(path)
    if not re.fullmatch(r"(?:pulse|iptime)_\d{8}_\d{6}\.md", name):
        return None
    return extract_timestamp_from_name(name)


def prepare_remote_space(config: WebDAVConfig, remote_path: str, incoming_bytes: int) -> list[str]:
    """At/below 5 GB free, replace old reports without increasing usage."""
    host_dir = posixpath.dirname(normalize_remote_path(remote_path))
    entries = list_remote_entries(config, host_dir)
    files = [entry for entry in entries if not entry["is_collection"]]
    directory_bytes = sum(entry["size"] for entry in files)
    available = get_remote_available_bytes(config, host_dir)
    print(f"[pulsedav] {host_dir}: 현재 파일 용량={directory_bytes:,} bytes, "
          f"서버 여유={available:,} bytes, 전송={incoming_bytes:,} bytes", flush=True)
    # Reserve the full payload even for overwrites: PUT may use a temporary file.
    # Below the threshold, preserve current free space rather than bulk-deleting
    # history to recover an existing deficit all the way back to 5 GB.
    free_space_floor = min(available, MIN_REMOTE_FREE_BYTES)
    required = free_space_floor + incoming_bytes
    if available >= required:
        return []

    candidates = []
    for entry in files:
        path = entry["remote_path"]
        if path == normalize_remote_path(remote_path):
            continue
        timestamp = sender_report_timestamp(entry, host_dir)
        if timestamp is not None and entry["size"] > 0:
            candidates.append((timestamp, path, entry["size"]))
    candidates.sort()
    if sum(size for _, _, size in candidates) < required - available:
        raise WebDAVStorageError("이전 Markdown 보고서를 모두 정리해도 새 보고서에 필요한 공간을 확보할 수 없어 전송을 중단합니다.")

    deleted: list[str] = []
    for _, path, _ in candidates:
        delete_remote_path(config, path)
        deleted.append(path)
        print(f"[pulsedav] 공간 확보를 위해 이전 보고서 삭제: {path}", flush=True)
        previous_available = available
        available = get_remote_available_bytes(config, host_dir)
        if available >= required:
            return deleted
        if available <= previous_available:
            raise WebDAVStorageError("파일 삭제 후에도 서버 여유 공간이 늘지 않았습니다. 휴지통/할당량을 확인해 주세요. 전송을 중단합니다.")
    raise WebDAVStorageError("서버 여유 공간이 부족하여 기존 공간을 유지하면서 새 보고서를 전송할 수 없습니다.")


def list_remote_entries(config: WebDAVConfig, remote_dir: str) -> list[dict[str, Any]]:
    session = build_session(config)
    root = propfind(session, compose_webdav_url(config, remote_dir), depth="1")
    expected_prefix = get_effective_root(config)
    results: list[dict[str, Any]] = []
    current_dir = normalize_remote_path(remote_dir)

    for response_element in root.findall("d:response", WEBDAV_NS):
        href = response_element.findtext("d:href", default="", namespaces=WEBDAV_NS)
        if not href:
            continue
        parsed_href = unquote(urlparse(href).path).strip("/")
        if expected_prefix and not parsed_href.startswith(expected_prefix + "/"):
            continue
        relative_path = parsed_href[len(expected_prefix):].strip("/") if expected_prefix else parsed_href
        if (relative_path == current_dir or posixpath.dirname(relative_path) != current_dir
                or posixpath.normpath(relative_path) != relative_path):
            continue

        prop = ET.Element("properties")
        for propstat in response_element.findall("d:propstat", WEBDAV_NS):
            status = propstat.findtext("d:status", default="", namespaces=WEBDAV_NS).split()
            properties = propstat.find("d:prop", WEBDAV_NS)
            if len(status) >= 2 and status[1] == "200" and properties is not None:
                prop.extend(properties)
        if not len(prop):
            continue

        results.append(
            {
                "remote_path": relative_path,
                "name": Path(relative_path).name,
                "is_collection": prop.find("d:resourcetype/d:collection", WEBDAV_NS) is not None,
                "modified_at": parse_webdav_time(prop.findtext("d:getlastmodified", default="", namespaces=WEBDAV_NS)),
                "created_at": parse_webdav_time(prop.findtext("d:creationdate", default="", namespaces=WEBDAV_NS)),
                "size": int(prop.findtext("d:getcontentlength", default="0", namespaces=WEBDAV_NS) or 0),
            }
        )
    return results


def delete_remote_path(config: WebDAVConfig, remote_path: str) -> None:
    session = build_session(config)
    response = session.delete(compose_webdav_url(config, remote_path), timeout=REQUEST_TIMEOUT)
    response.raise_for_status()


def print_webdav_wait_warning() -> None:
    print(
        f"WebDAV hostname 주소가 잘못되어 있으면 최대 {REQUEST_TIMEOUT}초 동안 반응이 없을 수 있습니다.",
        flush=True,
    )


def prune_old_remote_files(config: WebDAVConfig, host_dir: str, retention_months: int = RETENTION_MONTHS) -> list[str]:
    cutoff = datetime.now(UTC) - timedelta(days=retention_months * 30)
    deleted: list[str] = []
    try:
        entries = list_remote_entries(config, host_dir)
    except REQUEST_ERRORS:
        return deleted

    for entry in entries:
        timestamp = sender_report_timestamp(entry, host_dir)
        if timestamp is None:
            continue
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=UTC)
        if timestamp < cutoff:
            try:
                delete_remote_path(config, entry["remote_path"])
                deleted.append(entry["remote_path"])
            except REQUEST_ERRORS:
                continue
    return deleted


def extract_timestamp_from_name(name: str) -> datetime | None:
    match = re.search(r"(\d{8}_\d{6})", name)
    if not match:
        return None
    try:
        return datetime.strptime(match.group(1), "%Y%m%d_%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None


def hostname() -> str:
    for command in (
        ["scutil", "--get", "LocalHostName"],
        ["scutil", "--get", "ComputerName"],
        ["hostname"],
    ):
        value = run_command(command, timeout=10).strip()
        if value and "unavailable" not in value and "usage:" not in value.lower() and not value.lower().startswith("hostname:"):
            return value.splitlines()[0].strip()
    return socket.gethostname()


def boot_marker() -> str:
    for candidate in (Path("/proc/sys/kernel/random/boot_id"), Path("/proc/1/stat")):
        try:
            return candidate.read_text(encoding="utf-8").strip()
        except OSError:
            continue
    return f"{platform.node()}-{int(time.time())}"


def uptime_minutes() -> int:
    try:
        uptime_seconds = float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0])
        return max(0, int(uptime_seconds // 60))
    except (OSError, ValueError, IndexError):
        boot_time = time.time() - time.monotonic()
        return max(0, int((time.time() - boot_time) // 60))


def first_after_boot(state: dict[str, Any]) -> bool:
    return state.get("last_boot_marker") != boot_marker()


def recent_boot_times() -> list[str]:
    """Read up to three boot records from wtmp, normalized to Seoul time."""
    try:
        result = subprocess.run(
            ["last", "-x", "--time-format", "iso", "-n", "3", "reboot"],
            capture_output=True, text=True, timeout=10,
            env={**os.environ, "LC_ALL": "C", "TZ": "Asia/Seoul"},
        )
        boots = []
        for line in result.stdout.splitlines() if result.returncode == 0 else []:
            if not line.startswith("reboot "):
                continue
            match = re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:?\d{2}", line)
            if match:
                value = datetime.fromisoformat(match.group()).astimezone(SEOUL)
                formatted = value.strftime("%Y-%m-%d %H:%M:%S KST")
                if formatted not in boots:
                    boots.append(formatted)
        return boots[:3]
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return []


def parse_public_ip(text: str) -> str:
    text = text.strip()
    match = re.search(r"(\d{1,3}(?:\.\d{1,3}){3})", text)
    if match:
        return match.group(1)
    ipv6_match = re.search(r"([0-9a-fA-F:]{3,})", text)
    return ipv6_match.group(1) if ipv6_match else text


def get_public_ip() -> str:
    for command in (
        ["curl", "-fsSL", "https://api.ipify.org"],
        ["curl", "-fsSL", "https://checkip.amazonaws.com"],
    ):
        value = run_command(command, timeout=15).strip()
        if value and "unavailable" not in value and "Could not resolve" not in value:
            return parse_public_ip(value)
    return "확인 실패"


def get_ip_route_default() -> tuple[str, str]:
    if platform.system() == "Darwin":
        return get_ip_route_default_darwin()

    route_output = run_command(["ip", "route"], timeout=10)
    gateway = "확인 실패"
    internal_ip = "확인 실패"
    for line in route_output.splitlines():
        if not line.startswith("default "):
            continue
        parts = line.split()
        if "via" in parts:
            gateway = parts[parts.index("via") + 1]
        if "src" in parts:
            internal_ip = parts[parts.index("src") + 1]
        break

    if internal_ip == "확인 실패":
        host_output = run_command(["hostname", "-I"], timeout=10).strip()
        if host_output and "usage:" not in host_output.lower() and not host_output.lower().startswith("hostname:"):
            internal_ip = host_output.split()[0]
    return internal_ip, gateway


def get_physical_nic_macs() -> list[dict[str, str]]:
    """List physical wired Ethernet interfaces, including disconnected ports."""
    interfaces: list[dict[str, str]] = []
    if platform.system() == "Linux":
        try:
            devices = sorted(Path("/sys/class/net").iterdir())
        except OSError:
            return interfaces
        for device in devices:
            # Virtual links have no device parent; Wi-Fi also uses ARPHRD_ETHER.
            if not (device / "device").exists() or (device / "wireless").exists() or (device / "phy80211").exists():
                continue
            try:
                if (device / "type").read_text().strip() != "1":
                    continue
                mac = (device / "address").read_text().strip().lower()
            except OSError:
                continue
            if re.fullmatch(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}", mac) and mac != "00:00:00:00:00:00":
                interfaces.append({"interface": device.name, "mac_address": mac})
    elif platform.system() == "Darwin":
        output = run_command(["networksetup", "-listallhardwareports"], timeout=10)
        for block in re.split(r"\n\s*\n", output):
            port = re.search(r"^Hardware Port:\s*(.+)$", block, re.MULTILINE)
            name = re.search(r"^Device:\s*(\S+)", block, re.MULTILINE)
            mac = re.search(r"^Ethernet Address:\s*([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})\b", block, re.MULTILINE)
            if port and name and mac and "ethernet" in port.group(1).lower() and "bluetooth" not in port.group(1).lower():
                interfaces.append({"interface": name.group(1), "mac_address": mac.group(1).lower()})
    return interfaces


def get_mac_address() -> str:
    """Return the default-route interface's MAC, without inventing a fallback."""
    if platform.system() == "Darwin":
        route = run_command(["route", "-n", "get", "default"], timeout=10)
        interface = re.search(r"^\s*interface:\s*(\S+)", route, re.MULTILINE)
        if not interface:
            return "확인 실패"
        details = run_command(["ifconfig", interface.group(1)], timeout=10)
        pattern = r"\bether\s+([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})\b"
    else:
        route = run_command(["ip", "route"], timeout=10)
        interface = re.search(r"^default\s+[^\n]*?\bdev\s+(\S+)", route, re.MULTILINE)
        if not interface:
            return "확인 실패"
        details = run_command(["ip", "link", "show", "dev", interface.group(1)], timeout=10)
        pattern = r"\blink/ether\s+([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})\b"
    match = re.search(pattern, details)
    return match.group(1).lower() if match else "확인 실패"


def get_ip_route_default_darwin() -> tuple[str, str]:
    """Return internal IP and default gateway on macOS."""
    gateway = "확인 실패"
    interface_name = ""
    route_output = run_command(["route", "-n", "get", "default"], timeout=10)
    for line in route_output.splitlines():
        stripped = line.strip()
        if stripped.startswith("gateway:"):
            gateway = stripped.split(":", 1)[1].strip() or gateway
        elif stripped.startswith("interface:"):
            interface_name = stripped.split(":", 1)[1].strip()

    internal_ip = "확인 실패"
    if interface_name:
        ip_output = run_command(["ipconfig", "getifaddr", interface_name], timeout=10).strip()
        if ip_output and "usage:" not in ip_output.lower() and not ip_output.lower().startswith("ipconfig:"):
            internal_ip = ip_output.splitlines()[0].strip()

    if internal_ip == "확인 실패" and interface_name:
        ifconfig_output = run_command(["ifconfig", interface_name], timeout=10)
        match = re.search(r"\binet\s+(\d{1,3}(?:\.\d{1,3}){3})\b", ifconfig_output)
        if match:
            internal_ip = match.group(1)

    return internal_ip, gateway


def read_cpu_times() -> tuple[int, int]:
    values = Path("/proc/stat").read_text(encoding="utf-8").splitlines()[0].split()[1:]
    numbers = [int(value) for value in values]
    idle = numbers[3] + numbers[4]
    total = sum(numbers)
    return idle, total


def cpu_usage_percent() -> float | None:
    try:
        idle1, total1 = read_cpu_times()
        time.sleep(0.2)
        idle2, total2 = read_cpu_times()
    except (OSError, ValueError, IndexError):
        return None
    total_delta = total2 - total1
    idle_delta = idle2 - idle1
    if total_delta <= 0:
        return None
    return round(100.0 * (1.0 - (idle_delta / total_delta)), 1)


def get_cpu_info() -> dict[str, Any]:
    model_name = ""
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore").splitlines():
            if ":" not in line:
                continue
            key, value = [part.strip() for part in line.split(":", 1)]
            if key in {"model name", "Hardware"}:
                model_name = value
                break
    except OSError:
        pass

    loadavg = ""
    try:
        loadavg = Path("/proc/loadavg").read_text(encoding="utf-8").split()[:3]
        loadavg = ", ".join(loadavg)
    except OSError:
        loadavg = ""

    return {
        "architecture": platform.machine(),
        "cores": os.cpu_count() or 0,
        "model": model_name or platform.processor() or "unknown",
        "loadavg": loadavg or "확인 실패",
        "usage_percent": cpu_usage_percent(),
    }


def parse_nvidia_smi_lines(output: str) -> list[dict[str, str]]:
    gpus: list[dict[str, str]] = []
    for line in output.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 6:
            continue
        gpus.append(
            {
                "index": parts[0],
                "name": parts[1],
                "driver": parts[2],
                "memory_total_mb": parts[3],
                "memory_used_mb": parts[4],
                "temperature_c": parts[5],
            }
        )
    return gpus


def get_gpu_info() -> dict[str, Any]:
    smi = run_command(
        [
            "nvidia-smi",
            "--query-gpu=index,name,driver_version,memory.total,memory.used,temperature.gpu",
            "--format=csv,noheader,nounits",
        ],
        timeout=20,
    )
    if smi and "unavailable" not in smi and "not found" not in smi.lower():
        gpus = parse_nvidia_smi_lines(smi)
        if gpus:
            return {"count": len(gpus), "items": gpus, "source": "nvidia-smi"}

    lspci = run_command("lspci | grep -Ei 'vga|3d|display'", timeout=20)
    if lspci:
        items = [{"name": line.strip()} for line in lspci.splitlines() if line.strip()]
        return {"count": len(items), "items": items, "source": "lspci"}

    return {"count": 0, "items": [], "source": "none"}


def get_disk_usage() -> str:
    output = run_command(["df", "-Pk"], timeout=15)
    if len(output.splitlines()) < 2:
        return "확인 실패"
    rows = []
    for line in output.splitlines()[1:]:
        fields = line.split(None, 5)
        if len(fields) != 6:
            continue
        device, total, used, available, percent, mount = fields
        try:
            total, used, available = int(total), int(used), int(available)
        except ValueError:
            continue
        if total * 1024 < MIN_DISK_BYTES:
            continue
        rows.append(f"{device}  {total / 1024**2:.2f}  {used / 1024**2:.2f}  "
                    f"{available / 1024**2:.2f}  {percent}  {mount}")
    return ('Filesystem  Size(GiB)  Used(GiB)  Available(GiB)  Use%  Mounted on\n'
            + '\n'.join(rows)) if rows else "100GB 이상 디스크 없음"


def get_disk_forecast(alerts: list[str] | None = None, persist: bool = True) -> str:
    """Track >=80% usage and extrapolate available-space exhaustion at >=90%."""
    now = datetime.now(SEOUL)
    history = load_json_file(DISK_HISTORY_PATH)
    updated = {}
    messages = []
    output = run_command(["df", "-Pk"], timeout=15)
    for line in output.splitlines()[1:]:
        fields = line.split(None, 5)
        if len(fields) != 6:
            continue
        device, total, used, available, _, mount = fields
        try:
            total, used, available = int(total), int(used), int(available)
        except ValueError:
            continue
        if total * 1024 < MIN_DISK_BYTES or used + available <= 0:
            continue
        capacity = used + available  # df's usable capacity, excluding reserved blocks
        percent = used / capacity * 100
        if percent < 80:
            continue  # Start a new observation period after cleanup below 80%.
        key = json.dumps([device, mount], ensure_ascii=False)
        samples = []
        previous = history.get(key, [])
        for sample in previous if isinstance(previous, list) else []:
            try:
                instant = datetime.fromisoformat(sample['at'])
                if (sample['capacity_kib'] == capacity and instant.tzinfo is not None
                        and instant < now and isinstance(sample['used_kib'], int)):
                    samples.append(sample)
            except (KeyError, TypeError, ValueError):
                continue
        samples.sort(key=lambda sample: sample['at'])
        samples.append({'at': now.isoformat(), 'used_kib': used, 'capacity_kib': capacity})
        samples = samples[-10000:]
        updated[key] = samples
        message = f"- {mount} ({device}): 사용 {percent:.1f}%, 잔여 {max(0, available) / 1024**2:.2f} GiB"
        if percent >= 90:
            message += " — 잔여 용량 10% 이하 경고"
            if available <= 0:
                message += ", 사용 가능 공간 소진 (100% 도달)"
            elif len(samples) < 2:
                message += ", 예상 포화일: 이력 부족 (다음 측정부터 계산)"
            else:
                first = samples[0]
                elapsed_days = (now - datetime.fromisoformat(first['at'])).total_seconds() / 86400
                rate = (used - first['used_kib']) / elapsed_days
                message += f", 관측 {elapsed_days:.2f}일 / 평균 증가 {rate / 1024**2:.3f} GiB/일"
                if rate <= 0:
                    message += ", 예상 포화일: 증가 추세 없음"
                else:
                    days_left = available / rate
                    try:
                        full_at = now + timedelta(days=days_left)
                        message += f", 약 {days_left:.1f}일 후 100% 예상 ({full_at:%Y-%m-%d %H:%M} KST)"
                    except OverflowError:
                        message += ", 예상 포화일: 계산 가능한 날짜 범위 초과"
        else:
            message += " — 사용률 80% 이상, 이력 기록 중 (90%부터 포화일 예측)"
        messages.append(message)
        if percent > 95 and alerts is not None:
            alerts.append(message)
    if not output or len(output.splitlines()) < 2:
        return "- 디스크 예측: 용량 조회 실패"
    if not persist:
        return '\n'.join(messages) or "- 100GB 이상 대상 디스크: 사용률 80% 미만 또는 대상 없음"
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=APP_DIR,
                                         prefix='disk-history-', delete=False) as temporary:
            json.dump(updated, temporary, ensure_ascii=False)
        os.replace(temporary.name, DISK_HISTORY_PATH)
    except OSError:
        messages.append("- 디스크 이력 저장 실패: 앱 디렉터리 쓰기 권한을 확인하세요")
    return '\n'.join(messages) or "- 100GB 이상 대상 디스크: 사용률 80% 미만 또는 대상 없음"


def get_screen_list() -> str:
    return run_command(["screen", "-ls"], timeout=15) or "screen 없음 또는 확인 실패"


def get_crontab_list() -> str:
    username = os.environ.get("USER") or run_command(["whoami"], timeout=5).strip() or "unknown"
    user_cron = run_command(["crontab", "-l"], timeout=15)
    root_hint = run_command(["sudo", "-n", "crontab", "-l"], timeout=15)
    sections = [f"[user:{username}]\n{user_cron or '(empty)'}"]
    if root_hint and "password is required" not in root_hint.lower() and "not allowed" not in root_hint.lower():
        sections.append(f"[root]\n{root_hint}")
    return "\n\n".join(sections)


def warn_docker_group_membership() -> None:
    """Warn once at CLI startup; never change groups or request elevation."""
    if platform.system() != "Linux" or os.geteuid() == 0:
        return
    import grp
    import pwd

    try:
        account = pwd.getpwuid(os.geteuid())
        try:
            docker_group = grp.getgrnam("docker")
        except KeyError:
            print(
                f"WARNING: Docker 그룹 확인: 사용자 '{account.pw_name}'의 머신에 docker 그룹이 없습니다. "
                "Docker Engine 설치 및 Docker context/소켓 설정을 확인하세요.",
                file=sys.stderr, flush=True,
            )
            return
        active_groups = set(os.getgroups()) | {os.getegid()}
        if docker_group.gr_gid in active_groups:
            return
        configured_groups = os.getgrouplist(account.pw_name, account.pw_gid)
        if docker_group.gr_gid in configured_groups:
            message = (
                f"사용자 '{account.pw_name}'은 docker 그룹에 등록되어 있지만 현재 프로세스에는 적용되지 않았습니다. "
                "로그아웃 후 다시 로그인하고 PulseDAV를 다시 실행하세요."
            )
        else:
            message = (
                f"현재 사용자 '{account.pw_name}'이 docker 그룹에 포함되어 있지 않습니다. "
                "Docker 소켓 접근 시 permission denied가 발생할 수 있습니다.\n"
                f"Docker 관리 권한을 부여하려면: sudo usermod -aG docker {shlex.quote(account.pw_name)}\n"
                "그룹 변경 후 로그아웃/로그인하세요. docker 그룹은 root 수준의 권한을 부여합니다."
            )
        print(f"WARNING: {message}", file=sys.stderr, flush=True)
    except (KeyError, OSError):
        print("WARNING: 현재 사용자의 Docker 그룹 정보를 확인하지 못했습니다. id 명령으로 확인하세요.",
              file=sys.stderr, flush=True)


def get_docker_status() -> str:
    outputs: list[str] = []
    for command in (
        ["docker", "info", "--format", "Server {{.ServerVersion}} / {{.OperatingSystem}}"],
        ["docker", "ps", "--format", "table {{.Names}}\t{{.Status}}\t{{.Ports}}"],
    ):
        try:
            result = subprocess.run(command, capture_output=True, text=True, check=False, timeout=20)
        except FileNotFoundError:
            return "Docker 상태 확인 불가: docker 명령이 설치되지 않았거나 실행 환경의 PATH에 없습니다."
        except subprocess.TimeoutExpired:
            return "Docker 상태 확인 불가: Docker 조회 시간이 초과되었습니다."
        except OSError:
            return "Docker 상태 확인 불가: docker 명령을 실행할 수 없습니다."
        if result.returncode:
            detail = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part and part.strip())
            if "permission denied" in detail.lower():
                return (
                    "Docker 상태 확인 불가: PulseDAV 실행 계정에 Docker 접근 권한이 없습니다.\n"
                    "실행 중인 컨테이너의 상태는 확인하지 못했습니다.\n"
                    "해당 머신에서 PulseDAV와 같은 계정으로 id, ls -l /var/run/docker.sock, docker ps를 확인하세요."
                )
            if "cannot connect to the docker daemon" in detail.lower():
                return "Docker 상태 확인 불가: Docker daemon에 연결할 수 없습니다. 실행 상태와 Docker context를 확인하세요."
            return f"Docker 상태 확인 불가: docker {command[1]} 실패 (종료 코드 {result.returncode}).\n{detail}".strip()
        outputs.append(result.stdout.strip())
    return "\n\n".join(outputs).strip()


def get_user_services() -> str:
    username = os.environ.get("USER") or run_command(["whoami"], timeout=5).strip() or "unknown"
    user_units = run_command(
        ["systemctl", "--user", "list-units", "--type=service", "--state=running", "--no-pager", "--no-legend"],
        timeout=20,
    )
    service_files = run_command(
        ["find", str(Path.home() / ".config/systemd/user"), "-maxdepth", "1", "-name", "*.service", "-print"],
        timeout=20,
    )
    launchd = ""
    if platform.system() == "Darwin":
        launchd = run_command(["launchctl", "list"], timeout=20)
    parts = [f"사용자: {username}"]
    if user_units:
        parts.append("[systemd --user running services]\n" + user_units)
    if service_files and "No such file" not in service_files:
        parts.append("[user service files]\n" + service_files)
    if launchd:
        parts.append("[launchctl]\n" + launchd)
    if len(parts) == 1:
        parts.append("확인 가능한 사용자 서비스가 없습니다.")
    return "\n\n".join(parts)


def resolve_app_relative_path(path_value: str) -> Path:
    path = Path(path_value).expanduser()
    if path.is_absolute():
        return path
    return (APP_DIR / path).resolve()


def load_key_value_config(path: Path) -> dict[str, str]:
    config: dict[str, str] = {}
    if not path.exists():
        return config
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
            continue
        if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
            value = value[1:-1]
        config[key] = value
    return config


def ip_sort_key(value: str) -> tuple[int, Any]:
    try:
        parts = [int(part) for part in value.split(".")]
    except ValueError:
        return (1, value)
    if len(parts) == 4 and all(0 <= part <= 255 for part in parts):
        return (0, tuple(parts))
    return (1, value)


def format_iptime_rows(stations: list[dict[str, Any]]) -> str:
    rows: list[dict[str, str]] = []
    for station in stations:
        info = station.get("info") or {}
        connection = station.get("connection") or {}
        ip = str(info.get("ip") or "").strip()
        if not ip:
            continue
        rows.append(
            {
                "ip": ip,
                "name": str(info.get("name") or "-"),
                "mac": str(station.get("mac") or "-"),
                "type": str(connection.get("type") or "-"),
            }
        )

    rows.sort(key=lambda row: ip_sort_key(row["ip"]))
    lines = [f"{'IP':<15} {'NAME':<28} {'MAC':<17} TYPE", f"{'-' * 15} {'-' * 28} {'-' * 17} {'-' * 8}"]
    for row in rows:
        lines.append(f"{row['ip']:<15} {row['name'][:28]:<28} {row['mac']:<17} {row['type']}")
    lines.append("")
    lines.append(f"Total devices with IP: {len(rows)}")
    return "\n".join(lines)


def parse_iptime_address(address: str) -> tuple[str, str]:
    normalized = address.strip()
    if not normalized:
        normalized = "10.0.0.1"
    if "://" not in normalized:
        normalized = f"http://{normalized}"

    parsed = urlparse(normalized)
    if not parsed.hostname:
        raise ValueError(f"Invalid ipTIME address: {address}")

    scheme = parsed.scheme or "http"
    netloc = parsed.netloc
    base_path = parsed.path.rstrip("/")
    base_url = f"{scheme}://{netloc}{base_path}".rstrip("/")
    return base_url, parsed.hostname


def get_iptime_report(settings: dict[str, Any]) -> str:
    iptime_settings = settings.get("iptime", {})
    if not as_bool(iptime_settings.get("enabled"), True):
        return "ipTIME 장치 목록 수집이 비활성화되어 있습니다."

    user_id = str(iptime_settings.get("user_id") or "").strip()
    user_pw = str(iptime_settings.get("user_pw") or "").strip()
    if not user_id or not user_pw:
        return "ipTIME 로그인 설정이 없어 장치 목록 수집을 건너뜁니다. iptime.user_id/user_pw를 설정해 주세요."

    config_path_value = str(iptime_settings.get("config_path", "../list_ip/setting.conf")).strip()
    file_config = load_key_value_config(resolve_app_relative_path(config_path_value)) if config_path_value else {}
    router_ip = str(iptime_settings.get("router_ip") or file_config.get("ROUTER_IP") or "10.0.0.1").strip()
    ping_count = int(iptime_settings.get("ping_count") or 3)
    timeout_seconds = int(iptime_settings.get("timeout_seconds") or 10)

    try:
        base_url, ping_host = parse_iptime_address(router_ip)
    except ValueError as exc:
        return f"ipTIME 주소 설정 오류: {exc}"

    lines = [f"Checking router status with ping: {ping_host}"]
    ping_result = run_command(["ping", "-c", str(max(1, ping_count)), ping_host], timeout=max(5, ping_count * 4))
    lines.append(ping_result.strip() or "ping 결과 없음")
    if " 0.0% packet loss" in ping_result or " 0% packet loss" in ping_result:
        lines.append(f"Ping status: reachable ({ping_host})")
    else:
        lines.append(f"Ping status: unreachable ({ping_host})")
    lines.append("")

    if requests is None:
        lines.append("requests 모듈이 없어 ipTIME API를 호출할 수 없습니다.")
        return "\n".join(lines)

    api_url = f"{base_url}/cgi/service.cgi"
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-store",
        "Origin": base_url,
        "Referer": f"{base_url}/ui/",
        "X-Requested-With": "XMLHttpRequest",
        "User-Agent": "Mozilla/5.0",
    }
    session = requests.Session()

    try:
        login_response = session.post(
            api_url,
            headers=headers,
            json={"method": "session/login", "params": {"id": user_id, "pw": user_pw}},
            timeout=timeout_seconds,
        )
        login_response.raise_for_status()
        login_data = login_response.json()
        if login_data.get("result") != "done":
            lines.append("Login failed")
            lines.append(json.dumps(login_data, ensure_ascii=False))
            return "\n".join(lines)

        session_response = session.post(api_url, headers=headers, json={"method": "session/info"}, timeout=timeout_seconds)
        session_response.raise_for_status()
        session_data = session_response.json()
        session_result = session_data.get("result") or {}
        session_level = session_result.get("level") if isinstance(session_result, dict) else session_data.get("level")
        if session_level != "auth":
            lines.append("Session auth check failed")
            lines.append(json.dumps(session_data, ensure_ascii=False))
            return "\n".join(lines)

        stations_response = session.post(
            api_url,
            headers=headers,
            json={"method": "network/interface/lan/stations"},
            timeout=timeout_seconds,
        )
        stations_response.raise_for_status()
        stations_data = stations_response.json()
    except REQUEST_ERRORS + (ValueError,) as exc:
        lines.append(f"ipTIME API 호출 실패: {exc}")
        return "\n".join(lines)

    if stations_data.get("error"):
        lines.append("Failed to load station list")
        lines.append(json.dumps(stations_data["error"], ensure_ascii=False))
        return "\n".join(lines)

    lines.append(format_iptime_rows(stations_data.get("result") or []))
    return "\n".join(lines)


MEMO_MAX_LINES = 5
MEMO_HEADING = "## 노드 메모"


def node_memo(settings: dict[str, Any]) -> str:
    memo = settings.get("metadata", {}).get("memo")
    if not isinstance(memo, str):
        return ""
    return "\n".join(memo.splitlines()[:MEMO_MAX_LINES]).rstrip()


def format_markdown(settings: dict[str, Any], snapshot: dict[str, Any], is_first_boot_message: bool, reboot_run: bool = False) -> str:
    now = snapshot["collected_at"]
    lines = [
        f"# PulseDAV Report - {snapshot['hostname']}",
        "",
        settings["metadata"].get("intro_text", "").strip() or "장비 상태 자동 보고",
        "",
        f"- 생성 시각: {now}",
        f"- 호스트명: {snapshot['hostname']}",
        f"- 운영체제: {snapshot['os']}",
    ]

    minutes = snapshot["uptime_minutes"]
    collected_at = datetime.strptime(now.rsplit(" ", 1)[0], "%Y-%m-%d %H:%M:%S").replace(tzinfo=SEOUL)
    booted_at = collected_at - timedelta(minutes=minutes)
    days, remaining_minutes = divmod(minutes, 24 * 60)
    hours = remaining_minutes // 60
    prefix = "reboot 시점 전송, " if reboot_run else "부팅한 직후 전송, " if is_first_boot_message else ""
    lines.append(
        f"- 상태 메세지: {prefix}up 이후 {minutes}분 "
        f"({booted_at:%Y-%m-%d %H:%M} KST부터, {days}일 {hours}시간 동작중)"
    )
    if snapshot.get("power"):
        lines.append(f"- 전원: {snapshot['power']}")
    boots = snapshot.get("recent_boot_times", [])
    lines.append("- 최근 부팅 시각 (최대 3개, 최신순):")
    if boots:
        lines.extend(f"  - {value}" for value in boots[:3])
    else:
        lines.append(f"  - {booted_at:%Y-%m-%d %H:%M} KST (uptime 기반 추정)")
        lines.append("  - 과거 부팅 기록 확인 불가 (last/wtmp 기록 없음 또는 조회 실패)")

    lines.extend(
        [
            f"- 내부 IP: {snapshot['network']['internal_ip']}",
            f"- MAC 주소: {snapshot['network'].get('mac_address', '확인 실패')}",
            f"- Public IP: {snapshot['network']['public_ip']}",
            f"- 내부 GW: {snapshot['network']['gateway']}",
            f"- DDNS 이름: {snapshot['network']['ddns_name'] or '미설정'}",
            f"- SSH 포트: {snapshot['network']['ssh_port']}",
            "",
        ]
    )

    memo = node_memo(settings)
    if memo:
        lines.extend([MEMO_HEADING, ""])
        lines.extend("    " + line if line.strip() else "" for line in memo.splitlines())
        lines.append("")

    include = settings["include"]

    if include.get("cpu"):
        cpu = snapshot["cpu"]
        lines.extend(
            [
                "## CPU 상태",
                "",
                f"- 모델: {cpu['model']}",
                f"- 아키텍처: {cpu['architecture']}",
                f"- 코어 수: {cpu['cores']}",
                f"- Load Average: {cpu['loadavg']}",
                f"- 사용률: {cpu['usage_percent']}%" if cpu["usage_percent"] is not None else "- 사용률: 확인 실패",
                "",
            ]
        )

    if include.get("network"):
        lines.extend(["## 물리 유선 NIC MAC 주소", ""])
        physical_nics = snapshot["network"].get("physical_nics", [])
        if physical_nics:
            for nic in physical_nics:
                lines.append(f"- {nic['interface']}: {nic['mac_address']}")
        else:
            lines.append("물리 유선 NIC 없음 또는 확인 실패")
        lines.append("")
        lines.extend(
            [
                "## 네트워크",
                "",
                "```text",
                snapshot["network"]["detail"],
                "```",
                "",
            ]
        )

    if include.get("gpu"):
        gpu = snapshot["gpu"]
        lines.extend([f"## GPU 리스트 및 스펙", "", f"- GPU 개수: {gpu['count']}", f"- 수집 소스: {gpu['source']}", ""])
        if gpu["items"]:
            lines.append("```text")
            for item in gpu["items"]:
                lines.append(", ".join(f"{key}={value}" for key, value in item.items()))
            lines.append("```")
        else:
            lines.append("GPU 없음")
        lines.append("")

    if include.get("disk"):
        lines.extend(["## HDD 공간", "", "```text", snapshot["disk"], "```", ""])
        lines.extend(["### 디스크 용량 예측", "", snapshot.get("disk_forecast", "- 예측 정보 없음"), ""])

    if include.get("user_services"):
        lines.extend(["## 서비스 중 사용자가 실행한 서비스", "", "```text", snapshot["user_services"], "```", ""])

    if include.get("screen"):
        lines.extend(["## screen 리스트", "", "```text", snapshot["screen"], "```", ""])

    if include.get("crontab"):
        lines.extend(["## crontab", "", "```text", snapshot["crontab"], "```", ""])

    if include.get("docker"):
        lines.extend(["## docker 운영 상태", "", "```text", snapshot["docker"], "```", ""])

    return "\n".join(lines).rstrip() + "\n"


def collect_snapshot(settings: dict[str, Any]) -> dict[str, Any]:
    internal_ip, gateway = get_ip_route_default()
    disk_alerts: list[str] = []
    disk_forecast = get_disk_forecast(disk_alerts) if settings['include'].get('disk') else ''
    return {
        "hostname": hostname(),
        "os": f"{platform.system()} {platform.release()}",
        "collected_at": datetime.now(SEOUL).strftime("%Y-%m-%d %H:%M:%S %Z"),
        "uptime_minutes": uptime_minutes(),
        "recent_boot_times": recent_boot_times(),
        "power": power_report(),
        "cpu": get_cpu_info(),
        "network": {
            "internal_ip": internal_ip,
            "mac_address": get_mac_address(),
            "physical_nics": get_physical_nic_macs(),
            "public_ip": get_public_ip(),
            "gateway": gateway,
            "ddns_name": settings["metadata"].get("ddns_name", "").strip(),
            "ssh_port": str(settings["metadata"].get("ssh_port", "22")).strip() or "22",
            "detail": run_command(["ip", "addr"], timeout=15) or run_command(["ifconfig"], timeout=15) or "확인 실패",
        },
        "gpu": get_gpu_info(),
        "disk": get_disk_usage(),
        "disk_forecast": disk_forecast,
        "disk_alerts": disk_alerts,
        "user_services": get_user_services(),
        "screen": get_screen_list(),
        "crontab": get_crontab_list(),
        "docker": get_docker_status(),
    }


def validate_settings(settings: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    webdav = settings.get("webdav", {})
    if not str(webdav.get("hostname", "")).strip():
        errors.append("WebDAV 주소가 비어 있습니다.")
    if not str(webdav.get("username", "")).strip():
        errors.append("WebDAV 사용자명이 비어 있습니다.")
    if not str(webdav.get("password", "")).strip():
        errors.append("WebDAV 비밀번호가 비어 있습니다.")
    interval = int(settings.get("schedule", {}).get("interval_minutes", DEFAULT_INTERVAL_MINUTES) or DEFAULT_INTERVAL_MINUTES)
    if interval <= 0:
        errors.append("전송 주기는 1분 이상이어야 합니다.")
    return errors


def build_webdav_config(settings: dict[str, Any]) -> WebDAVConfig:
    webdav = settings["webdav"]
    return WebDAVConfig(
        hostname=str(webdav.get("hostname", "")).strip(),
        root=str(webdav.get("root", "")).strip(),
        username=str(webdav.get("username", "")).strip(),
        password=str(webdav.get("password", "")).strip(),
        verify_ssl=as_bool(webdav.get("verify_ssl"), True),
        sub=webdav.get("sub", ""),
    )


def build_host_remote_dir(webdav_config: WebDAVConfig) -> str:
    return build_host_remote_dirs(webdav_config)[0]


def build_host_remote_dirs(webdav_config: WebDAVConfig) -> list[str]:
    host_name = normalize_remote_path(hostname())
    remote_dirs: list[str] = []
    for sub in upload_webdav_subs(webdav_config):
        if sub:
            remote_dirs.append(posixpath.join("tinyGW", sub, host_name).strip("/"))
        else:
            remote_dirs.append(posixpath.join("tinyGW", host_name).strip("/"))
    return remote_dirs


def format_iptime_markdown(report: str, settings: dict[str, Any]) -> str:
    return "\n".join(
        [
            f"# ipTIME LAN List - {hostname()}",
            "",
            settings["metadata"].get("intro_text", "").strip() or "ipTIME 장치 목록",
            "",
            f"- 생성 시각: {datetime.now(SEOUL).strftime('%Y-%m-%d %H:%M:%S %Z')}",
            f"- 호스트명: {hostname()}",
            "",
            "```text",
            report.rstrip(),
            "```",
            "",
        ]
    )



def telegram_host_info(snapshot: dict[str, Any] | None = None) -> str:
    if snapshot is None:
        internal_ip, _ = get_ip_route_default()
        host, public_ip = hostname(), get_public_ip()
    else:
        network = snapshot.get('network', {})
        host = snapshot.get('hostname', '확인 실패')
        internal_ip = network.get('internal_ip', '확인 실패')
        public_ip = network.get('public_ip', '확인 실패')
    return f"🖥️ Host: {host}\n🏠 Local IP: {internal_ip}\n🌐 Public IP: {public_ip}"


def telegram_disk_info(snapshot: dict[str, Any] | None = None) -> str:
    usage = snapshot.get('disk') if snapshot is not None else None
    if usage is None:
        usage = get_disk_usage()
    rows = []
    for line in usage.splitlines()[1:]:
        fields = line.split(None, 5)
        if len(fields) == 6 and re.fullmatch(r'\d+(?:\.\d+)?%', fields[4]):
            rows.append(f"💽 {fields[0]} ({fields[5]}): {fields[4]}")
    return '\n'.join(rows) or f"💽 {usage}"


def send_telegram_report(settings: dict[str, Any], markdown: str, file_name: str | None,
                         snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
    """Send the WebDAV report as a document; Telegram failures are non-fatal."""
    config = settings.get("telegram") or {}
    if not as_bool(config.get("enabled"), False):
        return {"status": "disabled"}
    try:
        executable = str(config.get("executable") or "telegram-send")
        command = [str(Path(executable).expanduser())]
        config_path = str(config.get("config_path") or "").strip()
        if config_path:
            path = Path(config_path).expanduser()
            if not path.is_absolute():
                path = APP_DIR / path
            command.extend(["--config", str(path)])
        timeout = int(config.get("timeout_seconds", 60))
        if timeout <= 0:
            raise ValueError("timeout_seconds must be positive")
        if file_name is None:
            result = subprocess.run(command + ['--', markdown], capture_output=True, text=True,
                                    timeout=timeout, check=False)
            if result.returncode:
                raise RuntimeError(f"telegram-send exit code {result.returncode}")
            print("[pulsedav] Telegram 전송 완료")
            return {'status': 'sent'}
        caption = telegram_host_info(snapshot)
        if snapshot and snapshot.get("power"):
            caption += f"\n전원: {snapshot['power']}"
        memo = node_memo(settings)
        if memo:
            caption += f'\n📝 메모: {memo}'
        caption += '\n' + telegram_disk_info(snapshot)
        if len(caption.encode('utf-16-le')) // 2 > 1000:
            markdown += '\n\n## Telegram 장비·디스크 정보\n\n' + caption + '\n'
            caption = caption.encode('utf-16-le')[:1900].decode('utf-16-le', errors='ignore') + '\n… 전체 정보는 첨부 파일 참조'
        with tempfile.TemporaryDirectory(prefix="pulsedav-telegram-") as directory:
            report_path = Path(directory) / file_name
            report_path.write_text(markdown, encoding="utf-8")
            command.extend(["--caption", caption, "--file", str(report_path)])
            result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
            if result.returncode:
                raise RuntimeError(f"telegram-send exit code {result.returncode}")
        print("[pulsedav] Telegram 전송 완료")
        return {"status": "sent"}
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, RuntimeError) as exc:
        # Do not log CLI output: it may include credentials from telegram-send.
        error = ("telegram-send 실행 파일을 찾을 수 없습니다" if isinstance(exc, FileNotFoundError)
                 else "Telegram 전송 제한 시간 초과" if isinstance(exc, subprocess.TimeoutExpired)
                 else "Telegram 전송 실패: 설정 및 telegram-send 실행 환경을 확인하세요")
        print(f"[pulsedav] {error}")
        return {"status": "failed", "error": error}


def send_telegram_disk_test(settings: dict[str, Any]) -> dict[str, Any]:
    """Explicit manual test, independent of WebDAV and automatic alert state."""
    internal_ip, _ = get_ip_route_default()
    snapshot = {'hostname': hostname(), 'network': {
        'internal_ip': internal_ip, 'public_ip': get_public_ip(),
    }, 'disk': get_disk_usage()}
    report = ("PulseDAV 디스크 용량 테스트\n\n"
              + f"점검 시각: {datetime.now(SEOUL):%Y-%m-%d %H:%M:%S} KST\n\n"
              + telegram_host_info(snapshot) + '\n' + telegram_disk_info(snapshot)
              + '\n\n현재 디스크 용량\n' + snapshot['disk'] + '\n\n용량 예측\n'
              + get_disk_forecast(persist=False) + '\n')
    test_settings = {**settings, 'telegram': {**settings.get('telegram', {}), 'enabled': True}}
    result = send_telegram_report(test_settings, report, None, snapshot)
    return {**result, 'preview': report}


def send_iptime_list(settings: dict[str, Any] | None = None, settings_path: str | Path | None = None) -> dict[str, Any]:
    settings = settings or load_settings(settings_path)
    errors = validate_settings(settings)
    if errors:
        raise ValueError(" / ".join(errors))

    report = get_iptime_report(settings)
    markdown = format_iptime_markdown(report, settings)
    webdav_config = build_webdav_config(settings)
    host_dirs = build_host_remote_dirs(webdav_config)
    file_name = f"iptime_{datetime.now(SEOUL).strftime('%Y%m%d_%H%M%S')}.md"
    remote_paths = [posixpath.join(host_dir, file_name).strip("/") for host_dir in host_dirs]
    destination_urls = [compose_webdav_url(webdav_config, remote_path) for remote_path in remote_paths]
    deleted: list[str] = []
    try:
        print_webdav_wait_warning()
        for host_dir, remote_path in zip(host_dirs, remote_paths):
            deleted.extend(upload_remote_file(webdav_config, remote_path, markdown.encode("utf-8")) or [])
            deleted.extend(prune_old_remote_files(webdav_config, host_dir, RETENTION_MONTHS))
    except REQUEST_ERRORS as exc:
        raise WebDAVConnectionError(friendly_webdav_error_message()) from exc

    telegram_result = send_telegram_report(settings, markdown, file_name)

    return {
        "telegram": telegram_result,
        "remote_path": remote_paths[0],
        "remote_paths": remote_paths,
        "remote_directory": host_dirs[0],
        "remote_directories": host_dirs,
        "destination_url": destination_urls[0],
        "destination_urls": destination_urls,
        "webdav_hostname": webdav_config.hostname,
        "webdav_root": webdav_config.root,
        "webdav_sub": format_webdav_sub(webdav_config.sub),
        "webdav_username": webdav_config.username,
        "file_name": file_name,
        "host_name": hostname(),
        "deleted_paths": deleted,
        "preview": report,
    }


def send_disk_alert(settings: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    """Send at most once per KST half-day, independently of WebDAV delivery."""
    if not snapshot.get('disk_alerts'):
        return {'status': 'not_needed'}
    if not as_bool(settings.get('telegram', {}).get('enabled'), False):
        return {'status': 'disabled'}
    import fcntl

    now = datetime.now(SEOUL)
    slot = f"{now:%Y-%m-%d}-{'am' if now.hour < 12 else 'pm'}"
    try:
        with DISK_ALERT_STATE_PATH.open('a+', encoding='utf-8') as state_file:
            fcntl.flock(state_file, fcntl.LOCK_EX)
            state_file.seek(0)
            try:
                state = json.load(state_file)
            except (ValueError, OSError):
                state = {}
            if isinstance(state, dict) and state.get('slot') == slot:
                return {'status': 'already_sent'}
            report = (f"# PulseDAV 디스크 용량 경고 - {snapshot['hostname']}\n\n"
                      f"- 점검 시각: {now:%Y-%m-%d %H:%M:%S} KST\n\n"
                      + '\n'.join(snapshot['disk_alerts']) + '\n')
            result = send_telegram_report(settings, report, 'disk_alert.md', snapshot)
            if result['status'] == 'sent':
                state_file.seek(0)
                state_file.truncate()
                json.dump({'slot': slot, 'sent_at': now.isoformat()}, state_file)
                state_file.flush()
            return result
    except OSError as exc:
        print('[pulsedav] 디스크 경고 상태 파일 접근 실패: 앱 디렉터리 쓰기 권한을 확인하세요')
        return {'status': 'failed', 'error': '디스크 경고 상태 저장 실패'}


def send_once(
    settings: dict[str, Any] | None = None,
    settings_path: str | Path | None = None,
    reboot_run: bool = False,
) -> dict[str, Any]:
    settings = settings or load_settings(settings_path)
    errors = validate_settings(settings)
    if errors:
        raise ValueError(" / ".join(errors))

    state = load_state()
    current_boot_marker = boot_marker()
    first_boot = state.get("last_boot_marker") != current_boot_marker
    snapshot = collect_snapshot(settings)
    disk_alert_result = send_disk_alert(settings, snapshot)
    markdown = format_markdown(settings, snapshot, first_boot, reboot_run=reboot_run)

    webdav_config = build_webdav_config(settings)
    host_dirs = build_host_remote_dirs(webdav_config)
    internal_ip = str(snapshot.get('network', {}).get('internal_ip', ''))
    ip_suffix = re.sub(r'[^0-9a-zA-Z]+', '_', internal_ip).strip('_') or 'unknown_ip'
    file_name = f"pulse_{datetime.now(SEOUL).strftime('%Y%m%d_%H%M%S')}_{ip_suffix}.md"
    remote_paths = [posixpath.join(host_dir, file_name).strip("/") for host_dir in host_dirs]
    destination_urls = [compose_webdav_url(webdav_config, remote_path) for remote_path in remote_paths]
    deleted: list[str] = []
    try:
        print_webdav_wait_warning()
        for host_dir, remote_path in zip(host_dirs, remote_paths):
            deleted.extend(upload_remote_file(webdav_config, remote_path, markdown.encode("utf-8")) or [])
            deleted.extend(prune_old_remote_files(webdav_config, host_dir, RETENTION_MONTHS))
    except REQUEST_ERRORS as exc:
        raise WebDAVConnectionError(friendly_webdav_error_message()) from exc

    new_state = {
        "last_boot_marker": current_boot_marker,
        "last_sent_at": datetime.now(SEOUL).isoformat(),
        "last_remote_path": remote_paths[0],
        "last_remote_paths": remote_paths,
        "last_uptime_minutes": snapshot["uptime_minutes"],
    }
    save_state(new_state)

    telegram_result = send_telegram_report(settings, markdown, file_name, snapshot)

    return {
        "telegram": telegram_result,
        "disk_alert": disk_alert_result,
        "remote_path": remote_paths[0],
        "remote_paths": remote_paths,
        "remote_directory": host_dirs[0],
        "remote_directories": host_dirs,
        "destination_url": destination_urls[0],
        "destination_urls": destination_urls,
        "webdav_hostname": webdav_config.hostname,
        "webdav_root": webdav_config.root,
        "webdav_sub": format_webdav_sub(webdav_config.sub),
        "webdav_username": webdav_config.username,
        "file_name": file_name,
        "host_name": hostname(),
        "deleted_paths": deleted,
        "first_boot_message": first_boot,
        "reboot_run": reboot_run,
        "uptime_minutes": snapshot["uptime_minutes"],
        "preview": markdown,
    }


def run_loop(interval_minutes: int | None = None, settings_path: str | Path | None = None) -> None:
    settings = load_settings(settings_path)
    minutes = interval_minutes or int(settings["schedule"].get("interval_minutes", DEFAULT_INTERVAL_MINUTES))
    while True:
        try:
            send_once(settings)
        except Exception as exc:
            print(f"[pulsedav] send failed: {exc}")
        time.sleep(max(1, minutes) * 60)


def quoted_command(command: list[str]) -> str:
    return " ".join(shlex.quote(part) for part in command)


if __name__ == "__main__":
    from sender import main
    raise SystemExit(main())
