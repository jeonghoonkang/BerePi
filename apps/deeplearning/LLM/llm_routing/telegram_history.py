"""Bounded, private Telegram receipt/result history for the admin page."""
from __future__ import annotations

import json
from pathlib import Path
import threading
from typing import Any

# Reuse the private atomic writer without importing the bridge back from here.
MAX_ITEMS = 100
MAX_BYTES = 2 * 1024 * 1024
PAGE_SIZE = 25


class TelegramHistory:
    def __init__(self, path: Path, writer):
        self.path, self.writer = path, writer
        self._lock = threading.RLock()

    def _items(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        data = json.loads(self.path.read_text(encoding='utf-8'))
        return data['items']

    def _save(self, items: list[dict[str, Any]]) -> None:
        items = items[-MAX_ITEMS:]
        while items and len(json.dumps({'items': items}, ensure_ascii=False, indent=2).encode('utf-8')) > MAX_BYTES:
            items.pop(0)
        self.writer(self.path, {'items': items})

    def record(self, item: dict[str, Any]) -> None:
        with self._lock:
            items = self._items()
            items = [existing for existing in items if existing['id'] != item['id']]
            items.append(item)
            self._save(items)

    def update(self, item_id: str, **fields: Any) -> None:
        if not item_id:
            return
        with self._lock:
            items = self._items()
            for item in items:
                if item['id'] == item_id:
                    item.update(fields)
                    self._save(items)
                    break

    @property
    def revision(self) -> str:
        return str(self.path.stat().st_mtime_ns) if self.path.exists() else '0'

    def interrupt_unfinished(self, bot_id: str, pending_id: str) -> None:
        with self._lock:
            items = self._items()
            changed = False
            for item in items:
                if (item['id'].startswith(bot_id + ':') and item['id'] != pending_id
                        and item.get('status') in {'received', 'processing', 'reply_pending', 'replying'}):
                    item.update(status='error', delivery_status='interrupted',
                                error='서버 재시작으로 처리 또는 전송이 중단되었습니다. 요청을 다시 보내세요.')
                    changed = True
            if changed:
                self._save(items)

    def page(self, page: int = 1) -> dict[str, Any]:
        with self._lock:
            items = list(reversed(self._items()))
            pages = max(1, (len(items) + PAGE_SIZE - 1) // PAGE_SIZE)
            page = max(1, min(page, pages))
            offset = (page - 1) * PAGE_SIZE
            return {'ok': True, 'page': page, 'total_pages': pages, 'page_size': PAGE_SIZE,
                    'total_count': len(items), 'limit': MAX_ITEMS, 'max_bytes': MAX_BYTES,
                    'file_bytes': self.path.stat().st_size if self.path.exists() else 0,
                    'revision': self.revision, 'items': items[offset:offset + PAGE_SIZE]}
