import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from photo_memory import PhotoMemory
from reliable_layer.memory import ExplicitMemoryStore
from reliable_layer.memory_layout import owner_dir
from reliable_layer import memory_layout as layout, memory_versions

IMAGE = b'\xff\xd8\xfforiginal'


class MemoryLayoutTests(unittest.TestCase):
    def make_single_legacy(self):
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute('CREATE TABLE explicit_memories(id,user_id,content,metadata_json,created_at,updated_at)')
            db.execute("INSERT INTO explicit_memories VALUES('m','owner','기존 원문','{}',1,2)")

    def test_legacy_backup_is_complete_before_first_migration_operation(self):
        self.make_single_legacy()
        original = self.source.read_bytes()
        register = layout.register
        observed = []
        def checked_register(root, parts):
            backups = list(self.base.glob('memory.backup-*'))
            self.assertEqual(len(backups),1)
            backup = backups[0]
            self.assertEqual((backup/self.source.name).read_bytes(),original)
            self.assertTrue((backup/'migration-code.json').is_file())
            self.assertFalse(self.root.exists())
            observed.append(backup)
            return register(root,parts)
        with patch.object(layout,'register',side_effect=checked_register):
            store = ExplicitMemoryStore(self.source)
        self.assertTrue(observed)
        self.assertEqual(store.list_for_user('owner')[0]['content'],'기존 원문')
        self.assertEqual(self.source.read_bytes(),original)
        self.assertEqual(json.loads((observed[0]/'migration-code.json').read_text()),
                         {key:value for key,value in memory_versions.history(self.root)[0].items() if key!='id'})

    def test_backup_copy_or_metadata_failure_never_starts_migration(self):
        self.make_single_legacy()
        original = self.source.read_bytes()
        for target in ('copy2','write_backup_info'):
            with self.subTest(target=target):
                module = layout.shutil if target=='copy2' else memory_versions
                with patch.object(module,target,side_effect=OSError('backup failed')), \
                     patch.object(layout,'register') as register, \
                     patch.object(ExplicitMemoryStore,'_migrate_legacy') as migrate:
                    with self.assertRaises(OSError):
                        ExplicitMemoryStore(self.source)
                    register.assert_not_called()
                    migrate.assert_not_called()
                self.assertFalse(self.root.exists())
                self.assertEqual(list(self.base.glob('memory.backup-*')),[])
                self.assertEqual(list(self.base.glob('.pre-migration-backup-*')),[])
                self.assertEqual(self.source.read_bytes(),original)

    def test_migration_failure_retains_the_completed_pre_migration_backup(self):
        self.make_single_legacy()
        original = self.source.read_bytes()
        with patch.object(layout,'register',side_effect=ValueError('migration failed')):
            with self.assertRaises(ValueError):
                ExplicitMemoryStore(self.source)
        backup, = self.base.glob('memory.backup-*')
        self.assertEqual((backup/self.source.name).read_bytes(),original)
        self.assertTrue((backup/'migration-code.json').exists())
        self.assertFalse(self.root.exists())
        self.assertEqual(self.source.read_bytes(),original)

    def test_corrupt_backup_copy_aborts_before_migration_stage(self):
        self.make_single_legacy()
        original = self.source.read_bytes()
        def corrupt_copy(source, target):
            Path(target).write_bytes(b'broken backup')
        with patch.object(layout.shutil,'copy2',side_effect=corrupt_copy), \
             patch.object(layout,'register') as register:
            with self.assertRaisesRegex(ValueError,'사본 검증'):
                ExplicitMemoryStore(self.source)
            register.assert_not_called()
        self.assertFalse(self.root.exists())
        self.assertEqual(list(self.base.glob('memory.backup-*')),[])
        self.assertEqual(self.source.read_bytes(),original)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.source = self.base/'explicit_memory.sqlite3'
        self.root = self.base/'memory'

    def test_previous_flat_layout_with_card_is_backed_up_and_migrated_once(self):
        old = self.base/('explicit_memory.category-'+ 'a'*64 + '.sqlite3')
        image = '1'*32 + '.jpg'
        owner = 'telegram:123:45:45:0'
        card = dict(name='홍길동',company='회사',title='이사',phone='010',email='',address='')
        doc = dict(content='홍길동 이사',created_at=11,updated_at=12,
                   metadata=dict(kind='photo_ocr',category_path=['명함'],image_id=image,business_card=card))
        with closing(sqlite3.connect(old)) as db, db:
            db.execute('CREATE TABLE business_cards (memory_id, user_id, name)')
            db.execute('INSERT INTO business_cards VALUES (?,?,?)',('m',owner,card['name']))
            db.execute('CREATE TABLE memory_documents (id,kind,user_id,part,parts,payload)')
            db.execute("INSERT INTO memory_documents VALUES ('m','memory',?,0,1,?)",(owner,json.dumps(doc).encode()))
        user = owner_dir(owner)
        album = self.base/'explicit_memory_photos'/user
        album.mkdir(parents=True)
        (album/image).write_bytes(IMAGE)
        (album/(image+'.000000.txt')).write_text(doc['content'])
        (album/(image+'.meta.json')).write_text(json.dumps(dict(owner=owner,image_id=image,memory_id='m',
                                                                 created_at=11,text_bytes=len(doc['content'].encode()))))
        with patch('reliable_layer.memory_layout.copy_photos',side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                ExplicitMemoryStore(self.source)
        self.assertFalse(self.root.exists())
        self.assertTrue(old.exists())
        self.assertEqual(len(list(self.base.glob('memory.backup-*'))),1)
        original = old.read_bytes()
        photos = PhotoMemory(self.source)
        self.assertEqual(photos.path(owner,image), self.root/'명함/images'/user/image)
        self.assertFalse(photos.path('other',image).exists())
        self.assertEqual((self.root/'명함/ocr'/user/(image+'.000000.txt')).read_text(),doc['content'])
        self.assertTrue((self.root/'명함/metadata'/user/(image+'.meta.json')).exists())
        self.assertEqual(photos.search(owner,'명함')[0]['id'],'m')
        with closing(sqlite3.connect(self.root/'명함/memory.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT name FROM business_cards').fetchone(),('홍길동',))
        backup = self.base/json.loads((self.root/'migration.json').read_text())['backup']
        self.assertEqual((backup/old.name).read_bytes(),original)
        self.assertEqual((backup/'explicit_memory_photos'/user/image).read_bytes(),IMAGE)
        photos.delete_ocr(owner,'m')
        self.assertEqual(ExplicitMemoryStore(self.source).list_for_user(owner)[0]['content'],'')
        self.assertEqual(len(list(self.base.glob('memory.backup-*'))),2)

    def test_incomplete_shard_does_not_publish(self):
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute('CREATE TABLE memory_documents (id,kind,user_id,part,parts,payload)')
            db.execute("INSERT INTO memory_documents VALUES ('m','memory','owner',0,2,?)",(b'{}',))
        with self.assertRaisesRegex(ValueError,'누락'):
            ExplicitMemoryStore(self.source)
        self.assertTrue(self.source.exists())
        self.assertFalse(self.root.exists())

    def test_nested_shards_index_and_quotas(self):
        store = ExplicitMemoryStore(self.source)
        meta = {'category_path':['업무','출장']}
        content = '가'*760000
        store.remember('a',content,meta)
        sub = self.root/'업무/출장'
        self.assertTrue((sub/'memory.part-000001.sqlite3').exists())
        self.assertTrue(all(path.stat().st_size <= 2097152 for path in store.files()))
        self.assertEqual(ExplicitMemoryStore(self.source).list_for_user('a')[0]['content'],content)
        with closing(sqlite3.connect(self.root/'index.sqlite3')) as db:
            self.assertEqual(db.execute("SELECT directory FROM categories WHERE category='업무/출장'").fetchone(),('업무/출장',))
        store.save_category_limits(dict(category_path=meta['category_path'],max_count=1,max_bytes=0))
        with self.assertRaisesRegex(ValueError,'한도'):
            store.remember('b','new',meta)
        store.remember('b','new',dict(category_path=['업무','회의']))
        self.assertEqual(len(store.list_for_user('b')),1)
        with self.assertRaises(ValueError):
            store.remember('a','bad',dict(category_path=['..']))
        self.assertTrue((self.root/'settings.json').is_file())

    def test_usage_across_owners_shards_and_original_deletion(self):
        from memory_management import memory_action
        photos = PhotoMemory(self.source, chunk_bytes=4)
        store = ExplicitMemoryStore(self.source)
        store.remember('a','parent',{'category_path':['업무']})
        store.remember('b','x'*2200000,{'category_path':['업무','출장']})
        store.save_category_limits(dict(category_path=['업무','출장'],max_count=2,max_bytes=3000000))
        store.save_category_limits(dict(category_path=['예정'],max_count=5,max_bytes=0))
        image = photos.save_image('a',IMAGE)
        mid = photos.remember('a',image,'출장','기억해 업무/출장')
        rows = {row['category']:row for row in store.category_usage()}
        self.assertEqual(rows['']['count'],0)
        self.assertEqual(rows['예정']['db_files'],[])
        self.assertFalse((store.root/'예정').exists())
        self.assertEqual(rows['업무']['count'],1)
        self.assertEqual(rows['업무']['image_bytes'],0)
        sub = rows['업무/출장']
        self.assertEqual((sub['count'],sub['max_count'],sub['max_bytes']),(2,2,3000000))
        self.assertGreater(len(sub['db_files']),1)
        self.assertEqual(sub['db_bytes'],sum(Path(p).stat().st_size for p in sub['db_files']))
        self.assertEqual(sub['image_bytes'],len(IMAGE))
        self.assertEqual(sub['ocr_bytes'],6)
        self.assertGreater(sub['metadata_bytes'],0)
        self.assertEqual(sub['used_bytes'],2200006+len(IMAGE))
        self.assertEqual(sub['total_bytes'],sub['db_bytes']+len(IMAGE)+6+sub['metadata_bytes'])
        memory_action(self.source, dict(action='delete_photo_original', user_id='a', memory_id=mid, confirmed=True))
        updated = next(r for r in store.category_usage() if r['category']=='업무/출장')
        self.assertEqual((updated['count'],updated['image_bytes'],updated['ocr_bytes']),(2,0,6))
        self.assertEqual(updated['used_bytes'],2200006)

    def test_photo_bytes_and_edit_limits(self):
        photos = PhotoMemory(self.source)
        store = ExplicitMemoryStore(self.source)
        store.save_category_limits(dict(category_path=['명함'],max_count=0,max_bytes=len(IMAGE)+3))
        image = photos.save_image('a', IMAGE)
        photos.remember('a',image,'김','기억해 명함')
        with self.assertRaisesRegex(ValueError,'한도'):
            store.remember('b','1',dict(category_path=['명함']))
        key = store.remember('b','move')
        with self.assertRaisesRegex(ValueError,'한도'):
            store.edit_text('b',key,'move','move',change_category=True,category_path=['명함'])
        self.assertEqual(store.list_for_user('b')[0]['content'],'move')
        self.assertEqual(photos.path('a',image).read_bytes(),IMAGE)
