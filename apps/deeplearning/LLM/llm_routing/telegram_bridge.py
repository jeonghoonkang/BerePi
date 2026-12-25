"""Optional Telegram long polling bridge to the existing in-process LLM router."""
from __future__ import annotations

import fcntl
import json
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable
from telegram_history import TelegramHistory


class TelegramAPIError(RuntimeError):
    def __init__(self, message: str, retry_after: int = 0, code: int = 0):
        super().__init__(message)
        self.retry_after = retry_after
        self.code = code


def atomic_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.telegram-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError('Telegram 설정/상태 파일은 JSON 객체여야 합니다.')
    return value


def parse_ids(value: Any, *, positive: bool) -> list[str]:
    values = re.split(r'[\s,;]+', value.strip()) if isinstance(value, str) else value
    if not isinstance(values, list):
        raise ValueError('Telegram ID는 숫자를 쉼표나 줄바꿈으로 구분하세요.')
    result = []
    for item in values:
        if str(item).strip() == '':
            continue
        if not re.fullmatch(r'-?\d+', str(item)):
            raise ValueError('Telegram ID는 숫자여야 합니다.')
        number = int(item)
        if number == 0 or (positive and number < 0):
            raise ValueError('허용 사용자 ID는 양수, 채팅 ID는 0이 아닌 숫자여야 합니다.')
        normalized = str(number)
        if normalized not in result:
            result.append(normalized)
    return result


def user_notes(value: Any, allowed_ids: list[str]) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ValueError('허용 사용자 메모는 ID별 JSON 객체여야 합니다.')
    notes = {user_id: '' for user_id in allowed_ids}
    for key, note in value.items():
        normalized = parse_ids([str(key)], positive=True)
        if len(normalized) != 1:
            raise ValueError('메모의 사용자 ID가 올바르지 않습니다.')
        if not isinstance(note, str) or len(note) > 1000:
            raise ValueError('사용자 메모는 최대 1,000자의 텍스트여야 합니다.')
        if normalized[0] in notes:
            notes[normalized[0]] = note.strip()
    return notes


def split_reply(text: str, limit: int = 3800) -> list[str]:
    # Count UTF-16 code units as a conservative limit, including astral emoji.
    result, current, used = [], [], 0
    for char in text or '응답 내용이 없습니다.':
        width = 2 if ord(char) > 0xffff else 1
        if used + width > limit:
            result.append(''.join(current))
            current, used = [], 0
        current.append(char)
        used += width
    if current:
        result.append(''.join(current))
    return result


class TelegramBridge:
    def __init__(self, config_path: Path, state_path: Path,
                 route: Callable[[dict[str, Any]], dict[str, Any]], *,
                 history_path: Path | None = None, identity: Callable[[], dict[str, Any]] | None = None):
        self.config_path, self.state_path, self.route = config_path, state_path, route
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._bot_token, self._username = '', ''
        self._bot_id = ''
        self._bot_name = ''
        self.history = TelegramHistory(history_path or state_path.with_name(state_path.stem + '.messages.json'), atomic_json)
        self._identity = identity or (lambda: {'ip': os.getenv('LLM_ROUTING_TELEGRAM_REPLY_IP') or '확인 불가', 'port': 0})
        self._identity_cache: dict[str, Any] = {}
        self._identity_checked = 0.0
        self._history_reconciled_bot = ''
        self._runtime = {'status': 'disabled', 'last_error': '', 'received': 0, 'replied': 0,
                         'rejected': 0, 'last_activity': '', 'bot_username': ''}

    def settings(self) -> dict[str, Any]:
        with self._lock:
            saved = read_json(self.config_path)
            config = {'enabled': False, 'allowed_user_ids': [], 'allowed_user_notes': {},
                    'allowed_users_version': 0, 'allowed_chat_ids': [],
                    'target_id': '', 'model': '', 'request_timeout': 180, **saved,
                    'bot_token': str(saved.get('bot_token') or os.getenv('LLM_ROUTING_TELEGRAM_BOT_TOKEN') or '').strip()}
            if not isinstance(config['enabled'], bool):
                raise ValueError('저장된 enabled는 true 또는 false여야 합니다.')
            config['allowed_user_ids'] = parse_ids(config['allowed_user_ids'], positive=True)
            config['allowed_user_notes'] = user_notes(config['allowed_user_notes'], config['allowed_user_ids'])
            config['allowed_users_version'] = int(config['allowed_users_version'])
            if config['allowed_users_version'] < 0:
                raise ValueError('사용자 목록 버전이 올바르지 않습니다.')
            config['allowed_chat_ids'] = parse_ids(config['allowed_chat_ids'], positive=False)
            config['request_timeout'] = int(config['request_timeout'])
            if not 10 <= config['request_timeout'] <= 1800:
                raise ValueError('저장된 요청 제한 시간은 10~1800초여야 합니다.')
            return config

    def redact(self, message: str, token: str = '') -> str:
        for secret in (token, self._bot_token):
            if secret:
                message = message.replace(secret, '[redacted]')
        return re.sub(r'\b\d+:[A-Za-z0-9_-]{20,}', '[redacted]', message)

    def safe_error(self, error: BaseException, token: str = '') -> str:
        return self.redact(str(error) or type(error).__name__, token)[:600]

    def router_identity(self) -> dict[str, Any]:
        with self._lock:
            if not self._identity_cache or time.monotonic() - self._identity_checked > 60:
                try:
                    self._identity_cache = self._identity()
                except OSError:
                    self._identity_cache = {'ip': '확인 불가', 'port': 0}
                self._identity_checked = time.monotonic()
            return dict(self._identity_cache)

    def status(self) -> dict[str, Any]:
        config = self.settings()
        identity = self.router_identity()
        with self._lock:
            return {key: config[key] for key in ('enabled', 'allowed_user_ids', 'allowed_chat_ids',
                     'target_id', 'model', 'request_timeout')} | {
                'token_configured': bool(config['bot_token']),
                'id_only': not bool(config['allowed_user_ids']),
                'running': bool(self._thread and self._thread.is_alive() and config['enabled']),
                'router_ip': identity.get('ip', '확인 불가'), 'router_port': identity.get('port', 0),
                'history_revision': self.history.revision,
                'allowed_users': [{'user_id': user_id, 'note': self.redact(config['allowed_user_notes'][user_id], config['bot_token'])}
                                  for user_id in config['allowed_user_ids']],
                'allowed_users_version': str(config['allowed_users_version']),
                **self._runtime,
            }

    def save(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            previous = self.settings()
            enabled = payload.get('enabled', previous['enabled'])
            if not isinstance(enabled, bool):
                raise ValueError('enabled는 true 또는 false여야 합니다.')
            token = str(payload.get('bot_token') or '').strip() or previous['bot_token']
            if token and not re.fullmatch(r'\d+:[A-Za-z0-9_-]{20,}', token):
                raise ValueError('BotFather가 발급한 봇 토큰을 입력하세요.')
            if enabled and not token:
                raise ValueError('시작하려면 봇 토큰을 먼저 저장하세요.')
            timeout = int(payload.get('request_timeout', previous['request_timeout']))
            if not 10 <= timeout <= 1800:
                raise ValueError('요청 제한 시간은 10~1800초로 입력하세요.')
            ids = parse_ids(payload.get('allowed_user_ids', previous['allowed_user_ids']), positive=True)
            notes = user_notes(payload.get('allowed_user_notes', previous['allowed_user_notes']), ids)
            changed = ids != previous['allowed_user_ids'] or notes != previous['allowed_user_notes']
            config = {'enabled': enabled, 'bot_token': token,
                'allowed_user_ids': ids, 'allowed_user_notes': notes,
                'allowed_users_version': previous['allowed_users_version'] + int(changed),
                'allowed_chat_ids': parse_ids(payload.get('allowed_chat_ids', previous['allowed_chat_ids']), positive=False),
                'target_id': str(payload.get('target_id', previous['target_id']) or '').strip(),
                'model': str(payload.get('model', previous['model']) or '').strip(),
                'request_timeout': timeout}
            atomic_json(self.config_path, config)
            self._runtime['status'] = 'starting' if enabled else 'disabled'
            self._wake.set()
        return self.status()

    def users(self) -> dict[str, Any]:
        config = self.settings()
        return {'ok': True, 'version': str(config['allowed_users_version']),
                'users': [{'user_id': user_id, 'note': self.redact(config['allowed_user_notes'][user_id], config['bot_token'])}
                          for user_id in config['allowed_user_ids']]}

    def manage_user(self, payload: dict[str, Any]) -> dict[str, Any]:
        ids = parse_ids([str(payload.get('user_id') or '').strip()], positive=True)
        if len(ids) != 1:
            raise ValueError('추가·수정·삭제할 사용자 ID 하나를 입력하세요.')
        user_id = ids[0]
        action = str(payload.get('action') or '')
        if action not in {'add', 'update', 'delete'}:
            raise ValueError('사용자 작업은 add, update, delete 중 하나여야 합니다.')
        note = payload.get('note', '')
        if action != 'delete' and (not isinstance(note, str) or len(note) > 1000):
            raise ValueError('사용자 메모는 최대 1,000자의 텍스트여야 합니다.')
        with self._lock:
            config = self.settings()
            exists = user_id in config['allowed_user_ids']
            if action == 'add':
                if exists:
                    raise ValueError('이미 등록된 사용자 ID입니다. 메모 수정 기능을 사용하세요.')
                config['allowed_user_ids'].append(user_id)
                config['allowed_user_notes'][user_id] = note.strip()
            else:
                if not exists:
                    raise ValueError('등록된 사용자 ID를 찾을 수 없습니다.')
                if action == 'update':
                    config['allowed_user_notes'][user_id] = note.strip()
                else:
                    config['allowed_user_ids'].remove(user_id)
                    config['allowed_user_notes'].pop(user_id, None)
            config['allowed_users_version'] += 1
            # Editing a user's memo must not copy an environment-only token to disk.
            saved = read_json(self.config_path)
            if 'bot_token' in saved:
                config['bot_token'] = saved['bot_token']
            else:
                config.pop('bot_token', None)
            atomic_json(self.config_path, config)
            self._wake.set()
            message = {'add': '허용 사용자를 추가했습니다.', 'update': '사용자 메모를 수정했습니다.',
                       'delete': '사용자 ID의 허용과 메모를 삭제했습니다.'}[action]
            return {**self.users(), 'message': message}

    def api(self, token: str, method: str, payload: dict[str, Any] | None = None, timeout: int = 15) -> Any:
        if not re.fullmatch(r'\d+:[A-Za-z0-9_-]{20,}', token):
            raise ValueError('저장된 Telegram 봇 토큰이 없습니다.')
        request = urllib.request.Request(f'https://api.telegram.org/bot{token}/{method}',
            data=json.dumps(payload or {}).encode('utf-8'), headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read(2 * 1024 * 1024 + 1)
                if len(body) > 2 * 1024 * 1024:
                    raise TelegramAPIError('Telegram 응답 크기 한도를 초과했습니다.')
                data = json.loads(body)
        except urllib.error.HTTPError as exc:
            try:
                data = json.loads(exc.read(8192))
            except (ValueError, OSError):
                data = {'description': f'HTTP {exc.code}'}
            description = self.safe_error(RuntimeError(data.get('description') or f'HTTP {exc.code}'), token)
            raise TelegramAPIError(f'Telegram API: {description}', int(data.get('parameters', {}).get('retry_after') or 0), exc.code) from None
        except (OSError, ValueError) as exc:
            raise TelegramAPIError(self.safe_error(exc, token)) from None
        if not data.get('ok'):
            raise TelegramAPIError(self.safe_error(RuntimeError(data.get('description') or 'Telegram 요청 실패'), token),
                                   int(data.get('parameters', {}).get('retry_after') or 0), int(data.get('error_code') or 0))
        return data.get('result')

    def test_connection(self) -> dict[str, Any]:
        config = self.settings()
        bot = self.api(config['bot_token'], 'getMe')
        webhook = self.api(config['bot_token'], 'getWebhookInfo')
        with self._lock:
            self._runtime.update(bot_username=bot.get('username', ''), bot_name=bot.get('first_name', ''), last_error='')
        return {'ok': True, 'bot_username': bot.get('username', ''), 'bot_id': bot.get('id'),
                'webhook_configured': bool(webhook.get('url')),
                'message': '연결 성공. 기존 webhook을 해제한 뒤 시작하세요.' if webhook.get('url') else '연결 성공'}

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, daemon=True, name='routing-telegram')
            self._thread.start()

    def start_on_server_start(self) -> None:
        """Enable reception on each server boot without copying environment secrets."""
        try:
            with self._lock:
                config = self.settings()
                enabled = bool(config['bot_token'])
                if config['enabled'] != enabled:
                    saved = read_json(self.config_path)
                    saved['enabled'] = enabled
                    atomic_json(self.config_path, saved)
                self._runtime.update(status='starting' if enabled else 'waiting_token', last_error='')
        except (TypeError, ValueError, OSError) as exc:
            self._set_runtime(status='error', last_error=self.safe_error(exc))
        self.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=1)

    def _set_runtime(self, **values: Any) -> None:
        with self._lock:
            self._runtime.update(values)

    def _run(self) -> None:
        try:
            self._run_with_lease()
        except Exception as exc:
            self._set_runtime(status='error', last_error=self.safe_error(exc))

    def _run_with_lease(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        with self.state_path.with_name(self.state_path.name + '.poll.lock').open('a+b') as lease:
            try:
                fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                self._set_runtime(status='error', last_error='다른 라우터 프로세스가 Telegram 수신을 실행 중입니다.')
                return
            try:
                while not self._stop.is_set():
                    self._wake.clear()
                    delay = 1
                    try:
                        config = self.settings()
                        if not config['enabled']:
                            self._set_runtime(status='disabled' if config['bot_token'] else 'waiting_token')
                            delay = 5
                        else:
                            self.poll_once(config)
                    except Exception as exc:
                        self._set_runtime(status='error', last_error=self.safe_error(exc))
                        delay = min(60, max(5, getattr(exc, 'retry_after', 0)))
                    self._wake.wait(delay)
            finally:
                fcntl.flock(lease.fileno(), fcntl.LOCK_UN)

    def _active(self, config: dict[str, Any]) -> bool:
        current = self.settings()
        return not self._stop.is_set() and current['enabled'] and current['bot_token'] == config['bot_token']

    def _state(self, bot_id: str) -> dict[str, Any]:
        state = read_json(self.state_path)
        if state.get('bot_id') != bot_id:
            return {'bot_id': bot_id, 'offset': 0, 'pending': None}
        return state

    def poll_once(self, config: dict[str, Any] | None = None) -> None:
        config = config or self.settings()
        if not config['enabled']:
            return
        token = config['bot_token']
        if self._bot_token != token:
            bot = self.api(token, 'getMe')
            self._bot_token, self._bot_id, self._username = token, str(bot['id']), bot.get('username', '')
            self._bot_name = bot.get('first_name') or self._username
            self._set_runtime(bot_username=self._username, bot_name=self._bot_name)
        state = self._state(self._bot_id)
        if self._history_reconciled_bot != self._bot_id:
            self.history.interrupt_unfinished(self._bot_id, (state.get('pending') or {}).get('history_id', ''))
            self._history_reconciled_bot = self._bot_id
        if state.get('pending'):
            self._deliver(config, state)
            return
        self._set_runtime(status='polling')
        updates = self.api(token, 'getUpdates', {'offset': state['offset'], 'limit': 1,
                           'timeout': 10, 'allowed_updates': ['message']}, timeout=20)
        for update in sorted(updates, key=lambda item: item['update_id']):
            if update['update_id'] < state['offset']:
                continue
            if not self._active(config):
                return
            current = self.settings()
            if not current['enabled'] or current['bot_token'] != config['bot_token']:
                return
            # Claim before generation: never replay a memory/delete command after a crash.
            state['offset'] = update['update_id'] + 1
            atomic_json(self.state_path, state)
            reply = self.process_update(current, update)
            if reply:
                state['pending'] = reply
                atomic_json(self.state_path, state)
                self._deliver(current, state)
            break

    def _deliver(self, config: dict[str, Any], state: dict[str, Any]) -> None:
        if not self._active(config):
            return
        pending = state['pending']
        current = self.settings()
        if ((pending.get('authorized_request') and pending.get('user_id') not in current['allowed_user_ids'])
                or (current['allowed_chat_ids'] and str(pending['chat_id']) not in current['allowed_chat_ids'])):
            self._update_message(pending.get('history_id', ''), status='rejected', delivery_status='cancelled',
                                 delivery_error='허용 목록이 변경되어 전송하지 않았습니다.')
            state['pending'] = None
            atomic_json(self.state_path, state)
            return
        if not pending.get('formatted'):
            pending['parts'] = self._reply_parts(''.join(pending['parts'][pending['next']:]))
            pending['next'] = 0
            pending['formatted'] = True
            atomic_json(self.state_path, state)
        payload = {'chat_id': pending['chat_id'], 'text': pending['parts'][pending['next']],
                   'link_preview_options': {'is_disabled': True}}
        if pending.get('thread_id'):
            payload['message_thread_id'] = pending['thread_id']
        if pending.get('reply_to'):
            payload['reply_parameters'] = {'message_id': pending['reply_to'], 'allow_sending_without_reply': True}
        try:
            self.api(config['bot_token'], 'sendMessage', payload)
        except TelegramAPIError as exc:
            error = self.safe_error(exc, config['bot_token'])
            self._update_message(pending.get('history_id', ''), delivery_status='retrying' if exc.code not in {400, 403} else 'failed',
                                 delivery_error=error)
            self._set_runtime(last_error=error)
            if exc.code not in {400, 403}:
                raise
            # A blocked bot / deleted chat must not stall every other conversation.
            state['pending'] = None
            atomic_json(self.state_path, state)
            self._set_runtime(status='error', last_error=self.safe_error(exc, config['bot_token']))
            return
        pending['next'] += 1
        complete = pending['next'] >= len(pending['parts'])
        self._update_message(pending.get('history_id', ''),
                             status=pending.get('final_status', 'error' if pending.get('error') else 'replied') if (complete or pending.get('error')) else 'replying',
                             delivery_status='sent' if complete else 'partial', delivery_error='')
        if pending['next'] >= len(pending['parts']):
            state['pending'] = None
        atomic_json(self.state_path, state)
        with self._lock:
            self._runtime['replied'] += 1
            self._runtime.update(status='polling', last_error=pending.get('error', ''))

    def _update_message(self, history_id: str, **fields: Any) -> None:
        fields = {key: (self.redact(value) if key == 'response' else self.redact(value)[:8000]) if isinstance(value, str) else value
                  for key, value in fields.items()}
        self.history.update(history_id, **fields)

    def _record_message(self, update: dict[str, Any]) -> str:
        message = update.get('message') or {}
        user, chat = message.get('from') or {}, message.get('chat') or {}
        if not user.get('id') or not chat.get('id'):
            return ''
        history_id = f"{self._bot_id}:{update['update_id']}"
        attachments = [key for key in ('photo', 'document', 'audio', 'voice', 'video', 'sticker') if message.get(key)]
        text = str(message.get('text') or message.get('caption') or
                   ('[첨부: ' + ', '.join(attachments) + ']' if attachments else '[텍스트 없음]'))
        self.history.record({
            'id': history_id, 'update_id': update['update_id'], 'message_id': message.get('message_id'),
            'received_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'user_id': str(user['id']), 'user_name': self.redact(str(user.get('username') or
                ' '.join(str(user.get(key) or '') for key in ('first_name', 'last_name')).strip() or user['id']))[:200],
            'chat_id': str(chat['id']), 'chat_title': self.redact(str(chat.get('title') or chat.get('type') or ''))[:200],
            'thread_id': message.get('message_thread_id', 0), 'bot_username': self._username,
            'bot_name': self.redact(self._bot_name), 'text': self.redact(text)[:8000],
            'text_truncated': len(text) > 8000, 'status': 'received', 'response': '', 'error': '',
            'delivery_status': '', 'delivery_error': '',
        })
        return history_id

    def _reply_parts(self, response: str, metadata: dict[str, Any] | None = None) -> list[str]:
        metadata = metadata or {}
        identity = self.router_identity()
        def address(host: str, port: Any) -> str:
            host = str(host)[:200]
            if ':' in host and not host.startswith('['):
                host = '[' + host + ']'
            return f'{host}:{port}' if port else host
        router = address(str(identity.get('ip') or '확인 불가'), identity.get('port'))
        username = self._username or self._runtime.get('bot_username') or ''
        name = self._bot_name or self._runtime.get('bot_name') or ''
        bot = (f'{name[:100]} (@{username})' if name and name != username else f'@{username}') if username else (name[:100] or '이름 확인 전')
        lines = [f'라우터 IP: {router}', f'봇: {bot}']
        if metadata.get('target_host'):
            lines.append('LLM 주소: ' + address(metadata['target_host'], metadata.get('target_port')))
        header = self.redact('\n'.join(lines))
        budget = 3800 - len(header.encode('utf-16-le')) // 2 - 40
        chunks = split_reply(self.redact(response), max(128, budget))
        return [header + (f' [{i}/{len(chunks)}]' if len(chunks) > 1 else '') + '\n\n' + chunk
                for i, chunk in enumerate(chunks, 1)]

    def _pending_reply(self, message: dict[str, Any], history_id: str, response: str, *,
                       error: str = '', authorized_request: bool = True,
                       metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        identity = self.router_identity()
        metadata = metadata or {}
        self._update_message(history_id, response=response, response_truncated=False,
            status='error' if error else 'reply_pending', error=error, delivery_status='pending',
            router_ip=identity.get('ip', ''), router_port=identity.get('port', 0),
            target_host=metadata.get('target_host', ''), target_port=metadata.get('target_port', 0),
            model=metadata.get('model', ''))
        return {'chat_id': message['chat']['id'], 'thread_id': message.get('message_thread_id'),
                'reply_to': message.get('message_id'), 'user_id': str(message['from']['id']),
                'authorized_request': authorized_request, 'history_id': history_id, 'error': self.redact(error),
                'final_status': 'error' if error else 'replied',
                'formatted': True, 'parts': self._reply_parts(response, metadata), 'next': 0}

    def process_update(self, config: dict[str, Any], update: dict[str, Any]) -> dict[str, Any] | None:
        message = update.get('message') or {}
        user, chat = message.get('from') or {}, message.get('chat') or {}
        history_id = self._record_message(update)
        if not user.get('id') or not chat.get('id') or user.get('is_bot'):
            self._update_message(history_id, status='ignored', error='봇 또는 발신자 정보 없는 메시지')
            return None
        user_id, chat_id = str(user['id']), str(chat['id'])
        if config['allowed_chat_ids'] and chat_id not in config['allowed_chat_ids']:
            self._update_message(history_id, status='rejected', error='허용되지 않은 채팅입니다.')
            with self._lock:
                self._runtime['rejected'] += 1
            return None
        text = str(message.get('text') or message.get('caption') or '').strip()
        if text.startswith('/') and '@' in text.split()[0]:
            command_name, addressed_to = text.split()[0].split('@', 1)
            if addressed_to.lstrip('@').lower() != self._username.lower():
                self._update_message(history_id, status='ignored', error='다른 봇에 보낸 명령입니다.')
                return None
            text = command_name + text[len(text.split()[0]):]
            addressed_command = True
        else:
            addressed_command = False
        if chat.get('type') != 'private':
            mention = re.match(r'^@+' + re.escape(self._username) + r'(?=\s|$)', text, re.I) if self._username else None
            if mention:
                text = text[mention.end():].strip()
            elif addressed_command:
                pass
            elif str((message.get('reply_to_message') or {}).get('from', {}).get('id', '')) != self._bot_id:
                self._update_message(history_id, status='ignored', error='그룹에서 봇 멘션 또는 답장으로 요청하세요.')
                return None
        parts = text.split(maxsplit=1)
        command = parts[0].lower() if parts else ''
        argument = parts[1] if len(parts) > 1 else ''
        owner = f"telegram:{self._bot_id}:{user_id}:{chat_id}:{message.get('message_thread_id', 0)}"
        if command in {'/id', '/start', '/help'}:
            response = (f'Telegram 사용자 ID: {user_id}\n채팅 ID: {chat_id}\n기억 ID: {owner}\n\n'
                        '관리자의 텔레그램 탭에서 허용 사용자 ID를 등록하면 질문에 답합니다.\n'
                        '테스트: /ask 다른 내용 없이 ok만 회신해 주세요\n'
                        '질문을 입력하거나 /ask 질문을 보내세요.\n'
                        '기억해 내용 · 기억내용 · 기억킬 내용\n삭제는 표시된 확인 명령을 다시 입력해야 실행됩니다.')
            return self._pending_reply(message, history_id, response, authorized_request=False)
        if user_id not in config['allowed_user_ids']:
            with self._lock:
                self._runtime['rejected'] += 1
            error = f'허용되지 않은 사용자입니다. 사용자 ID {user_id}를 웹 텔레그램 탭의 허용 목록에 등록하세요.'
            pending = self._pending_reply(message, history_id, '요청 오류: ' + error,
                                          error=error, authorized_request=False)
            self._update_message(history_id, status='rejected')
            pending['final_status'] = 'rejected'
            return pending
        if not message.get('text'):
            error = '현재 텍스트 메시지를 지원합니다. 첨부 대신 질문을 텍스트로 보내세요.'
            return self._pending_reply(message, history_id, '입력 오류: ' + error, error=error)
        if command == '/ask':
            text = argument.strip()
        elif command.startswith('/'):
            error = '알 수 없는 명령입니다. /ask 질문 또는 일반 텍스트를 보내세요. 사용법: /help'
            return self._pending_reply(message, history_id, '입력 오류: ' + error, error=error)
        if not text:
            error = '/ask 뒤에 질문 내용을 입력하세요.'
            return self._pending_reply(message, history_id, '입력 오류: ' + error, error=error)
        self._set_runtime(status='generating', last_activity=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
        self._update_message(history_id, status='processing')
        with self._lock:
            self._runtime['received'] += 1
        payload = {'prompt': text, 'user_id': owner, 'client_id': owner, 'timeout': config['request_timeout']}
        if config['target_id']:
            payload['target_id'] = config['target_id']
        if config['model']:
            payload['model'] = config['model']
        metadata: dict[str, Any] = {}
        error = ''
        try:
            result = self.route(payload)
            if not isinstance(result, dict):
                raise RuntimeError('LLM 응답 형식이 올바르지 않습니다.')
            metadata = result
            if result.get('ok') is False or (result.get('error') and not result.get('response')):
                raise RuntimeError(str(result.get('error') or 'LLM 요청 실패'))
            response = str(result.get('response') or '')
            if not response.strip():
                raise RuntimeError('LLM이 빈 응답을 반환했습니다.')
        except Exception as exc:
            error = self.safe_error(exc, config['bot_token'])
            response = 'LLM 요청을 처리하지 못했습니다: ' + error
            target = getattr(exc, 'target', None)
            if target is not None:
                metadata = {'target_host': target.host, 'target_port': target.port, 'model': target.model}
            self._set_runtime(last_error=error)
        return self._pending_reply(message, history_id, response, error=error, metadata=metadata)
