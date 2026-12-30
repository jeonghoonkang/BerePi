import io
import json
import runpy
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from contextlib import closing, redirect_stdout, contextmanager
from pathlib import Path
from unittest.mock import patch

from reliable_layer import memory_backups as backups, memory_layout as layout
from reliable_layer.legacy_backup_tools import backup_legacy, restore_legacy, migrate_backup
from reliable_layer import legacy_backup_tools as tools
from reliable_layer.memory import ExplicitMemoryStore


class LegacyBackupToolsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.make_legacy('old', '이전 버전 원문')
        if sys.platform == 'win32':
            @contextmanager
            def unlocked(source):
                source = Path(source).resolve()
                source.parent.mkdir(parents=True,exist_ok=True)
                yield source
            locks = patch.object(tools,'offline',side_effect=unlocked)
            locks.start()
            self.addCleanup(locks.stop)
            def exchange(current, staged):
                held = current.with_name(current.name+'.test-held')
                current.rename(held)
                staged.rename(current)
                held.rename(staged)
            mock = patch.object(backups,'_exchange',side_effect=exchange)
            mock.start()
            self.addCleanup(mock.stop)

    def make_legacy(self, name, content):
        source = self.root/name/'explicit_memory.sqlite3'
        source.parent.mkdir()
        with closing(sqlite3.connect(source)) as db, db:
            db.execute('CREATE TABLE explicit_memories(id,user_id,content,metadata_json,created_at,updated_at)')
            db.execute('INSERT INTO explicit_memories VALUES(?,?,?,?,?,?)',('id','person',content,'{"kind":"todo"}',1,2))
        return source

    def test_backup_does_not_migrate_source_and_preserves_schema(self):
        output = self.root/'backup.zip'
        result = backup_legacy(self.source,output)
        self.assertEqual(result['memory_count'],1)
        self.assertTrue(result['created'])
        self.assertFalse(layout.root_for(self.source).exists())
        with closing(sqlite3.connect(self.source)) as db:
            self.assertEqual(db.execute('SELECT content FROM explicit_memories').fetchone()[0],'이전 버전 원문')
        with zipfile.ZipFile(output) as archive:
            self.assertTrue(any(name.endswith('/legacy-backup.json') for name in archive.namelist()))
        with self.assertRaises(ValueError):
            backup_legacy(self.source,output)

    def test_restore_old_schema_automatically_backs_up_replaced_old_db(self):
        output = self.root/'backup.zip'
        backup_legacy(self.source,output)
        target = self.make_legacy('restore-old','현재 원문')
        result = restore_legacy(output,target)
        self.assertFalse(layout.root_for(target).exists())
        with closing(sqlite3.connect(target)) as db:
            self.assertEqual(db.execute('SELECT content FROM explicit_memories').fetchone()[0],'이전 버전 원문')
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_documents'").fetchone())
        automatic = Path(result['automatic_backup']['backup'])
        self.assertTrue(automatic.is_file())
        restore_legacy(automatic,target)
        with closing(sqlite3.connect(target)) as db:
            self.assertEqual(db.execute('SELECT content FROM explicit_memories').fetchone()[0],'현재 원문')

    def test_migrate_old_backup_to_current_layout_without_modifying_old_source(self):
        output = self.root/'backup.zip'
        backup_legacy(self.source,output)
        target = self.root/'new'/'explicit_memory.sqlite3'
        result = migrate_backup(output,target)
        self.assertEqual(result['format'],'current')
        self.assertTrue((layout.root_for(target)/'index.sqlite3').is_file())
        self.assertEqual(ExplicitMemoryStore(target).list_for_user('person')[0]['content'],'이전 버전 원문')
        with closing(sqlite3.connect(self.source)) as db:
            self.assertEqual(db.execute('SELECT content FROM explicit_memories').fetchone()[0],'이전 버전 원문')

    def test_old_restore_refuses_current_layout_and_unrelated_files(self):
        output = self.root/'backup.zip'
        backup_legacy(self.source,output)
        target = self.make_legacy('unrelated','현재')
        (target.parent/'important.txt').write_text('keep')
        with self.assertRaises(ValueError):
            restore_legacy(output,target)
        self.assertEqual((target.parent/'important.txt').read_text(),'keep')
        current = self.root/'current'/'explicit_memory.sqlite3'
        ExplicitMemoryStore(current).remember('a','새 규격')
        with self.assertRaises(ValueError):
            restore_legacy(output,current)
        self.assertEqual(ExplicitMemoryStore(current).list_for_user('a')[0]['content'],'새 규격')

    def test_migrate_backup_over_existing_legacy_target_keeps_pre_restore_backup(self):
        output = self.root/'backup.zip'
        backup_legacy(self.source,output)
        target = self.make_legacy('existing-legacy','현재 구형 메모')
        result = migrate_backup(output,target)
        self.assertEqual(ExplicitMemoryStore(target).list_for_user('person')[0]['content'],'이전 버전 원문')
        backups.restore(target,result['automatic_backup']['id'])
        self.assertEqual(ExplicitMemoryStore(target).list_for_user('person')[0]['content'],'현재 구형 메모')

    def test_tampered_legacy_payload_fails_before_target_is_created(self):
        output = self.root/'backup.zip'
        backup_legacy(self.source,output)
        changed = self.root/'changed.zip'
        with zipfile.ZipFile(output) as src, zipfile.ZipFile(changed,'w') as dest:
            for entry in src.infolist():
                data = src.read(entry)
                if entry.filename.endswith('/legacy-backup.json'):
                    info = json.loads(data)
                    info['checksum'] = 'invalid'
                    data = json.dumps(info).encode()
                dest.writestr(entry,data)
        target = self.root/'new'/'explicit_memory.sqlite3'
        with self.assertRaises(ValueError):
            migrate_backup(changed,target)
        self.assertFalse(layout.root_for(target).exists())

    def test_three_cli_files_show_help_without_mutating_data(self):
        util = Path(__file__).parent/'util'
        for name in ('backup_legacy_db.py','restore_legacy_db.py','migrate_legacy_backup.py'):
            with self.subTest(name=name), patch.object(sys,'argv',[name,'--help']), redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as result:
                runpy.run_path(str(util/name),run_name='__main__')
            self.assertEqual(result.exception.code,0)

    def test_three_cli_entrypoints_execute_end_to_end(self):
        util = Path(__file__).parent/'util'
        def execute(name, args):
            output = io.StringIO()
            with patch.object(sys,'argv',[name,*map(str,args)]), redirect_stdout(output), self.assertRaises(SystemExit) as result:
                runpy.run_path(str(util/name),run_name='__main__')
            self.assertEqual(result.exception.code,0)
            return json.loads(output.getvalue())
        archive = self.root/'cli-backup.zip'
        result = execute('backup_legacy_db.py',['--source',self.source,'--output',archive,'--server-stopped'])
        self.assertEqual(result['memory_count'],1)
        target = self.root/'cli-old'/'explicit_memory.sqlite3'
        result = execute('restore_legacy_db.py',['--backup',archive,'--source',target,'--yes','--server-stopped'])
        self.assertEqual(result['format'],'legacy')
        with closing(sqlite3.connect(target)) as db:
            self.assertEqual(db.execute('SELECT content FROM explicit_memories').fetchone()[0],'이전 버전 원문')
        current = self.root/'cli-new'/'explicit_memory.sqlite3'
        result = execute('migrate_legacy_backup.py',['--backup',archive,'--source',current,'--yes','--server-stopped'])
        self.assertEqual(result['format'],'current')
        self.assertEqual(ExplicitMemoryStore(current).list_for_user('person')[0]['content'],'이전 버전 원문')


if __name__=='__main__':
    unittest.main()
