"""Interactive OpenSSH sessions, each attached to a private pseudo-terminal."""
import base64
import errno
import fcntl
import ipaddress
import os
import re
import secrets
import shutil
import struct
import subprocess
import sys
import termios
import threading
import time


def command(body, known_hosts):
    address = str(body.get('ip', '')).strip()
    if '%' in address:
        raise ValueError('IPv4 또는 IPv6 주소를 입력하세요.')
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        raise ValueError('IPv4 또는 IPv6 주소를 입력하세요.') from None
    port = body.get('port', 22)
    user = body.get('user')
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('SSH 포트는 1~65535 사이의 숫자여야 합니다.')
    if not isinstance(user, str) or not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,63}', user):
        raise ValueError('SSH 사용자명을 확인하세요.')
    ssh = shutil.which('ssh')
    if not ssh:
        raise ValueError('서버에 OpenSSH 클라이언트를 설치하세요.')
    # Do not inherit host aliases, local keys, agent access or escape commands.
    known_hosts = str(known_hosts).replace('%','%%').replace('"', '\\"')
    return [ssh, '-F', '/dev/null', '-tt', '-e', 'none',
            '-o', f'UserKnownHostsFile="{known_hosts}"',
            '-o', 'StrictHostKeyChecking=ask', '-o', 'PubkeyAuthentication=no',
            '-o', 'IdentityAgent=none', '-o', 'ClearAllForwardings=yes',
            '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=30',
            '-p', str(port), '-l', user, str(ip)]


def dimensions(body):
    rows, cols = body.get('rows', 24), body.get('cols', 80)
    if not all(type(n) is int and 1 <= n <= 1000 for n in (rows, cols)):
        raise ValueError('터미널 크기를 확인하세요.')
    return struct.pack('HHHH', rows, cols, 0, 0)


# Acquire a controlling terminal in a fresh interpreter, outside the WSGI threads.
EXEC_TTY = """
import fcntl, os, sys, termios
fcntl.ioctl(0, termios.TIOCSCTTY, 0)
os.execv(sys.argv[1], sys.argv[1:])
"""


def connection_error(output):
    # Only classify connection diagnostics, never store terminal text.
    if b'ssh: connect to host ' not in output:
        return None
    if b'Connection refused' in output:
        return '대상에서 연결을 거부했습니다. SSH 서비스와 포트 번호를 확인하세요.'
    if any(reason in output for reason in (b'Network is unreachable', b'No route to host',
                                           b'Operation timed out', b'Connection timed out')):
        return '변환 서버에서 SSH 대상에 도달하지 못했습니다. 대상 IP, 네트워크·VPN 연결과 방화벽을 확인하세요.'
    return None


class Session:
    def __init__(self, body, known_hosts):
        args = command(body, known_hosts)
        self.size = dimensions(body)
        self.started = time.time()
        self.last_poll = self.last_input = time.monotonic()
        self.pending = bytearray()
        self.error = None
        self.fd, slave = os.openpty()
        try:
            fcntl.ioctl(slave, termios.TIOCSWINSZ, self.size)
            os.set_blocking(self.fd, False)
            self.proc = subprocess.Popen(
                [sys.executable, '-I', '-c', EXEC_TTY, *args], start_new_session=True,
                stdin=slave, stdout=slave, stderr=slave,
                env={'TERM':'xterm-256color', 'LANG':'en_US.UTF-8', 'PATH':os.defpath})
        except Exception:
            os.close(self.fd)
            raise
        finally:
            os.close(slave)

    def exchange(self, body):
        size = dimensions(body)
        data = body.get('input', '')
        if not isinstance(data, str) or len(data) > 8192 or len(self.pending) > 65536:
            raise ValueError('한 번에 전송할 수 있는 입력량을 초과했습니다.')
        self.last_poll = time.monotonic()
        if data:
            self.last_input = self.last_poll
            self.pending.extend(data.encode())
        output = bytearray()
        closed = False
        try:
            if size != self.size:
                fcntl.ioctl(self.fd, termios.TIOCSWINSZ, size)
                self.size = size
            if self.pending:
                count = os.write(self.fd, self.pending)
                del self.pending[:count]
            while len(output) < 65536:
                chunk = os.read(self.fd, 8192)
                if not chunk:
                    closed = True
                    break
                output.extend(chunk)
        except BlockingIOError:
            pass
        except OSError as error:
            if error.errno != errno.EIO:
                raise
            closed = True
        self.error = connection_error(output) or self.error
        return dict(output=base64.b64encode(output).decode(), closed=closed,
                    error=self.error if closed else None)

    def close(self):
        os.close(self.fd)
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()


class Terminals:
    def __init__(self, known_hosts):
        self.known_hosts = known_hosts
        self.lock = threading.Lock()
        self.sessions = {}
        self.timer = None

    def reap(self):
        with self.lock:
            now = time.monotonic()
            for token, session in list(self.sessions.items()):
                if now - session.last_poll > 90 or now - session.last_input > 900:
                    self.sessions.pop(token).close()
            self.schedule()

    def schedule(self):
        self.timer = None
        if self.sessions:
            self.timer = threading.Timer(10, self.reap)
            self.timer.daemon = True
            self.timer.start()

    def shutdown(self):
        with self.lock:
            if self.timer:
                self.timer.cancel()
            for session in self.sessions.values():
                session.close()
            self.sessions.clear()

    def handle(self, action, body):
        if not isinstance(body, dict):
            raise ValueError('잘못된 SSH 요청입니다.')
        with self.lock:
            if action == 'open':
                if len(self.sessions) >= 4:
                    raise ValueError('SSH 세션은 최대 4개까지 열 수 있습니다.')
                token = secrets.token_urlsafe(32)
                session = self.sessions[token] = Session(body, self.known_hosts)
                if not self.timer:
                    self.schedule()
                return dict(token=token, started=session.started)
            token = body.get('token')
            if not isinstance(token, str) or token not in self.sessions:
                raise ValueError('SSH 세션이 종료되었습니다.')
            if action == 'close':
                self.sessions.pop(token).close()
                return dict(closed=True)
            if action != 'exchange':
                raise ValueError('잘못된 SSH 요청입니다.')
            result = self.sessions[token].exchange(body)
            if result['closed']:
                self.sessions.pop(token).close()
            return result
