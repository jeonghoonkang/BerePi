"""Recent web receipts plus rotated UTF-8 TXT archives with a total disk budget."""
from __future__ import annotations

import copy
import datetime as dt
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any

MAX_ITEMS = 300
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 300 * 1024 * 1024
MAX_BYTES = MAX_ARCHIVE_BYTES
PAGE_SIZE = 25


class TelegramHistory:
    def __init__(self, path: Path, writer, *, max_items: int = MAX_ITEMS,
                 max_archive_bytes: int = MAX_ARCHIVE_BYTES, max_total_bytes: int = MAX_TOTAL_BYTES):
        self.path, self.writer = Path(path).resolve(), writer
        self.archive_dir = self.path.with_name(self.path.stem + '_archive')
        self.max_items, self.max_archive_bytes, self.max_total_bytes = max_items, max_archive_bytes, max_total_bytes
        if max_items < 1 or max_archive_bytes < 256 or max_total_bytes < 1024:
            raise ValueError('Telegram 내역 보관 한도가 너무 작습니다.')
        self._last_expiry_check = 0.0
        self._lock = threading.RLock()
        self._archive_pattern = re.compile(re.escape(self.path.stem) + r'\.(\d{6,})\.txt')

    @contextmanager
    def _guard(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            fd = os.open(self.path.with_name(self.path.name + '.lock'), os.O_RDWR | os.O_CREAT, 0o600)
            with os.fdopen(fd, 'a+b') as lock:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    def _archive_files(self) -> list[Path]:
        if not self.archive_dir.exists():
            return []
        return sorted((path for path in self.archive_dir.iterdir() if self._archive_pattern.fullmatch(path.name)),
                      key=lambda path: int(self._archive_pattern.fullmatch(path.name)[1]))

    def _recover(self, data: dict[str, Any]) -> None:
        committed = {entry['name']: entry['bytes'] for entry in data['archives']}
        for name, size in committed.items():
            if not self._archive_pattern.fullmatch(name) or not 0 <= size <= self.max_archive_bytes:
                raise ValueError('TXT 보관 목록이 올바르지 않습니다.')
            path = self.archive_dir / name
            if not path.exists() or path.stat().st_size < size:
                raise ValueError(f'TXT 보관 파일이 없거나 손상되었습니다: {name}')
            if path.stat().st_size > size:
                with path.open('r+b') as stream:
                    stream.truncate(size)
                    stream.flush()
                    os.fsync(stream.fileno())
        # The active JSON is the commit index: remove uncommitted/retired files only.
        for path in self._archive_files():
            if path.name not in committed:
                path.unlink()

    def _load(self) -> dict[str, Any]:
        if self.path.exists():
            saved = json.loads(self.path.read_text(encoding='utf-8'))
        else:
            if self._archive_files():
                raise ValueError('내역 JSON이 없지만 보관 TXT가 있습니다. JSON과 보관 폴더를 함께 복원하세요.')
            saved = {'items': []}
        if not isinstance(saved, dict) or not isinstance(saved.get('items'), list):
            raise ValueError('Telegram 내역 JSON 형식이 올바르지 않습니다.')
        data = {'items': saved['items'], 'archives': saved.get('archives', []),
                'next_archive': saved.get('next_archive', 1),
                'pruned_files': saved.get('pruned_files', 0), 'pruned_bytes': saved.get('pruned_bytes', 0)}
        self._recover(data)
        if (len(data['items']) > self.max_items or
                self._size(data) + sum(entry['bytes'] for entry in data['archives']) > self.max_total_bytes):
            self._commit(data, data['items'])
        return data

    @staticmethod
    def _size(data: dict[str, Any]) -> int:
        return len(json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8'))

    def _append_event(self, data: dict[str, Any], event: str, item: dict[str, Any]) -> None:
        envelope = {'event': event, 'archived_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'item': item}
        content = (json.dumps(envelope, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
        offset = 0
        while offset < len(content):
            entry = data['archives'][-1] if data['archives'] else None
            space = self.max_archive_bytes - entry['bytes'] if entry else 0
            end = min(len(content), offset + space)
            while end > offset and end < len(content) and content[end] & 0xc0 == 0x80:
                end -= 1
            if end == offset:
                self.archive_dir.mkdir(parents=True, exist_ok=True)
                name = f"{self.path.stem}.{data['next_archive']:06d}.txt"
                data['next_archive'] += 1
                fd = os.open(self.archive_dir / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.close(fd)
                entry = {'name': name, 'bytes': 0}
                data['archives'].append(entry)
                continue
            with (self.archive_dir / entry['name']).open('ab') as stream:
                stream.write(content[offset:end])
                stream.flush()
                os.fsync(stream.fileno())
            entry['bytes'] += end - offset
            offset = end

    def _commit(self, data: dict[str, Any], items: list[dict[str, Any]],
                events: list[tuple[str, dict[str, Any]]] | None = None, *, replace_archives: bool = False) -> None:
        original = copy.deepcopy(data)
        try:
            if replace_archives:
                data['archives'] = []
            overflow = max(0, len(items) - self.max_items)
            archived = [('snapshot', item) for item in items[:overflow]]
            data['items'] = list(items[overflow:])
            for event, item in [*archived, *(events or [])]:
                self._append_event(data, event, item)
            while True:
                archive_bytes = sum(entry['bytes'] for entry in data['archives'])
                if self._size(data) + archive_bytes <= self.max_total_bytes:
                    break
                if data['archives']:
                    retired = data['archives'].pop(0)
                    data['pruned_files'] += 1
                    data['pruned_bytes'] += retired['bytes']
                elif len(data['items']) > 1:
                    item = data['items'].pop(0)
                    self._append_event(data, 'snapshot', item)
                else:
                    raise ValueError('단일 Telegram 내역이 전체 보관 한도를 초과합니다.')
            # Archives are flushed before removing their source from the active JSON.
            self.writer(self.path, data)
        except Exception:
            self._recover(original)
            raise
        # Old files remain recoverable until the commit index is safely replaced.
        self._recover(data)

    def _archived_item(self, data: dict[str, Any], item_id: str) -> dict[str, Any] | None:
        latest = None
        for item in self._archive_items(data):
            if item.get('id') == item_id:
                latest = item
        return latest

    def _archive_items(self, data):
        buffer = ''
        for entry in data['archives']:
            with (self.archive_dir / entry['name']).open('r', encoding='utf-8') as stream:
                for fragment in stream:
                    buffer += fragment
                    if not buffer.endswith('\n'):
                        continue
                    try:
                        envelope = json.loads(buffer)
                        item = envelope.get('item')
                        if isinstance(item, dict):
                            yield item
                    except (ValueError, AttributeError):
                        pass  # The earliest retained file may begin inside a retired record.
                    buffer = ''

    def reply_context(self, bot_id, message):
        parent = message.get('reply_to_message') or {}
        chat = str(message['chat']['id'])
        thread = message.get('message_thread_id', 0)
        if not parent or str(parent.get('chat', {}).get('id', chat)) != chat or parent.get('message_thread_id', thread) != thread:
            return ''
        cursor = parent.get('message_id')
        nodes, seen, lines = {}, set(), []

        def index(items):
            for row in items:
                if (row.get('chat_id') != chat or row.get('thread_id') != thread
                        or not row['id'].startswith(str(bot_id) + ':') or row.get('callback')):
                    continue
                mid = row.get('message_id')
                if mid:
                    nodes[mid] = (row.get('parent_id'), '사용자', row.get('text'))
                for sent in row.get('response_ids', []):
                    nodes[sent] = (mid, '봇', row.get('response'))

        with self._guard():
            data = self._load()
            index(data['items'])
            archived = False
            while cursor and cursor not in seen:
                if cursor not in nodes and not archived and data['archives']:
                    index(self._archive_items(data))
                    archived = True
                if cursor not in nodes:
                    break
                seen.add(cursor)
                cursor, role, text = nodes[cursor]
                if text:
                    lines.append(f'{role}: {text}')
        return '\n'.join(reversed(lines)) or parent.get('text') or parent.get('caption') or ''

    def expire_ignored_groups(self, *, force: bool = False) -> None:
        with self._guard():
            if not force and self._last_expiry_check and time.monotonic() - self._last_expiry_check < 3600:
                return
            data = self._load()
            cutoff = time.time() - 8 * 24 * 3600
            def expired(item):
                if item.get('status') != 'ignored' or item.get('error') != '그룹에서 봇 멘션 또는 답장으로 요청하세요.':
                    return False
                try:
                    received = dt.datetime.fromisoformat(item['received_at'].replace('Z', '+00:00'))
                    return received.tzinfo is not None and received.timestamp() <= cutoff
                except (KeyError, ValueError, TypeError, AttributeError):
                    return False
            latest, buffer = {}, ''
            for entry in data['archives']:
                with (self.archive_dir / entry['name']).open(encoding='utf-8') as stream:
                    for fragment in stream:
                        buffer += fragment
                        if not buffer.endswith('\n'):
                            continue
                        try:
                            item = json.loads(buffer).get('item')
                            if isinstance(item, dict) and item.get('id'):
                                latest[item['id']] = item
                        except (ValueError, AttributeError):
                            pass
                        buffer = ''
            # Active snapshots take precedence over older archive events.
            current = {item['id']: item for item in data['items']}
            removed = {key for key, item in {**latest, **current}.items() if expired(item)}
            if removed:
                items = [item for item in data['items'] if item['id'] not in removed]
                rewrite = bool(removed.intersection(latest))
                events = [('snapshot', item) for key, item in latest.items() if key not in removed and key not in current] if rewrite else None
                self._commit(data, items, events, replace_archives=rewrite)
            self._last_expiry_check = time.monotonic()

    def record(self, item: dict[str, Any]) -> None:
        with self._guard():
            data = self._load()
            items = [existing for existing in data['items'] if existing['id'] != item['id']]
            self._commit(data, [*items, item])

    def update(self, item_id: str, **fields: Any) -> None:
        if not item_id:
            return
        with self._guard():
            data = self._load()
            items = copy.deepcopy(data['items'])
            for item in items:
                if item['id'] == item_id:
                    item.update(fields)
                    self._commit(data, items)
                    return
            item = self._archived_item(data, item_id)
            if item is not None:
                item.update(fields)
                self._commit(data, items, [('update', item)])

    @property
    def revision(self) -> str:
        return str(self.path.stat().st_mtime_ns) if self.path.exists() else '0'

    def interrupt_unfinished(self, bot_id: str, pending_id: str) -> None:
        with self._guard():
            data = self._load()
            items = copy.deepcopy(data['items'])
            changed = False
            for item in items:
                if (item['id'].startswith(bot_id + ':') and item['id'] != pending_id
                        and item.get('status') in {'received', 'processing', 'reply_pending', 'replying'}):
                    item.update(status='error', delivery_status='interrupted',
                                error='서버 재시작으로 처리 또는 전송이 중단되었습니다. 요청을 다시 보내세요.')
                    changed = True
            if changed:
                self._commit(data, items)

    def page(self, page: int = 1) -> dict[str, Any]:
        self.expire_ignored_groups()
        with self._guard():
            data = self._load()
            items = list(reversed(data['items']))
            pages = max(1, (len(items) + PAGE_SIZE - 1) // PAGE_SIZE)
            page = max(1, min(page, pages))
            offset = (page - 1) * PAGE_SIZE
            file_bytes = self.path.stat().st_size if self.path.exists() else 0
            archive_bytes = sum(entry['bytes'] for entry in data['archives'])
            visible = []
            for item in items[offset:offset + PAGE_SIZE]:
                preview = dict(item)
                if len(str(preview.get('response') or '')) > 8000:
                    preview['response'] = preview['response'][:8000]
                    preview['response_truncated'] = True
                visible.append(preview)
            return {'ok': True, 'page': page, 'total_pages': pages, 'page_size': PAGE_SIZE,
                    'total_count': len(items), 'limit': self.max_items, 'max_bytes': self.max_total_bytes,
                    'file_bytes': file_bytes, 'archive_files': data['archives'], 'archive_bytes': archive_bytes,
                    'archive_file_limit': self.max_archive_bytes, 'archive_path': str(self.archive_dir),
                    'total_bytes': file_bytes + archive_bytes, 'total_limit': self.max_total_bytes,
                    'pruned_files': data['pruned_files'], 'pruned_bytes': data['pruned_bytes'],
                    'revision': self.revision, 'items': visible}
