import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import server_routing as routing
from reliable_layer import memory_layout as layout, memory_startup as startup, memory_versions as versions
from reliable_layer.memory import ExplicitMemoryStore


class StartupLoggingTests(unittest.TestCase):
    def test_startup_version_includes_git_commit_and_timezone_or_fallback(self):
        for commit, date in [('a' * 40, '2027-01-02T16:15:42+09:00'), (None, None)]:
            output = io.StringIO()
            with patch.object(routing, 'now_text', return_value='2027-01-03 09:10:11 KST'), patch.object(versions, 'code_version', return_value={
                    'commit_hash': commit, 'committed_at': date}), redirect_stdout(output):
                routing.show_startup_version()
            self.assertEqual(output.getvalue().strip(),
                             "라우터 시작 시각 · 2027-01-03 09:10:11 KST\n"
                             f"LLM Routing · Python {sys.version.split()[0]} · "
                             f"Git 커밋 {commit or '확인 불가'} · 커밋 날짜 {date or '확인 불가'}")

    def test_schema_fingerprint_detects_actual_source_file_change(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory/'reliable_layer').mkdir()
            module = directory/'reliable_layer/memory.py'
            module.write_text('# version one')
            with patch.object(versions,'APP_DIR',directory):
                first = versions.schema_code_info()
                self.assertEqual(versions.schema_code_info(),first)
                module.write_text('# version two')
                self.assertNotEqual(versions.schema_code_info()['schema_code_hash'],first['schema_code_hash'])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.source = self.base/'explicit_memory.sqlite3'
        self.root = layout.root_for(self.source)
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute('CREATE TABLE explicit_memories(id,user_id,content,metadata_json,created_at,updated_at)')
            db.execute("INSERT INTO explicit_memories VALUES('m','a','원문','{}',1,2)")

    def test_backup_path_completion_and_order_are_visible(self):
        output = io.StringIO()
        with redirect_stdout(output):
            startup.startup(self.source)
        text = output.getvalue()
        backup, = self.base.glob('memory.backup-*')
        self.assertIn(str(backup),text)
        stages = ['구조 검사 시작','구조 검사 통과','구형 백업 시작','구형 백업 완료',
                  '임시 DB 이전 시작','DB 이전 완료','최종 전체 검증 시작','준비 완료',
                  'DB 검사 완료 · 서버 요청 수신 및 Telegram 시작 허용']
        positions = [text.index(stage) for stage in stages]
        self.assertEqual(positions,sorted(positions))
        self.assertTrue((self.root/'schema-check.json').is_file())

    def test_backup_failure_is_visible_and_blocks_migration_and_serving(self):
        output = io.StringIO()
        with redirect_stdout(output), patch.object(layout.shutil,'copy2',side_effect=OSError('disk full')), \
             patch.object(layout,'register') as convert:
            with self.assertRaises(OSError):
                startup.startup(self.source)
        text = output.getvalue()
        self.assertIn('구형 백업 실패',text)
        self.assertIn('시작 차단',text)
        self.assertNotIn('임시 DB 이전 시작',text)
        self.assertNotIn('서버 요청 수신 및 Telegram 시작 허용',text)
        convert.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_full_check_runs_on_same_and_changed_schema_code(self):
        with redirect_stdout(io.StringIO()):
            startup.startup(self.source)
        original = versions.schema_code_info()
        for changed in (False,True):
            info = dict(original, schema_code_hash='f'*64) if changed else original
            output = io.StringIO()
            with redirect_stdout(output), patch.object(versions,'schema_code_info',return_value=info), \
                 patch.object(startup,'check',wraps=startup.check) as check:
                startup.startup(self.source)
            check.assert_called_once_with(self.source.resolve())
            self.assertIn('변경 감지' if changed else '동일 (검사 생략 안 함)',output.getvalue())
            self.assertEqual(json.loads((self.root/'schema-check.json').read_text())['schema_code_hash'],info['schema_code_hash'])
        self.assertEqual(len(list(self.base.glob('memory.backup-*'))),1)

    def test_check_only_and_invalid_layout_do_not_rewrite_checkpoint(self):
        with redirect_stdout(io.StringIO()):
            startup.startup(self.source,check_only=True)
        self.assertFalse(self.root.exists())
        self.assertEqual(list(self.base.glob('memory.backup-*')),[])
        with redirect_stdout(io.StringIO()):
            startup.startup(self.source)
        checkpoint = (self.root/'schema-check.json').read_bytes()
        marker = self.root/'migration.json'
        info = json.loads(marker.read_text())
        info['version'] = 999
        marker.write_text(json.dumps(info))
        with redirect_stdout(io.StringIO()), self.assertRaises(ValueError):
            startup.startup(self.source)
        self.assertEqual((self.root/'schema-check.json').read_bytes(),checkpoint)

    def test_main_never_starts_http_or_telegram_if_db_check_fails(self):
        with patch.object(sys,'argv',['server_routing.py','--host','127.0.0.1','--port','0']), \
             patch.object(routing,'APP_DIR',self.base), patch.object(routing,'MEMORY_DB_PATH',self.source), \
             patch.object(startup,'startup',side_effect=ValueError('bad schema')), \
             patch.object(routing,'serve_router') as serve, patch.object(routing,'get_telegram_bridge') as telegram, \
             redirect_stdout(io.StringIO()):
            self.assertEqual(routing.main(),1)
        serve.assert_not_called()
        telegram.assert_not_called()


if __name__=='__main__':
    unittest.main()
