import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from reliable_layer.memory import ExplicitMemoryStore, MAX_MEMORY_FILE_BYTES


class MemoryFileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = (Path(self.temp.name) / "memory.sqlite3").resolve()

    def test_move_existing_classified_records_from_shared_database(self):
        store = ExplicitMemoryStore(self.path)
        with patch.object(store, 'category_file', return_value=store.path):
            key = store.remember('owner', '출장', {'category_path': ['업무', '출장']})
            store.remember('owner', '기타')
        store = ExplicitMemoryStore(self.path)
        with closing(sqlite3.connect(store.category_file(['업무', '출장']))) as db:
            self.assertEqual(db.execute('SELECT id FROM memory_documents').fetchall(), [(key,)])
        with closing(sqlite3.connect(store.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM memory_documents').fetchone()[0], 1)
        self.assertEqual(len(ExplicitMemoryStore(self.path).list_for_user('owner')), 2)

    def assert_bounded(self, store):
        for path in store.files():
            self.assertLessEqual(path.stat().st_size, store.max_file_bytes, path.name)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_actual_two_mib_cap_and_restart_preserve_unicode_and_metadata(self):
        store = ExplicitMemoryStore(self.path)
        contents = [f"항목 {i}: " + "한글🙂" * 45000 for i in range(7)]
        ids = [store.remember("owner", content, {"index": i}) for i, content in enumerate(contents)]
        self.assertGreater(len(store.files()), 1)
        self.assertEqual(store.max_file_bytes, MAX_MEMORY_FILE_BYTES)
        self.assert_bounded(store)
        reopened = ExplicitMemoryStore(self.path)
        rows = list(reversed(reopened.list_for_user("owner", None)))
        self.assertEqual([row["id"] for row in rows], ids)
        self.assertEqual([row["content"] for row in rows], contents)
        self.assertEqual([row["metadata"] for row in rows], [{"index": i} for i in range(7)])

    def test_single_oversized_memory_and_confirmation_are_split_and_deleted_together(self):
        store = ExplicitMemoryStore(self.path)
        content = "회의 준비🙂" * 160000  # One logical memory is larger than 2 MiB.
        self.assertGreater(len(content.encode("utf-8")), MAX_MEMORY_FILE_BYTES)
        memory_id = store.remember("owner", content)
        store.remember("other", "다른 사용자 기억")
        preview = store.preview_deletion("owner", "회의")
        self.assertEqual(preview["items"][0]["id"], memory_id)
        self.assert_bounded(store)  # Confirmation snapshots also obey the limit.
        reopened = ExplicitMemoryStore(self.path)
        self.assertEqual(reopened.list_for_user("owner")[0]["content"], content)
        self.assertEqual(reopened.confirm_deletion("owner", preview["token"]), 1)
        self.assertEqual(reopened.list_for_user("owner"), [])
        self.assertEqual(len(reopened.list_for_user("other")), 1)
        self.assert_bounded(reopened)
        with self.assertRaises(ValueError):
            reopened.confirm_deletion("owner", preview["token"])

    def test_small_limit_rotation_clear_and_cancel_keep_user_scopes(self):
        store = ExplicitMemoryStore(self.path, max_file_bytes=65536)
        for i in range(12):
            store.remember("owner", str(i) + "기억" * 5000)
        store.remember("other", "보존")
        self.assertGreater(len(store.files()), 5)
        preview = store.preview_deletion("owner", "전체")
        self.assertEqual(store.confirm_deletion("owner", preview["token"], cancel=True), 0)
        self.assertEqual(len(store.list_for_user("owner", None)), 12)
        self.assertEqual(store.clear_user("owner"), 12)
        self.assertEqual(store.list_for_user("owner", None), [])
        self.assertEqual(store.list_for_user("other")[0]["content"], "보존")
        self.assert_bounded(store)

    def make_legacy(self, content):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE explicit_memories (
                id TEXT PRIMARY KEY, user_id TEXT, content TEXT, metadata_json TEXT,
                created_at REAL, updated_at REAL)""")
            db.execute("INSERT INTO explicit_memories VALUES (?, ?, ?, ?, ?, ?)",
                       ("original-id", "owner", content, '{"tag":"원본"}', 100.0, 100.0))
            db.execute("""CREATE TABLE memory_deletion_requests (
                token TEXT PRIMARY KEY, user_id TEXT, snapshot_json TEXT, expires_at REAL)""")
            snapshot = [{"id": "original-id", "content": content, "updated_at": 100.0}]
            db.execute("INSERT INTO memory_deletion_requests VALUES (?, ?, ?, ?)",
                       ("old-token", "owner", json.dumps(snapshot, ensure_ascii=False), time.time() + 600))

    def test_legacy_oversized_file_and_pending_confirmation_migrate_without_loss(self):
        content = "기존 기억🙂" * 150000
        self.make_legacy(content)
        self.assertGreater(self.path.stat().st_size, MAX_MEMORY_FILE_BYTES)
        store = ExplicitMemoryStore(self.path)
        self.assertEqual(store.list_for_user("owner")[0]["id"], "original-id")
        self.assertEqual(store.list_for_user("owner")[0]["content"], content)
        self.assertEqual(store.list_for_user("owner")[0]["metadata"], {"tag": "원본"})
        self.assert_bounded(store)
        self.assertEqual(ExplicitMemoryStore(self.path).confirm_deletion("owner", "old-token"), 1)
        self.assertEqual(store.list_for_user("owner"), [])

    def test_interrupted_migration_can_resume_from_original_tables(self):
        self.make_legacy("기존 기억" * 200000)
        original = ExplicitMemoryStore._write_document
        def fail_request(store, kind, *args, **kwargs):
            if kind == "request":
                raise OSError("interrupted migration")
            return original(store, kind, *args, **kwargs)
        with patch.object(ExplicitMemoryStore, "_write_document", fail_request):
            with self.assertRaises(OSError):
                ExplicitMemoryStore(self.path)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM explicit_memories").fetchone()[0], 1)
        store = ExplicitMemoryStore(self.path)
        self.assertEqual(len(store.list_for_user("owner", None)), 1)
        self.assertEqual(store.confirm_deletion("owner", "old-token"), 1)
        self.assert_bounded(store)

    def test_interrupted_cross_file_delete_finishes_on_restart(self):
        store = ExplicitMemoryStore(self.path, max_file_bytes=65536)
        for _ in range(5):
            store.remember("owner", "보고서" * 10000)
        preview = store.preview_deletion("owner", "전체")
        def fail_after_first_file(owner, targets, **kwargs):
            with store._connect(store.files()[0]) as db:
                db.execute("DELETE FROM memory_documents WHERE kind='memory' AND user_id=?", (owner,))
            raise OSError("interrupted deletion")
        with patch.object(store, "_remove_documents", side_effect=fail_after_first_file):
            with self.assertRaises(OSError):
                store.confirm_deletion("owner", preview["token"])
        recovered = ExplicitMemoryStore(self.path, max_file_bytes=65536)
        self.assertEqual(recovered.list_for_user("owner", None), [])
        self.assert_bounded(recovered)

    def test_separate_process_writers_do_not_overwrite_shards(self):
        script = """from reliable_layer.memory import ExplicitMemoryStore
import sys
store = ExplicitMemoryStore(sys.argv[1], max_file_bytes=65536)
for i in range(8):
    store.remember(sys.argv[2], str(i) + '기억' * 5000)
"""
        processes = [subprocess.Popen([sys.executable, "-c", script, str(self.path), owner],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                     for owner in ("first", "second")]
        for process in processes:
            _, err = process.communicate(timeout=30)
            self.assertEqual(process.returncode, 0, err.decode())
        store = ExplicitMemoryStore(self.path, max_file_bytes=65536)
        self.assertEqual(len(store.list_for_user("first", None)), 8)
        self.assertEqual(len(store.list_for_user("second", None)), 8)
        self.assert_bounded(store)

    def test_partial_delete_shrinks_file_without_renaming_or_moving_survivors(self):
        store = ExplicitMemoryStore(self.path)
        store.remember("owner", "삭제할 기록 " + "가" * 200000)
        survivor_id = store.remember("owner", "유지할 기록 " + "나" * 1000)
        original_size = store.path.stat().st_size
        inode = store.path.stat().st_ino
        preview = store.preview_deletion("owner", "삭제할 기록")
        self.assertEqual(store.confirm_deletion("owner", preview["token"]), 1)
        self.assertGreater(store.path.stat().st_size, 0)
        self.assertLess(store.path.stat().st_size, original_size)
        self.assertEqual(store.path.stat().st_ino, inode)
        self.assertEqual(store.files(), [store.path])
        reopened = ExplicitMemoryStore(self.path)
        self.assertEqual(reopened.list_for_user("owner")[0]["id"], survivor_id)
        self.assert_bounded(reopened)

    def test_empty_shards_remain_zero_bytes_across_restart_and_are_reused(self):
        store = ExplicitMemoryStore(self.path)
        for i in range(6):
            store.remember("owner", f"삭제 {i}: " + "가" * 180000)
        preview = store.preview_deletion("owner", "전체")
        paths = {path: path.stat().st_ino for path in store.files()}
        self.assertGreater(len(paths), 1)
        self.assertEqual(store.confirm_deletion("owner", preview["token"]), 6)
        self.assertTrue(set(paths).issubset(set(store.files())))
        for path in store.files():
            self.assertTrue(path.exists())
            self.assertEqual(path.stat().st_size, 0)
            if path in paths:
                self.assertEqual(path.stat().st_ino, paths[path])
        reopened = ExplicitMemoryStore(self.path)
        self.assertEqual(reopened.list_for_user("owner"), [])
        self.assertTrue(all(path.stat().st_size == 0 for path in reopened.files()))
        names = reopened.files()
        reopened.remember("owner", "새 기억🙂")
        self.assertEqual(reopened.files(), names)
        self.assertGreater(store.path.stat().st_size, 0)
        self.assertTrue(all(path.stat().st_size == 0 for path in names[1:]))
        self.assertEqual(reopened.list_for_user("owner")[0]["content"], "새 기억🙂")
        self.assert_bounded(reopened)

    def test_reuses_earlier_empty_file_before_creating_another_part(self):
        store = ExplicitMemoryStore(self.path, max_file_bytes=65536)
        first = store.remember("owner", "앞 파일 " + "가" * 10000)
        # Keep a survivor entirely in a later file, as can happen after migration.
        with store._guard():
            store._write_document("memory", "other", "survivor", {
                "content": "뒷 파일 " + "나" * 10000, "metadata": {},
                "created_at": 1, "updated_at": 1, "order": 1,
            }, numbered_only=True)
        self.assertGreater(len(store.files()), 1)
        store.delete("owner", first)
        self.assertEqual(store.path.stat().st_size, 0)
        names = store.files()
        store.remember("owner", "재사용 " + "다" * 5000)
        self.assertEqual(store.files(), names)
        self.assertGreater(store.path.stat().st_size, 0)
        self.assertEqual(store.list_for_user("other")[0]["content"], "뒷 파일 " + "나" * 10000)
        self.assert_bounded(store)

    def test_restart_finishes_empty_file_compaction_after_interruption(self):
        store = ExplicitMemoryStore(self.path)
        memory_id = store.remember("owner", "삭제할 기억 " + "가" * 100000)
        with patch.object(store, "_compact_files", side_effect=OSError("interrupted compaction")):
            with self.assertRaises(OSError):
                store.delete("owner", memory_id)
        names = store.files()
        reopened = ExplicitMemoryStore(self.path)
        self.assertEqual(reopened.files(), names)
        self.assertEqual(reopened.list_for_user("owner"), [])
        self.assertTrue(all(path.stat().st_size == 0 for path in names))


if __name__ == "__main__":
    unittest.main()
