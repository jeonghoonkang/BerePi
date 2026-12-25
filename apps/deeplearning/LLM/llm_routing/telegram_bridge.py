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
                 route: Callable[[dict[str, Any]], dict[str, Any]]):
        self.config_path, self.state_path, self.route = config_path, state_path, route
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._bot_token, self._username = '', ''
        self._bot_id = ''
        self._runtime = {'status': 'disabled', 'last_error': '', 'received': 0, 'replied': 0,
                         'rejected': 0, 'last_activity': '', 'bot_username': ''}

    def settings(self) -> dict[str, Any]:
        with self._lock:
            saved = read_json(self.config_path)
            config = {'enabled': False, 'allowed_user_ids': [], 'allowed_chat_ids': [],
                    'target_id': '', 'model': '', 'request_timeout': 180, **saved,
                    'bot_token': str(saved.get('bot_token') or os.getenv('LLM_ROUTING_TELEGRAM_BOT_TOKEN') or '').strip()}
            if not isinstance(config['enabled'], bool):
                raise ValueError('저장된 enabled는 true 또는 false여야 합니다.')
            config['allowed_user_ids'] = parse_ids(config['allowed_user_ids'], positive=True)
            config['allowed_chat_ids'] = parse_ids(config['allowed_chat_ids'], positive=False)
            config['request_timeout'] = int(config['request_timeout'])
            if not 10 <= config['request_timeout'] <= 1800:
                raise ValueError('저장된 요청 제한 시간은 10~1800초여야 합니다.')
            return config

    def safe_error(self, error: BaseException, token: str = '') -> str:
        message = str(error)
        for secret in (token, self._bot_token):
            if secret:
                message = message.replace(secret, '[redacted]')
        return re.sub(r'\b\d+:[A-Za-z0-9_-]{20,}', '[redacted]', message)[:600]

    def status(self) -> dict[str, Any]:
        config = self.settings()
        with self._lock:
            return {key: config[key] for key in ('enabled', 'allowed_user_ids', 'allowed_chat_ids',
                     'target_id', 'model', 'request_timeout')} | {
                'token_configured': bool(config['bot_token']),
                'id_only': not bool(config['allowed_user_ids']),
                'running': bool(self._thread and self._thread.is_alive() and config['enabled']),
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
            config = {'enabled': enabled, 'bot_token': token,
                'allowed_user_ids': parse_ids(payload.get('allowed_user_ids', previous['allowed_user_ids']), positive=True),
                'allowed_chat_ids': parse_ids(payload.get('allowed_chat_ids', previous['allowed_chat_ids']), positive=False),
                'target_id': str(payload.get('target_id', previous['target_id']) or '').strip(),
                'model': str(payload.get('model', previous['model']) or '').strip(),
                'request_timeout': timeout}
            atomic_json(self.config_path, config)
            self._runtime['status'] = 'starting' if enabled else 'disabled'
            self._wake.set()
        return self.status()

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
            self._runtime.update(bot_username=bot.get('username', ''), last_error='')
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
                            self._set_runtime(status='disabled')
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
            self._set_runtime(bot_username=self._username)
        state = self._state(self._bot_id)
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
            # Claim before generation: never replay a memory/delete command after a crash.
            state['offset'] = update['update_id'] + 1
            atomic_json(self.state_path, state)
            reply = self.process_update(config, update)
            if reply:
                state['pending'] = reply
                atomic_json(self.state_path, state)
                self._deliver(config, state)
            break

    def _deliver(self, config: dict[str, Any], state: dict[str, Any]) -> None:
        if not self._active(config):
            return
        pending = state['pending']
        current = self.settings()
        if ((pending.get('authorized_request') and pending.get('user_id') not in current['allowed_user_ids'])
                or (current['allowed_chat_ids'] and str(pending['chat_id']) not in current['allowed_chat_ids'])):
            state['pending'] = None
            atomic_json(self.state_path, state)
            return
        payload = {'chat_id': pending['chat_id'], 'text': pending['parts'][pending['next']],
                   'link_preview_options': {'is_disabled': True}}
        if pending.get('thread_id'):
            payload['message_thread_id'] = pending['thread_id']
        if pending.get('reply_to'):
            payload['reply_parameters'] = {'message_id': pending['reply_to'], 'allow_sending_without_reply': True}
        try:
            self.api(config['bot_token'], 'sendMessage', payload)
        except TelegramAPIError as exc:
            if exc.code not in {400, 403}:
                raise
            # A blocked bot / deleted chat must not stall every other conversation.
            state['pending'] = None
            atomic_json(self.state_path, state)
            self._set_runtime(status='error', last_error=self.safe_error(exc, config['bot_token']))
            return
        pending['next'] += 1
        if pending['next'] >= len(pending['parts']):
            state['pending'] = None
        atomic_json(self.state_path, state)
        with self._lock:
            self._runtime['replied'] += 1
            self._runtime.update(status='polling', last_error='')

    def process_update(self, config: dict[str, Any], update: dict[str, Any]) -> dict[str, Any] | None:
        message = update.get('message') or {}
        user, chat = message.get('from') or {}, message.get('chat') or {}
        if not user.get('id') or not chat.get('id') or user.get('is_bot'):
            return None
        user_id, chat_id = str(user['id']), str(chat['id'])
        if config['allowed_chat_ids'] and chat_id not in config['allowed_chat_ids']:
            return None
        text = str(message.get('text') or '').strip()
        if not text:
            return None
        if text.startswith('/') and '@' in text.split()[0]:
            command_name, addressed_to = text.split()[0].split('@', 1)
            if addressed_to.lower() != self._username.lower():
                return None
            text = command_name + text[len(text.split()[0]):]
            addressed_command = True
        else:
            addressed_command = False
        if chat.get('type') != 'private':
            mention = f'@{self._username}'
            if self._username and text.lower().startswith(mention.lower() + ' '):
                text = text[len(mention):].strip()
            elif addressed_command:
                pass
            elif str((message.get('reply_to_message') or {}).get('from', {}).get('id', '')) != self._bot_id:
                return None
        command, _, argument = text.partition(' ')
        command = command.lower()
        owner = f"telegram:{self._bot_id}:{user_id}:{chat_id}:{message.get('message_thread_id', 0)}"
        if command in {'/id', '/start', '/help'}:
            response = (f'Telegram 사용자 ID: {user_id}\n채팅 ID: {chat_id}\n기억 ID: {owner}\n\n'
                        '관리자의 텔레그램 탭에서 허용 사용자 ID를 등록하면 질문에 답합니다.\n'
                        '질문을 입력하거나 /ask 질문을 보내세요.\n'
                        '기억해 내용 · 기억내용 · 기억킬 내용\n삭제는 표시된 확인 명령을 다시 입력해야 실행됩니다.')
        elif user_id not in config['allowed_user_ids']:
            with self._lock:
                self._runtime['rejected'] += 1
            return None
        else:
            if command == '/ask':
                text = argument.strip()
            elif command.startswith('/'):
                return {'chat_id': chat['id'], 'thread_id': message.get('message_thread_id'),
                        'parts': ['/ask 질문 또는 일반 텍스트를 보내세요. 사용법: /help'], 'next': 0}
            if not text:
                return None
            self._set_runtime(status='generating', last_activity=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
            with self._lock:
                self._runtime['received'] += 1
            payload = {'prompt': text, 'user_id': owner, 'client_id': owner,
                       'timeout': config['request_timeout']}
            if config['target_id']:
                payload['target_id'] = config['target_id']
            if config['model']:
                payload['model'] = config['model']
            try:
                result = self.route(payload)
                response = str(result.get('response') or '응답 내용이 없습니다.')
            except Exception as exc:
                response = 'LLM 요청을 처리하지 못했습니다: ' + self.safe_error(exc, config['bot_token'])
                self._set_runtime(last_error=self.safe_error(exc, config['bot_token']))
        return {'chat_id': chat['id'], 'thread_id': message.get('message_thread_id'),
                'reply_to': message.get('message_id'), 'user_id': user_id,
                'authorized_request': command not in {'/id', '/start', '/help'},
                'parts': split_reply(response), 'next': 0}
