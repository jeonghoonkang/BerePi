"""Password verifiers for the router's local administrator and inbound relay."""
import base64
import hashlib
import json
import os
import secrets
import tempfile
from pathlib import Path

PREFIX = "pbkdf2-sha256$"
ITERATIONS = 600000


def encode(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS)
    return f"{PREFIX}{ITERATIONS}${salt}${digest.hex()}"


def matches(password, stored):
    if not isinstance(password, str) or not password:
        return False
    if not stored.startswith(PREFIX):
        return secrets.compare_digest(password.encode(), stored.encode())
    try:
        _, rounds, salt, expected = stored.split("$")
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(rounds))
        return secrets.compare_digest(digest, bytes.fromhex(expected))
    except (ValueError, OverflowError):
        return False


def save(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".credentials-")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read_relay(path):
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (ValueError, OSError):
        return {}  # Damaged settings must not enable legacy authentication.
    return record if isinstance(record, dict) else {}


def accepts(record, authorization):
    if not record or not authorization.lower().startswith("basic "):
        return False
    try:
        pair = base64.b64decode(authorization[6:], validate=True).decode()
    except (ValueError, UnicodeError):
        return False
    login, _, password = pair.partition(":")
    verifier = record.get("verifier")
    return bool(login and login == record.get("login") and isinstance(verifier, str)
                and verifier.startswith(PREFIX) and matches(password, verifier))
