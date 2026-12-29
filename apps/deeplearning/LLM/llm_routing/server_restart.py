"""Pull updates while serving, then re-exec run.sh after the HTTP server closes."""
from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
import subprocess
import sys
import threading
from typing import Any, Callable
import uuid


class RestartManager:
    def __init__(self, app_dir: Path, log_dir: Path, instance_id: str):
        self.app_dir = app_dir.resolve()
        self.log_path = (log_dir / 'restart.log').resolve()
        self.instance_id = instance_id
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._ready = False
        self._state = {'phase': 'idle', 'job_id': '', 'error': '', 'output': ''}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {'ok': True, **self._state, 'instance_id': self.instance_id,
                    'log_path': str(self.log_path)}

    def prepare(self) -> tuple[dict[str, Any], bool]:
        with self._lock:
            if self._state['phase'] in {'pulling', 'checking', 'restarting'}:
                return self.status(), False
            self._ready = False
            self._thread = None
            self._state = {'phase': 'pulling', 'job_id': uuid.uuid4().hex,
                           'error': '', 'output': ''}
            return self.status(), True

    def launch(self, shutdown: Callable[[], None]) -> None:
        with self._lock:
            if self._thread is not None:
                return
            self._thread = threading.Thread(target=self._run, args=(shutdown,),
                                            daemon=True, name='routing-restart')
            try:
                self._thread.start()
            except RuntimeError as exc:
                self._state.update(phase='failed', error=str(exc))

    def _set(self, **values: Any) -> None:
        with self._lock:
            self._state.update(values)

    def _log(self, message: str) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now(dt.timezone.utc).isoformat()
        with self.log_path.open('a', encoding='utf-8') as stream:
            stream.write(f'[{stamp}] {message}\n')

    def _command(self, argv: list[str], timeout: int) -> bool:
        self._log(' '.join(argv))
        env = dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='Never')
        result = subprocess.run(argv, cwd=self.app_dir, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors='replace', timeout=timeout, check=False)
        output = result.stdout or ''
        self._log(output)
        with self._lock:
            self._state['output'] = (self._state['output'] + output)[-12000:]
        return result.returncode == 0

    def _run(self, shutdown: Callable[[], None]) -> None:
        try:
            if not self._command(['git', 'pull', '--ff-only'], 120):
                raise RuntimeError('git pull 실패: 현재 서버는 계속 실행합니다.')
            self._set(phase='checking')
            run_script = self.app_dir / 'run.sh'
            if not run_script.is_file():
                raise RuntimeError('run.sh가 없어 재시작하지 않습니다.')
            if not self._command(['bash', '-n', str(run_script)], 15):
                raise RuntimeError('run.sh 문법 검사 실패: 현재 서버는 계속 실행합니다.')
            if not self._command([sys.executable, '-m', 'py_compile', str(self.app_dir / 'server_routing.py')], 30):
                raise RuntimeError('서버 코드 문법 검사 실패: 현재 서버는 계속 실행합니다.')
            if not self._command([sys.executable, str(self.app_dir / 'server_routing.py'), '--check-memory'], 300):
                raise RuntimeError('기억 DB 사전 검사 실패: 현재 서버는 계속 실행합니다.')
            with self._lock:
                self._ready = True
                self._state['phase'] = 'restarting'
            self._log('업데이트 성공. HTTP 서버 종료 후 bash run.sh를 실행합니다.')
            shutdown()
        except Exception as exc:
            with self._lock:
                self._ready = False
                self._state.update(phase='failed', error=str(exc))
            try:
                self._log(f'재시작 실패: {exc}')
            except OSError:
                pass

    @property
    def ready(self) -> bool:
        with self._lock:
            return self._ready

    def exec_run_script(self, host: str, port: int) -> None:
        if not self.ready:
            raise RuntimeError('업데이트가 완료되지 않아 run.sh를 실행하지 않습니다.')
        environment = dict(os.environ, LLM_ROUTING_HOST=host, LLM_ROUTING_PORT=str(port))
        self._log(f'bash run.sh 실행 (host={host}, port={port})')
        os.chdir(self.app_dir)
        try:
            # Keep the existing PID, server.pid, environment and log descriptors.
            os.execvpe('bash', ['bash', str(self.app_dir / 'run.sh')], environment)
        except OSError as exc:
            self._set(phase='failed', error=str(exc))
            self._log(f'bash run.sh 실행 실패: {exc}')
            raise
