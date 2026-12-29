import json
import os
import socket
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from reliable_layer.memory import ExplicitMemoryStore
from reliable_layer import memory_versions
from reliable_layer.memory_startup import check, router_lock, startup


class MemoryStartupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.source = self.base/'explicit_memory.sqlite3'
        self.root = self.base/'memory'
        self.db = sqlite3.connect(self.source)
        self.addCleanup(self.db.close)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('CREATE TABLE explicit_memories(id TEXT,user_id TEXT,content TEXT,metadata_json TEXT,created_at REAL,updated_at REAL)')
        self.db.execute("INSERT INTO explicit_memories VALUES('m','a','내용','{}',1,2)")
        self.db.commit()

    def cli(self, *args, port=0):
        return subprocess.run(['bash','run.sh',*args], cwd=Path(__file__).parent,
                              env=dict(os.environ, LLM_ROUTING_MEMORY_DB=str(self.source),
                                       LLM_ROUTING_HOST='127.0.0.1', LLM_ROUTING_PORT=str(port)),
                              capture_output=True, text=True, timeout=10)

    def test_check_migrate_and_repeat_after_wal_checkpoint(self):
        status = self.cli('--check-memory')
        self.assertEqual(status.returncode,0,status.stderr)
        self.assertIn('이전 필요',status.stdout)
        self.assertFalse(self.root.exists())
        result = self.cli('--migrate-memory')
        self.assertEqual(result.returncode,0,result.stderr)
        self.db.close()
        startup(self.source)
        self.assertEqual(len(list(self.base.glob('memory.backup-*'))),1)
        self.assertEqual(ExplicitMemoryStore(self.source).list_for_user('a')[0]['content'],'내용')
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute("UPDATE explicit_memories SET content='changed'")
        with self.assertRaisesRegex(ValueError,'구형 데이터가 변경'):
            startup(self.source)

    def test_version_history_preserves_migration_and_is_read_only_on_query(self):
        self.assertEqual(json.loads(self.cli('--memory-history').stdout), [])
        self.assertFalse(self.root.exists())
        ver = dict(commit_hash='a'*40, committed_at='2026-01-01T00:00:00+00:00',
                   git_url='https://example.org/user/router.git', dirty=0)
        with patch.object(memory_versions, 'code_version', return_value=ver):
            startup(self.source)
        with patch.object(memory_versions, 'code_version', return_value=dict(ver,commit_hash='b'*40,dirty=1)):
            startup(self.source)
        rows = json.loads(self.cli('--memory-history').stdout)
        self.assertEqual([r['event'] for r in rows], ['validated','validated','migration'])
        self.assertEqual(rows[0]['commit_hash'],'b'*40)
        self.assertEqual(rows[0]['dirty'],1)
        self.assertEqual(rows[-1]['commit_hash'],'a'*40)
        self.assertEqual(rows[-1]['committed_at'],ver['committed_at'])
        self.assertTrue(rows[-1]['recorded_at'].endswith('+00:00'))
        info = json.loads((self.base/rows[-1]['backup']/'migration-code.json').read_text())
        self.assertEqual(info, {k:v for k,v in rows[-1].items() if k!='id'})
        self.assertEqual(memory_versions.history(self.root),rows)
        page = memory_versions.history_page(self.root, event='migration')
        self.assertEqual(page['total'],1)
        item, = page['rows']
        self.assertEqual(item['backup_path'], str(self.base/rows[-1]['backup']))
        self.assertTrue(item['backup_exists'])
        Path(item['backup_path']).rename(self.base/'moved')
        self.assertFalse(memory_versions.history_page(self.root)['rows'][0]['backup_exists'])
        for _ in range(8):
            memory_versions.record(self.root, 'validated')
        self.assertEqual(memory_versions.history_page(self.root, 2)['rows'][0]['event'],'migration')
        self.assertEqual(len(memory_versions.history_page(self.root)['rows']),10)

    def test_remote_sanitizing_and_missing_git(self):
        clean = memory_versions.public_remote
        self.assertEqual(clean('https://user:password@example.org/b.git?token=private#key'),
                         'https://example.org/b.git')
        self.assertEqual(clean('git@example.org:org/b.git'),'ssh://example.org/org/b.git')
        self.assertIsNone(clean('file:///tmp/private'))
        with patch.object(memory_versions,'git',return_value=None):
            self.assertEqual(set(memory_versions.code_version.__wrapped__().values()),{None})

    def test_busy_writer_and_low_disk_abort_without_conversion(self):
        self.db.execute('BEGIN IMMEDIATE')
        with self.assertRaisesRegex(ValueError,'쓰기 잠금'):
            startup(self.source)
        self.db.rollback()
        with patch('reliable_layer.memory_layout.shutil.disk_usage',return_value=SimpleNamespace(free=0)):
            with self.assertRaisesRegex(ValueError,'공간 부족'):
                startup(self.source)
        self.assertFalse(self.root.exists())
        self.assertEqual(self.db.execute('SELECT content FROM explicit_memories').fetchone()[0],'내용')

    def test_active_router_or_bound_port_blocks_migration(self):
        with router_lock(self.source, self.base/'server.pid'):
            self.assertNotEqual(self.cli('--migrate-memory').returncode,0)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            sock.listen()
            self.assertNotEqual(self.cli('--migrate-memory',port=sock.getsockname()[1]).returncode,0)
        self.assertFalse(self.root.exists())

    def test_preflight_reports_missing_shard_without_creating_target(self):
        self.db.execute('CREATE TABLE memory_documents(id,user_id,kind,part,parts,payload)')
        self.db.execute("INSERT INTO memory_documents VALUES('missing','a','memory',0,2,'{}')")
        self.db.commit()
        with self.assertRaisesRegex(ValueError,'분할 파일 누락'):
            check(self.source)
        self.assertFalse(self.root.exists())

    def test_invalid_schema_never_becomes_an_empty_store(self):
        self.db.execute('ALTER TABLE explicit_memories RENAME TO unknown')
        with self.assertRaisesRegex(ValueError,'지원하지 않는'):
            check(self.source)
        self.assertFalse(self.root.exists())
