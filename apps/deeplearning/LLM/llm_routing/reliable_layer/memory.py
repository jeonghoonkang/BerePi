from __future__ import annotations

from . import memory_layout as layout

import fcntl
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

MAX_MEMORY_FILE_BYTES = 2 * 1024 * 1024
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


class ExplicitMemoryStore:
    """User documents in bounded SQLite shards, with recoverable cross-file deletion."""

    def __init__(self, path: str | Path, *, max_file_bytes: int = MAX_MEMORY_FILE_BYTES, startup_check: bool = False) -> None:
        self.startup_check = startup_check
        self.path = Path(path).resolve()
        self.source = self.path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_file_bytes = (max_file_bytes // 4096) * 4096
        if self.max_file_bytes < 65536:
            raise ValueError("Memory file limit must be at least 64 KiB.")
        self.total_text_bytes = 0
        self.chunk_bytes = min(256 * 1024, self.max_file_bytes // 4)
        with _LOCKS_GUARD:
            self._lock = _LOCKS.setdefault(str(self.path), threading.RLock())
        with layout.storage_lock(self.source), layout.prepare(self, self.path), self._guard(recover=False):
            self.path.touch(exist_ok=True)
            if self.path.stat().st_size:
                self._initialize_file(self.path)
                self._migrate_legacy()
                if self.path.stat().st_size > self.max_file_bytes:
                    with self._connect(self.path, enforce_limit=False) as db:
                        db.execute("VACUUM")
                with self._connect(self.path):
                    pass
            self._recover_deletions()
            self._migrate_categories()
            self._compact_files()

    @contextmanager
    def _guard(self, *, recover: bool = True) -> Iterator[None]:
        with layout.storage_lock(self.source), self._lock, self.path.with_name(self.path.name + ".lock").open("a+b") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                settings = self.path.with_name(self.path.name+'.limits.json')
                if settings.exists():
                    values = self._validate_limits(json.loads(settings.read_text()))
                    self.max_file_bytes = values['max_file_bytes']
                    self.total_text_bytes = values['total_text_bytes']
                    self.chunk_bytes = min(256*1024,self.max_file_bytes//4)
                if recover:
                    self._recover_deletions()
                yield
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    @staticmethod
    def _validate_limits(values):
        size,total = values.get('max_file_bytes'),values.get('total_text_bytes')
        if isinstance(size,bool) or not isinstance(size,int) or not 65536 <= size <= 64*1024**2 or size%4096:
            raise ValueError('기억 파일당 한도는 64KiB~64MiB이며 4KiB 배수여야 합니다.')
        if isinstance(total,bool) or not isinstance(total,int) or not 0 <= total <= 1024**4:
            raise ValueError('할 일 원문 전체 한도는 0(무제한)~1TiB 범위여야 합니다.')
        return {'max_file_bytes':size,'total_text_bytes':total}

    def limits(self):
        with self._guard():
            return {'max_file_bytes':self.max_file_bytes,'total_text_bytes':self.total_text_bytes}

    def save_limits(self, values):
        values = self._validate_limits(values)
        with self._guard():
            if any(path.stat().st_size > values['max_file_bytes'] for path in self.files()):
                raise ValueError('새 파일당 한도보다 큰 기존 기억 파일이 있습니다. 기억 삭제로 파일 용량을 줄인 뒤 다시 설정하세요. 기존 기억은 변경하지 않았습니다.')
            target = self.path.with_name(self.path.name+'.limits.json')
            temporary = target.with_name(target.name+'.'+uuid.uuid4().hex+'.tmp')
            try:
                fd = os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                with os.fdopen(fd,'w') as stream:
                    json.dump(values,stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary,target)
            finally:
                temporary.unlink(missing_ok=True)
            self.max_file_bytes,self.total_text_bytes = values['max_file_bytes'],values['total_text_bytes']
            self.chunk_bytes = min(256*1024,self.max_file_bytes//4)
            return values

    @contextmanager
    def _connect(self, path: Path, *, enforce_limit: bool = True) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            if enforce_limit:
                page_size = db.execute("PRAGMA page_size").fetchone()[0]
                pages = db.execute(f"PRAGMA max_page_count={self.max_file_bytes // page_size}").fetchone()[0]
                if pages * page_size > self.max_file_bytes:
                    raise ValueError(f"Memory file exceeds configured size: {path}")
            with db:
                yield db
        finally:
            db.close()

    def _initialize_file(self, path: Path) -> None:
        with self._connect(path, enforce_limit=False) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS memory_documents (
                id TEXT NOT NULL, kind TEXT NOT NULL, user_id TEXT NOT NULL,
                part INTEGER NOT NULL, parts INTEGER NOT NULL, payload BLOB NOT NULL,
                PRIMARY KEY (kind, user_id, id, part))""")

    def _migrate_categories(self):
        # Only old shared shards can contain previously classified records.
        pending = []
        for path in self._shards(self.path):
            if path.stat().st_size:
                with self._connect(path) as db:
                    if db.execute("PRAGMA user_version").fetchone()[0] == 0:
                        pending.append(path)
        if not pending:
            return
        for owner, key, doc in self._documents("memory", paths=self._shards(self.path)):
            if doc.get("metadata", {}).get("category_path"):
                self._write_document("deletion", owner, uuid.uuid4().hex, {
                    "targets": [("memory", key)], "photo_stub": doc})
                self._recover_deletions()
        for path in pending:
            if path.stat().st_size:
                with self._connect(path) as db:
                    db.execute("PRAGMA user_version=1")

    def _shards(self, base) -> list[Path]:
        pattern = re.compile(re.escape(base.stem) + r"\.part-(\d{6,})" + re.escape(base.suffix))
        numbered = []
        for path in base.parent.iterdir():
            match = pattern.fullmatch(path.name)
            if match:
                numbered.append((int(match[1]), path))
        return [base, *(path for _, path in sorted(numbered))]

    def _next_file(self, base) -> Path:
        last = self._shards(base)[-1]
        index = 1 if last == base else int(last.stem.rsplit("-", 1)[1]) + 1
        path = base.with_name(f"{base.stem}.part-{index:06d}{base.suffix}")
        self._initialize_file(path)
        return path

    def files(self) -> list[Path]:
        return [path for folder in layout.folders(self.root)
                for path in self._shards(folder/'memory.sqlite3') if path.exists()]

    def category_file(self, parts):
        return layout.register(self.root, parts)/'memory.sqlite3' if parts else self.path

    def _category_settings(self):
        return json.loads((self.root/'settings.json').read_text())['categories']

    def category_limits(self):
        with self._guard():
            return self._category_settings()

    def save_category_limits(self, values):
        parts = values.get('category_path')
        if not isinstance(parts, list):
            raise ValueError('분류 경로를 확인하세요.')
        layout.directory(self.root, parts)
        if parts == ['미분류']:
            raise ValueError('미분류는 기본 저장소를 선택하세요.')
        limits = {key:values.get(key) for key in ('max_count','max_bytes')}
        if any(type(n) is not int or not 0 <= n <= 100*1024**4 for n in limits.values()):
            raise ValueError('분류 한도는 0 이상의 정수여야 합니다.')
        with self._guard():
            settings = self._category_settings()
            settings['/'.join(parts)] = limits
            temp = self.root/('.settings-'+uuid.uuid4().hex)
            try:
                with temp.open('x') as out:
                    json.dump({'categories':settings},out,ensure_ascii=False,indent=2)
                    out.flush()
                    os.fsync(out.fileno())
                os.replace(temp,self.root/'settings.json')
            finally:
                temp.unlink(missing_ok=True)
            return settings

    @staticmethod
    def _file_bytes(path):
        try:
            return path.stat().st_size if not path.is_symlink() and path.is_file() else 0
        except FileNotFoundError:
            return 0  # Concurrent original-only deletion.

    def _retained_bytes(self, folder, owner, text, meta):
        size = len(text.encode())
        image = meta.get('image_id', '')
        if meta.get('kind') == 'photo_ocr' and re.fullmatch(r'[a-f0-9]{32}\.(?:jpg|png|gif|webp)', image):
            size += self._file_bytes(folder/'images'/layout.owner_dir(owner)/image)
        return size

    def category_usage(self):
        """Report exact categories across owners without exposing memory contents."""
        with self._guard():
            settings = self._category_settings()
            names = set(layout.category_names(self.root))
            rows = []
            for name in sorted(names | settings.keys()):
                folder = layout.directory(self.root, name.split('/') if name else [])
                base = folder/'memory.sqlite3'
                paths = [p for p in self._shards(base) if p.is_file()] if name in names else []
                docs = self._documents('memory', paths=paths)
                used = sum(self._retained_bytes(folder, owner, doc['content'], doc['metadata'])
                           for owner, _, doc in docs)
                assets = {}
                for kind, pattern in [('images','*/*'), ('ocr','*/*.txt'), ('metadata','*/*.meta.json')]:
                    assets[kind] = sum(self._file_bytes(p) for p in (folder/kind).glob(pattern)
                                       if not p.name.endswith(('.active','.tmp'))) if name in names else 0
                db_size = sum(self._file_bytes(p) for p in paths)
                limit = settings.get(name, {})
                rows.append(dict(category=name, db_path=str(base), db_files=[str(p) for p in paths],
                                 count=len(docs), db_bytes=db_size, image_bytes=assets['images'],
                                 ocr_bytes=assets['ocr'], metadata_bytes=assets['metadata'],
                                 total_bytes=db_size + sum(assets.values()), used_bytes=used,
                                 max_count=limit.get('max_count',0), max_bytes=limit.get('max_bytes',0)))
            return rows

    def _check_categories(self, changes):
        # Evaluate a batch before writing any rename intents. Count the logical
        # text once, plus retained image bytes, independent of SQLite overhead.
        settings = self._category_settings()
        totals = {}
        def add(owner, text, meta):
            parts = meta.get('category_path') or []
            folder = layout.register(self.root, parts) if parts else self.root/'default'
            label = '/'.join(parts)
            if label not in settings:
                return
            usage = totals.setdefault(label,[0,0])
            usage[0] += 1
            usage[1] += self._retained_bytes(folder, owner, text, meta)
        for (owner, _), (text, meta) in changes.items():
            add(owner,text,meta)
        if not totals:
            return
        for user,key,doc in self._documents('memory'):
            if (user,key) not in changes and '/'.join(doc['metadata'].get('category_path') or []) in totals:
                add(user,doc['content'],doc['metadata'])
        for label,(count,size) in totals.items():
            limit = settings[label]
            if ((limit['max_count'] and count > limit['max_count']) or
                    (limit['max_bytes'] and size > limit['max_bytes'])):
                raise ValueError(f"{label or '미분류'} 분류의 보관 개수 또는 용량 한도를 초과합니다.")

    def _write_document(self, kind: str, owner: str, doc_id: str, document: dict[str, Any],
                        *, numbered_only: bool = False) -> None:
        data = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        total = max(1, (len(data) + self.chunk_bytes - 1) // self.chunk_bytes)
        meta = document.get("metadata", {}) if kind == "memory" else {}
        base = self.category_file(meta.get("category_path"))
        if not base.exists():
            base.touch(mode=0o600)
        candidates = self._shards(base)[int(numbered_only):]

        def insert(db, part, payload):
            db.execute("INSERT INTO memory_documents VALUES (?, ?, ?, ?, ?, ?)",
                       (doc_id, kind, owner, part, total, payload))
            card = meta.get("business_card")
            if part == 0 and card:
                db.execute("""CREATE TABLE IF NOT EXISTS business_cards (
                    user_id TEXT NOT NULL, memory_id TEXT NOT NULL, name TEXT, company TEXT,
                    title TEXT, phone TEXT, email TEXT, address TEXT, ocr TEXT,
                    PRIMARY KEY(user_id, memory_id))""")
                db.execute("""CREATE TRIGGER IF NOT EXISTS remove_card AFTER DELETE ON memory_documents
                    WHEN OLD.kind='memory' AND OLD.part=0 BEGIN
                    DELETE FROM business_cards WHERE memory_id=OLD.id AND user_id=OLD.user_id;
                    END""")
                columns = {row[1] for row in db.execute("PRAGMA table_info(business_cards)")}
                for column in ("source_url", "image_url"):
                    if column not in columns:
                        db.execute(f"ALTER TABLE business_cards ADD COLUMN {column} TEXT")
                db.execute("""INSERT INTO business_cards
                           (user_id,memory_id,name,company,title,phone,email,address,ocr,source_url,image_url)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                           (owner, doc_id, card["name"], card["company"], card["title"],
                            card["phone"], card["email"], card["address"], document["content"],
                            meta.get("source_url", ""), meta.get("image_url", "")))

        for part in range(total):
            payload = data[part * self.chunk_bytes:(part + 1) * self.chunk_bytes]
            # Refill existing smaller/zero-byte files before allocating another number.
            for path in candidates:
                try:
                    if not path.stat().st_size:
                        self._initialize_file(path)
                    with self._connect(path) as db:
                        insert(db, part, payload)
                    break
                except sqlite3.DatabaseError as exc:
                    if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_FULL:
                        raise
            else:
                path = self._next_file(base)
                candidates.append(path)
                # A failure on a fresh file is not ordinary rotation (e.g. disk full).
                with self._connect(path) as db:
                    insert(db, part, payload)

    def _documents(self, kind: str, owner: str | None = None, *, paths=None, strict=False) -> list[tuple[str, str, dict[str, Any]]]:
        groups: dict[tuple[str, str], list[sqlite3.Row]] = {}
        for path in self.files() if paths is None else paths:
            if not path.stat().st_size:
                continue
            with self._connect(path, enforce_limit=False) as db:
                sql = "SELECT * FROM memory_documents WHERE kind=?"
                args = (kind,) if owner is None else (kind, owner)
                if owner is not None:
                    sql += " AND user_id=?"
                for row in db.execute(sql, args):
                    groups.setdefault((row["user_id"], row["id"]), []).append(row)
        documents = []
        for (user_id, doc_id), rows in groups.items():
            rows.sort(key=lambda row: row["part"])
            total = rows[0]["parts"]
            if len(rows) != total or any(row["part"] != i or row["parts"] != total for i, row in enumerate(rows)):
                if strict:
                    raise ValueError("기억 DB 분할 파일이 누락되었거나 손상되었습니다.")
                continue  # Interrupted appends must never expose partial memories or confirmations.
            document = json.loads(b"".join(row["payload"] for row in rows).decode("utf-8"))
            documents.append((user_id, doc_id, document))
        return documents

    def _remove_documents(self, owner: str, targets: list[tuple[str, str]], *, skip_root: bool = False) -> set[Path]:
        changed = set()
        for path in self.files():
            if (skip_root and path == self.path) or not path.stat().st_size:
                continue
            with self._connect(path) as db:
                db.executemany("DELETE FROM memory_documents WHERE user_id=? AND kind=? AND id=?",
                               [(owner, kind, doc_id) for kind, doc_id in targets])
                if db.total_changes:
                    changed.add(path)
        return changed

    def _compact_files(self, paths: set[Path] | None = None, *, force: bool = False) -> None:
        """Shrink each file in place; zero-byte placeholders retain their names/inodes."""
        for path in self.files() if paths is None else sorted(paths):
            if not path.stat().st_size:
                continue
            with self._connect(path) as db:
                empty = db.execute("SELECT 1 FROM memory_documents LIMIT 1").fetchone() is None
                free_pages = db.execute("PRAGMA freelist_count").fetchone()[0]
                if not empty and (force or free_pages):
                    db.execute("VACUUM")
            if empty:
                # SQLite cannot keep a valid database at zero bytes. Close it first;
                # readers skip this placeholder, and the next write recreates its schema.
                with path.open("r+b") as placeholder:
                    placeholder.truncate(0)
                    placeholder.flush()
                    os.fsync(placeholder.fileno())

    def _recover_deletions(self) -> None:
        for owner, intent_id, intent in self._documents("deletion"):
            changed = self._remove_documents(owner, intent["targets"])
            if "photo_stub" in intent:
                self._write_document("memory", owner, intent["targets"][0][1], intent["photo_stub"])
            changed.update(self._remove_documents(owner, [("deletion", intent_id)]))
            self._compact_files(changed, force=True)

    def _delete_documents(self, owner: str, targets: list[tuple[str, str]]) -> None:
        if not targets:
            return
        intent_id = uuid.uuid4().hex
        self._write_document("deletion", owner, intent_id, {"targets": targets})
        self._recover_deletions()

    def erase_ocr(self, owner, memory_id):
        with self._guard():
            doc = next((row for _, key, row in self._documents("memory", owner)
                        if key == memory_id and row["metadata"].get("kind") == "photo_ocr"), None)
            if doc is None:
                raise ValueError("사진 기억을 찾을 수 없습니다.")
            doc["content"] = ""
            doc["metadata"].pop("business_card", None)
            doc["metadata"]["ocr_deleted"] = True
            doc["metadata"].pop("pending_content_delete", None)
            doc["updated_at"] = time.time()
            # Recover the same photo ID even if replacement spans several shards.
            self._write_document("deletion", owner, uuid.uuid4().hex, {
                "targets": [("memory", memory_id)], "photo_stub": doc})
            self._recover_deletions()

    def edit_text(self, owner: str, memory_id: str, content: str, expected_content: str, *,
                  change_category: bool = False, category_path: list[str] | None = None,
                  expected_updated_at: float | None = None) -> None:
        if not isinstance(content, str) or not content.strip() or not isinstance(expected_content, str):
            raise ValueError('수정할 내용과 기존 내용이 필요합니다. 빈 내용은 저장할 수 없습니다.')
        if change_category and category_path is not None:
            if (not isinstance(category_path, list) or not 1 <= len(category_path) <= 2
                    or category_path == ['미분류']
                    or any(not isinstance(p, str) or not p or len(p) > 64 or p in {'.', '..'}
                           or re.search(r'[\s/\\]', p) for p in category_path)):
                raise ValueError('분류는 공백 없는 한 단계 또는 상위/하위 두 단계로 입력하세요.')
        with self._guard():
            doc = next((row for _, key, row in self._documents('memory', owner) if key == memory_id), None)
            if doc is None or doc['metadata'].get('kind') == 'photo_ocr':
                raise ValueError('수정할 텍스트 기억을 찾을 수 없습니다.')
            if doc['content'] != expected_content or (expected_updated_at is not None and doc['updated_at'] != expected_updated_at):
                raise ValueError('다른 요청에서 내용이 변경되었습니다. 새로고침 후 다시 수정하세요.')
            if self.total_text_bytes:
                used = sum(len(row['content'].encode('utf-8')) for _, _, row in self._documents('memory')
                           if row.get('metadata', {}).get('kind') != 'photo_ocr')
                if used - len(doc['content'].encode('utf-8')) + len(content.encode('utf-8')) > self.total_text_bytes:
                    raise ValueError('해야 할 일 원문 전체 보관 한도를 초과합니다.')
            doc['content'] = content
            if change_category:
                if category_path is None:
                    doc['metadata'].pop('category_path', None)
                else:
                    doc['metadata']['category_path'] = list(category_path)
            self._check_categories({(owner,memory_id):(content,doc['metadata'])})
            doc['updated_at'] = time.time()
            self._write_document('deletion', owner, uuid.uuid4().hex, {
                'targets': [('memory', memory_id)], 'photo_stub': doc})
            self._recover_deletions()

    def rename_category(self, owner: str | None, source: list[str], target: list[str], *,
                        expected_signature: str | None = None) -> dict[str, Any]:
        for path in (source, target):
            if (not isinstance(path, list) or not 1 <= len(path) <= 2 or path == ['미분류']
                    or any(not isinstance(p, str) or not p or len(p) > 64 or p in {'.', '..'}
                           or re.search(r'[\s/\\]', p) for p in path)):
                raise ValueError('분류는 공백 없는 한 단계 또는 두 단계로 입력하세요.')
        if source == target:
            raise ValueError('기존 분류와 다른 이름을 입력하세요.')
        with self._guard():
            documents = self._documents('memory', owner)
            rows = [(user, mid, doc) for user, mid, doc in documents
                    if doc['metadata'].get('kind') != 'photo_ocr'
                    and isinstance(doc['metadata'].get('category_path'), list)
                    and doc['metadata']['category_path'][:len(source)] == source]
            destinations = [target + doc['metadata']['category_path'][len(source):] for _, _, doc in rows]
            if any(len(path) > 2 for path in destinations):
                raise ValueError('하위 분류를 함께 옮기면 세 단계가 됩니다. 상위 분류는 한 단계 이름으로 변경하세요.')
            target_rows = [(user, mid, doc) for user, mid, doc in documents
                           if doc['metadata'].get('kind') != 'photo_ocr'
                           and doc['metadata'].get('category_path') in destinations]
            signature = hashlib.sha256(json.dumps({
                'owner': owner, 'source': source, 'target': target,
                'rows': sorted((user, mid, doc['updated_at'], doc['content'], doc['metadata'])
                               for user, mid, doc in rows + target_rows)
            }, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()
            merging = bool(target_rows)
            if expected_signature is None:
                return {'count': len(rows), 'signature': signature, 'merging': merging,
                        'child_count': sum(len(doc['metadata']['category_path']) > len(source) for _, _, doc in rows),
                        'owner_count': len({user for user, _, _ in rows})}
            if signature != expected_signature:
                raise ValueError('확인 후 대상 메모가 변경되었습니다. 다시 이름 변경을 진행하세요.')
            self._check_categories({(user,mid):(doc['content'], dict(doc['metadata'],category_path=dest))
                                    for (user,mid,doc),dest in zip(rows,destinations)})
            changed = 0
            for user, mid, doc in rows:
                doc['metadata']['category_path'] = target + doc['metadata']['category_path'][len(source):]
                doc['updated_at'] = time.time()
                self._write_document('deletion', user, uuid.uuid4().hex, {
                    'targets': [('memory', mid)], 'photo_stub': doc})
                self._recover_deletions()
                changed += 1
            return {'count': changed, 'merging': merging}

    def mark_content_deletion(self, owner: str, memory_id: str) -> None:
        with self._guard():
            doc = next((row for _, key, row in self._documents("memory", owner)
                        if key == memory_id), None)
            if doc is None or doc['metadata'].get('ocr_deleted'):
                raise ValueError('삭제 예정으로 표시할 TXT·OCR 내용이 없습니다.')
            if doc['metadata'].get('pending_content_delete'):
                return
            doc['metadata']['pending_content_delete'] = True
            doc['updated_at'] = time.time()
            self._write_document('deletion', owner, uuid.uuid4().hex, {
                'targets': [('memory', memory_id)], 'photo_stub': doc})
            self._recover_deletions()

    def _migrate_legacy(self) -> None:
        """Keep the original tables until every original row is durably copied."""
        with self._connect(self.path, enforce_limit=False) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "explicit_memories" not in tables:
            return
        copied = {(owner, doc_id) for owner, doc_id, _ in self._documents("memory")}
        with self._connect(self.path, enforce_limit=False) as db:
            for row in db.execute("SELECT rowid AS legacy_order, * FROM explicit_memories"):
                if (row["user_id"], row["id"]) in copied:
                    continue
                self._remove_documents(row["user_id"], [("memory", row["id"])], skip_root=True)
                self._write_document("memory", row["user_id"], row["id"], {
                    "content": row["content"], "metadata": json.loads(row["metadata_json"] or "{}"),
                    "created_at": row["created_at"], "updated_at": row["updated_at"],
                    "order": row["legacy_order"],
                }, numbered_only=True)
            if "memory_deletion_requests" in tables:
                requests = {(owner, doc_id) for owner, doc_id, _ in self._documents("request")}
                for row in db.execute("SELECT * FROM memory_deletion_requests"):
                    if (row["user_id"], row["token"]) in requests:
                        continue
                    self._remove_documents(row["user_id"], [("request", row["token"])], skip_root=True)
                    self._write_document("request", row["user_id"], row["token"], {
                        "items": json.loads(row["snapshot_json"]), "expires_at": row["expires_at"],
                    }, numbered_only=True)
            db.execute("BEGIN IMMEDIATE")
            db.execute("DROP TABLE explicit_memories")
            db.execute("DROP TABLE IF EXISTS memory_deletion_requests")

    def remember(self, user_id: str, content: str, metadata: dict[str, Any] | None = None) -> str:
        owner, content = user_id.strip(), content.strip()
        if not owner or not content:
            raise ValueError("user_id and memory content are required.")
        memory_id, now = uuid.uuid4().hex, time.time()
        with self._guard():
            if self.total_text_bytes and (metadata or {}).get('kind') != 'photo_ocr':
                used = sum(len(doc['content'].encode('utf-8')) for _,_,doc in self._documents('memory')
                           if doc.get('metadata',{}).get('kind') != 'photo_ocr')
                if used+len(content.encode('utf-8')) > self.total_text_bytes:
                    raise ValueError('해야 할 일 원문 전체 보관 한도에 도달했습니다. 기억킬로 확인 삭제하거나 웹에서 한도를 늘려 주세요.')
            self._check_categories({(owner,memory_id):(content,metadata or {})})
            self._write_document("memory", owner, memory_id, {
                "content": content, "metadata": metadata or {}, "created_at": now,
                "updated_at": now, "order": time.time_ns(),
            })
        return memory_id

    def _list_for_user(self, owner: str) -> list[dict[str, Any]]:
        docs = self._documents("memory", owner)
        docs.sort(key=lambda item: (item[2]["updated_at"], item[2].get("order", 0), item[1]), reverse=True)
        return [{"id": doc_id, **{key: doc[key] for key in
                 ("content", "metadata", "created_at", "updated_at")}} for _, doc_id, doc in docs]

    def search_records(self, user_id: str) -> list[dict[str, Any]]:
        """Read complete documents and their owner-scoped SQL card fields together."""
        owner = user_id.strip()
        if not owner:
            raise ValueError("기억 ID가 필요합니다.")
        with self._guard():
            items = self._list_for_user(owner)
            photos = {item["id"]: item for item in items
                      if item["metadata"].get("kind") == "photo_ocr"
                      and not item["metadata"].get("ocr_deleted")}
            if photos:
                for path in self.files():
                    if not path.stat().st_size:
                        continue
                    with self._connect(path, enforce_limit=False) as db:
                        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='business_cards'").fetchone():
                            continue
                        for row in db.execute("SELECT memory_id,name,company,title,phone,email,address FROM business_cards WHERE user_id=?", (owner,)):
                            if row["memory_id"] in photos:
                                photos[row["memory_id"]]["metadata"]["business_card"] = {k: row[k] for k in row.keys() if k != "memory_id"}
            return items

    def list_for_user(self, user_id: str, limit: int | None = 20) -> list[dict[str, Any]]:
        if not user_id.strip() or (limit is not None and limit <= 0):
            return []
        with self._guard():
            items = self._list_for_user(user_id.strip())
            return items if limit is None else items[:limit]

    def delete(self, user_id: str, memory_id: str) -> bool:
        with self._guard():
            found = any(doc_id == memory_id for _, doc_id, _ in self._documents("memory", user_id.strip()))
            if found:
                self._delete_documents(user_id.strip(), [("memory", memory_id)])
            return found

    def clear_user(self, user_id: str) -> int:
        with self._guard():
            targets = [("memory", doc_id) for _, doc_id, _ in self._documents("memory", user_id.strip())]
            self._delete_documents(user_id.strip(), targets)
            return len(targets)

    def admin_snapshot(self, owner=None):
        with self._guard():
            docs = self._documents("memory")
            counts = {}
            for key, _, _ in docs:
                counts[key] = counts.get(key, 0) + 1
            docs.sort(key=lambda row: (row[2]["updated_at"], row[2].get("order", 0), row[1]), reverse=True)
            return {
                "owners": [{"id": key, "count": counts[key]} for key in sorted(counts)],
                "items": [{"user_id": key, "id": identifier, "content": doc["content"],
                           "created_at": doc["created_at"], "updated_at": doc["updated_at"],
                           "metadata": doc["metadata"]}
                          for key, identifier, doc in docs if owner is None or owner == key],
                "files": [{"name": str(path.relative_to(self.root)), "bytes": path.stat().st_size} for path in self.files()],
                "max_file_bytes": self.max_file_bytes,
            }

    def snapshot_for_user(self, user_id: str) -> dict[str, Any]:
        with self._guard():
            return {
                "items": self._list_for_user(user_id.strip()),
                "files": [{"name": str(path.relative_to(self.root)), "bytes": path.stat().st_size} for path in self.files()],
                "max_file_bytes": self.max_file_bytes,
            }

    def preview_deletion(self, user_id: str, description: str, *, memory_ids: list[str] | None = None) -> dict[str, Any]:
        owner, description = user_id.strip(), description.strip()
        if not owner or not description:
            raise ValueError("기억 ID와 삭제할 내용이 필요합니다.")
        def normalized(text: str) -> str:
            return " ".join(text.casefold().split())
        with self._guard():
            expired = [("request", doc_id) for _, doc_id, doc in self._documents("request", owner)
                       if doc["expires_at"] < time.time()]
            self._delete_documents(owner, expired)
            query = normalized(description)
            selected = set(memory_ids) if memory_ids is not None else None
            items = [{key: item[key] for key in ("id", "content", "updated_at")}
                     for item in reversed(self._list_for_user(owner))
                     if (selected is None or item["id"] in selected)
                     and (query == "전체" or query in normalized(item["content"]))]
            token = uuid.uuid4().hex if items else ""
            if items:
                self._write_document("request", owner, token, {"items": items, "expires_at": time.time() + 600})
            return {"token": token, "items": items}

    def confirm_deletion(self, user_id: str, token: str, *, cancel: bool = False) -> int:
        owner = user_id.strip()
        with self._guard():
            request = next((doc for _, doc_id, doc in self._documents("request", owner) if doc_id == token), None)
            if request is None or request["expires_at"] < time.time():
                raise ValueError("삭제 확인 요청이 없거나 만료되었습니다. 기억킬로 대상을 다시 확인하세요.")
            if cancel:
                self._delete_documents(owner, [("request", token)])
                return 0
            items = {item["id"]: item for item in self._list_for_user(owner)}
            for snapshot in request["items"]:
                item = items.get(snapshot["id"])
                if item is None or item["content"] != snapshot["content"] or item["updated_at"] != snapshot["updated_at"]:
                    raise ValueError("확인 대기 중 기억이 변경되었습니다. 기억킬로 대상을 다시 확인하세요.")
            targets = [("memory", item["id"]) for item in request["items"]] + [("request", token)]
            self._delete_documents(owner, targets)
            return len(request["items"])
