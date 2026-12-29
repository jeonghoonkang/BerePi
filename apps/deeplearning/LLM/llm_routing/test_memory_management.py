import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import server_routing as routing
from memory_management import memory_page, memory_action
from reliable_layer.memory import ExplicitMemoryStore


class MemoryManagementTests(unittest.TestCase):
    def test_parent_with_only_children_is_selectable_and_rename_preserves_suffix(self):
        store = ExplicitMemoryStore(self.path)
        for path in (['업무','출장'], ['업무','보고서'], ['업무외'], ['업무외','출장']):
            store.remember('a','본문',{'kind':'todo','category_path':path})
        page = memory_page(self.path,'a',browse=True,category='업무')
        self.assertEqual(page['total_count'],2)
        self.assertIn({'name':'업무','count':2}, page['categories'])
        payload = {'user_id':'a','source_category':'업무','target_category':'회사'}
        preview = memory_action(self.path,{**payload,'action':'rename_category_preview'})
        self.assertEqual(preview['child_count'],2)
        memory_action(self.path,{**payload,'action':'rename_category','confirmed':True,'signature':preview['signature']})
        paths = [row['metadata']['category_path'] for row in store.list_for_user('a',None)]
        self.assertIn(['회사','출장'], paths)
        self.assertIn(['회사','보고서'], paths)
        self.assertIn(['업무외'], paths)
        self.assertIn(['업무외','출장'], paths)
        self.assertEqual(memory_page(self.path,'a',browse=True,category='업무')['total_count'],0)

    def test_descendant_destination_merge_requires_fresh_preview(self):
        store = ExplicitMemoryStore(self.path)
        store.remember('a','출장',{'kind':'todo','category_path':['업무','출장']})
        payload = {'user_id':'a','source_category':'업무','target_category':'회사'}
        preview = memory_action(self.path,{**payload,'action':'rename_category_preview'})
        self.assertFalse(preview['merging'])
        store.remember('a','이미 있는 출장',{'kind':'todo','category_path':['회사','출장']})
        with self.assertRaises(ValueError):
            memory_action(self.path,{**payload,'action':'rename_category','confirmed':True,'signature':preview['signature']})
        preview = memory_action(self.path,{**payload,'action':'rename_category_preview'})
        self.assertTrue(preview['merging'])
        memory_action(self.path,{**payload,'action':'rename_category','confirmed':True,'signature':preview['signature']})
        self.assertEqual(memory_page(self.path,'a',browse=True,category='회사/출장')['total_count'],2)

    def test_parent_rename_rejects_three_levels_and_leaf_rename_stays_local(self):
        store = ExplicitMemoryStore(self.path)
        mid = store.remember('a','출장',{'kind':'todo','category_path':['업무','출장']})
        store.remember('a','보고서',{'kind':'todo','category_path':['업무','보고서']})
        with self.assertRaises(ValueError):
            memory_action(self.path,{'user_id':'a','action':'rename_category_preview',
                'source_category':'업무','target_category':'회사/업무'})
        payload = {'user_id':'a','source_category':'업무/출장','target_category':'회사/출장'}
        preview = memory_action(self.path,{**payload,'action':'rename_category_preview'})
        self.assertEqual(preview['count'],1)
        self.assertEqual(preview['child_count'],0)
        memory_action(self.path,{**payload,'action':'rename_category','confirmed':True,'signature':preview['signature']})
        self.assertEqual(next(row for row in store.list_for_user('a',None) if row['id']==mid)['metadata']['category_path'],['회사','출장'])
        self.assertEqual(memory_page(self.path,'a',browse=True,category='업무/보고서')['total_count'],1)

    def test_rename_category_all_pages_descendants_and_owner_scope(self):
        store = ExplicitMemoryStore(self.path)
        ids = [store.remember('a', f'원문 {i}', {'kind':'todo','category_path':['논문']}) for i in range(26)]
        store.mark_content_deletion('a', ids[0])
        other = store.remember('b', '다른 사용자', {'kind':'todo','category_path':['논문']})
        child = store.remember('a', '하위 분류', {'kind':'todo','category_path':['논문','초안']})
        before = {row['id']:row for row in store.list_for_user('a', None)}
        payload = {'user_id':'a','source_category':'논문','target_category':'연구'}
        preview = memory_action(self.path, {**payload,'action':'rename_category_preview'})
        self.assertEqual(preview['count'], 27)
        self.assertEqual(preview['owner_count'], 1)
        result = memory_action(self.path, {**payload,'action':'rename_category','confirmed':True,'signature':preview['signature']})
        self.assertEqual(result['count'], 27)
        for row in store.list_for_user('a', None):
            self.assertEqual(row['content'], before[row['id']]['content'])
            self.assertEqual(row['created_at'], before[row['id']]['created_at'])
            self.assertEqual(row['metadata']['category_path'], ['연구','초안'] if row['id']==child else ['연구'])
        self.assertEqual(store.list_for_user('b', None)[0]['id'], other)
        self.assertEqual(store.list_for_user('b', None)[0]['metadata']['category_path'], ['논문'])
        self.assertEqual(memory_page(self.path,'a',browse=True,category='연구')['total_count'], 27)
        self.assertTrue(next(row for row in store.list_for_user('a',None) if row['id']==ids[0])['metadata']['pending_content_delete'])

    def test_rename_preview_detects_changes_and_can_merge_all_owners(self):
        store = ExplicitMemoryStore(self.path)
        store.remember('a','첫째',{'kind':'todo','category_path':['논문']})
        payload = {'source_category':'논문','target_category':'연구'}
        preview = memory_action(self.path,{**payload,'action':'rename_category_preview'})
        self.assertFalse(preview['merging'])
        store.remember('b','기존 대상',{'kind':'todo','category_path':['연구']})
        with self.assertRaises(ValueError):
            memory_action(self.path,{**payload,'action':'rename_category','confirmed':True,'signature':preview['signature']})
        preview = memory_action(self.path,{**payload,'action':'rename_category_preview'})
        self.assertTrue(preview['merging'])
        with self.assertRaises(ValueError):
            memory_action(self.path,{**payload,'action':'rename_category','signature':preview['signature']})
        memory_action(self.path,{**payload,'action':'rename_category','confirmed':True,'signature':preview['signature']})
        self.assertEqual(memory_page(self.path,'',browse=True,category='연구')['total_count'],2)

    def test_rename_rejects_invalid_names_and_different_target_after_preview(self):
        store = ExplicitMemoryStore(self.path)
        store.remember('a','본문',{'kind':'todo','category_path':['논문']})
        payload = {'user_id':'a','source_category':'논문','target_category':'연구'}
        preview = memory_action(self.path,{**payload,'action':'rename_category_preview'})
        for name in ('', '미분류', '논문', '연구/논문/초안', '연구 논문', None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                memory_action(self.path,{**payload,'action':'rename_category_preview','target_category':name})
        with self.assertRaises(ValueError):
            memory_action(self.path,{**payload,'action':'rename_category','target_category':'다른분류',
                                     'confirmed':True,'signature':preview['signature']})
        self.assertEqual(store.list_for_user('a',None)[0]['metadata']['category_path'],['논문'])

    def test_one_and_two_level_categories_coexist_in_web_edit_and_filter(self):
        store = ExplicitMemoryStore(self.path)
        mid = store.remember('a', '메모', {'kind':'todo'})
        for category, expected in [('논문', ['논문']), ('연구/논문', ['연구','논문'])]:
            row = store.list_for_user('a', None)[0]
            memory_action(self.path, {'action':'edit_text','user_id':'a','memory_id':mid,
                'content':row['content'],'expected_content':row['content'],
                'expected_updated_at':row['updated_at'],'category':category})
            self.assertEqual(store.list_for_user('a', None)[0]['metadata']['category_path'], expected)
            page = memory_page(self.path, 'a', browse=True, category=category)
            self.assertEqual(page['total_count'], 1)
            self.assertEqual(page['items'][0]['category_label'], category)
        self.assertEqual(memory_page(self.path, 'a', browse=True, category='논문')['total_count'], 0)
    def test_edit_existing_memory_category_and_return_to_uncategorized(self):
        store = ExplicitMemoryStore(self.path)
        mid = store.remember('a', '기존 메모', {'kind':'todo'})
        store.mark_content_deletion('a', mid)
        before = store.list_for_user('a', None)[0]
        request = {'action':'edit_text','user_id':'a','memory_id':mid,'content':'기존 메모',
                   'expected_content':'기존 메모','expected_updated_at':before['updated_at'],'category':'업무/출장'}
        memory_action(self.path, request)
        row = store.list_for_user('a', None)[0]
        self.assertEqual(row['metadata']['category_path'], ['업무','출장'])
        self.assertTrue(row['metadata']['pending_content_delete'])
        self.assertEqual(row['id'], mid)
        self.assertEqual(row['created_at'], before['created_at'])
        self.assertEqual(memory_page(self.path, 'a', browse=True, category='업무/출장')['total_count'], 1)
        with self.assertRaises(ValueError):
            memory_action(self.path, {**request,'category':'개인/건강'})
        memory_action(self.path, {**request,'category':'','expected_updated_at':row['updated_at']})
        self.assertNotIn('category_path', store.list_for_user('a', None)[0]['metadata'])
        self.assertEqual(memory_page(self.path, 'a', browse=True, category='미분류')['total_count'], 1)

    def test_category_edit_rejects_invalid_input_without_changing_content(self):
        store = ExplicitMemoryStore(self.path)
        mid = store.remember('a', '원본', {'kind':'todo','category_path':['업무','출장']})
        for category in ('미분류', '/출장', '업무/', '업무/출장/호텔', '업무/출장 추가', None, [], '../출장'):
            with self.subTest(category=category), self.assertRaises(ValueError):
                memory_action(self.path, {'action':'edit_text','user_id':'a','memory_id':mid,
                    'content':'덮어쓰기','expected_content':'원본','category':category})
        row = store.list_for_user('a', None)[0]
        self.assertEqual(row['content'], '원본')
        self.assertEqual(row['metadata']['category_path'], ['업무','출장'])
        memory_action(self.path, {'action':'edit_text','user_id':'a','memory_id':mid,
            'content':'내용만 수정','expected_content':'원본'})
        self.assertEqual(store.list_for_user('a', None)[0]['metadata']['category_path'], ['업무','출장'])

    def test_category_filter_legacy_owner_pagination_and_scoped_deletion(self):
        from memory_commands import handle_memory_command
        for index in range(26):
            handle_memory_command({'user_id':'a','prompt':f'기억해 분류 업무/출장 출장 {index}'}, self.path)
        store = ExplicitMemoryStore(self.path)
        old = store.remember('a', '기존 메모', {'kind':'todo'})
        handle_memory_command({'user_id':'b','prompt':'기억해 분류 개인/건강 다른 사용자'}, self.path)
        page = memory_page(self.path, 'a', browse=True, category='업무/출장')
        self.assertEqual(page['total_count'], 26)
        self.assertEqual(page['total_pages'], 2)
        self.assertEqual(len(page['items']), 25)
        self.assertEqual({row['name'] for row in page['categories']}, {'업무','업무/출장','미분류'})
        legacy = memory_page(self.path, 'a', browse=True, category='미분류')
        self.assertEqual([item['id'] for item in legacy['items']], [old])
        self.assertNotIn('category_path', store.list_for_user('a', None)[0]['metadata'])
        marked = page['items'][0]['id']
        store.mark_content_deletion('a', marked)
        store.mark_content_deletion('a', old)
        result = memory_action(self.path, {'action':'delete_pending_content','user_id':'a',
                                          'category':'업무/출장','confirmed':True})
        self.assertEqual(result['deleted_count'], 1)
        self.assertEqual(memory_page(self.path, 'a', browse=True, category='미분류')['total_count'], 1)
        self.assertEqual(memory_page(self.path, '', browse=True, category='개인/건강')['total_count'], 1)

    def test_raw_memory_view_preserves_text_and_owner_without_summary(self):
        store = ExplicitMemoryStore(self.path)
        store.remember('a', '<script>원문</script>\n**요약하지 않은 내용**', {'kind': 'todo'})
        store.remember('b', '다른 사용자 비밀', {'kind': 'todo'})
        result = memory_action(self.path, {'action': 'raw', 'user_id': 'a'})
        self.assertIn('<script>원문</script>\n**요약하지 않은 내용**', result['response'])
        self.assertNotIn('다른 사용자 비밀', result['response'])
        self.assertEqual(result['llm_dispatch_count'], 0)
        self.assertFalse(result['memory']['requires_summary'])
        self.assertIn('기억한 할 일이 없습니다', memory_action(self.path, {'action': 'raw', 'user_id': 'empty'})['response'])
        html = routing.INDEX_HTML
        self.assertIn('원본DB 기억내용 보기', html)
        self.assertIn('id="memory_raw_output"', html)
        self.assertIn('id="memory_summary_output"', html)
        self.assertIn("document.getElementById('memory_raw_output').textContent", html)

    def test_pending_deletions_follow_all_normal_items_across_pages(self):
        store = ExplicitMemoryStore(self.path)
        ids = [store.remember('a', f'항목 {index}', {'kind': 'todo'}) for index in range(28)]
        # Mark the newest items so the pre-existing date order would put them first.
        for mid in ids[-2:]:
            store.mark_content_deletion('a', mid)
        before = store.admin_snapshot('a')['items']
        expected = [row['id'] for row in before if not row['metadata'].get('pending_content_delete')]
        expected += [row['id'] for row in before if row['metadata'].get('pending_content_delete')]
        first = memory_page(self.path, 'a', 1, browse=True)
        last = memory_page(self.path, 'a', 2, browse=True)
        rows = first['items'] + last['items']
        self.assertEqual([row['id'] for row in rows], expected)
        self.assertFalse(any(row['metadata'].get('pending_content_delete') for row in first['items']))
        self.assertTrue(all(row['metadata'].get('pending_content_delete') for row in last['items'][-2:]))
        pending = memory_page(self.path, 'a', browse=True, kind='pending')
        self.assertEqual(pending['total_count'], 2)

    def test_edit_text_persists_id_metadata_and_checks_stale_input(self):
        store = ExplicitMemoryStore(self.path)
        mid = store.remember('a', '지급신청. 오사카호텔', {'kind': 'todo'})
        store.mark_content_deletion('a', mid)
        before = store.list_for_user('a', None)[0]
        memory_action(self.path, {'action': 'edit_text', 'user_id': 'a', 'memory_id': mid,
                                 'content': '지급신청 완료\n오사카호텔 확인', 'expected_content': before['content']})
        after = ExplicitMemoryStore(self.path).list_for_user('a', None)[0]
        self.assertEqual(after['id'], mid)
        self.assertEqual(after['created_at'], before['created_at'])
        self.assertEqual(after['metadata'], before['metadata'])
        self.assertEqual(after['content'], '지급신청 완료\n오사카호텔 확인')
        for owner, text, expected in [('a', '재수정', before['content']), ('b', '변경', after['content']),
                                      ('a', '  ', after['content'])]:
            with self.subTest(owner=owner, text=text), self.assertRaises(ValueError):
                memory_action(self.path, {'action': 'edit_text', 'user_id': owner, 'memory_id': mid,
                                         'content': text, 'expected_content': expected})
        self.assertEqual(store.list_for_user('a', None)[0]['content'], after['content'])

    def test_edit_text_enforces_total_limit_without_losing_original(self):
        store = ExplicitMemoryStore(self.path)
        mid = store.remember('a', 'old', {'kind': 'todo'})
        store.save_limits({'max_file_bytes': 2097152, 'total_text_bytes': 3})
        with self.assertRaises(ValueError):
            memory_action(self.path, {'action': 'edit_text', 'user_id': 'a', 'memory_id': mid,
                                     'content': 'larger', 'expected_content': 'old'})
        self.assertEqual(store.list_for_user('a', None)[0]['content'], 'old')

    def test_pending_marks_persist_and_only_marked_scoped_content_is_deleted(self):
        from photo_memory import PhotoMemory
        store = ExplicitMemoryStore(self.path)
        first = store.remember('a', '삭제 예정 할 일')
        untouched = store.remember('a', '유지할 할 일')
        other = store.remember('b', '다른 사용자')
        for owner, mid in [('a', first), ('b', other)]:
            memory_action(self.path, {'action': 'mark_content_deletion', 'user_id': owner, 'memory_id': mid})
        items = memory_page(self.path, '', browse=True, kind='pending')
        self.assertEqual(items['total_count'], 2)
        self.assertEqual(ExplicitMemoryStore(self.path).list_for_user('a', None)[0]['content'], '삭제 예정 할 일')
        with self.assertRaises(ValueError):
            memory_action(self.path, {'action': 'delete_pending_content'})
        result = memory_action(self.path, {'action': 'delete_pending_content', 'user_id': 'a', 'confirmed': True})
        self.assertEqual(result['deleted_count'], 1)
        self.assertEqual([row['id'] for row in store.list_for_user('a', None)], [untouched])
        self.assertEqual(len(store.list_for_user('b', None)), 1)

    def test_pending_photo_deletes_ocr_only_and_type_filter_is_respected(self):
        from photo_memory import PhotoMemory
        photos = PhotoMemory(self.path, chunk_bytes=8)
        image = photos.save_image('a', b'\xff\xd8\xffimage')
        mid = photos.remember('a', image, 'OCR content')
        memory_action(self.path, {'action': 'mark_content_deletion', 'user_id': 'a', 'memory_id': mid})
        result = memory_action(self.path, {'action': 'delete_pending_content', 'confirmed': True, 'kind': 'text'})
        self.assertEqual(result['deleted_count'], 0)
        self.assertTrue(photos.path('a', image).is_file())
        result = memory_action(self.path, {'action': 'delete_pending_content', 'confirmed': True, 'kind': 'photo'})
        self.assertEqual(result['deleted_count'], 1)
        self.assertTrue(photos.path('a', image).is_file())
        row = ExplicitMemoryStore(self.path).list_for_user('a', None)[0]
        self.assertTrue(row['metadata']['ocr_deleted'])
        self.assertFalse(row['metadata'].get('pending_content_delete'))
        self.assertEqual(memory_page(self.path, '', browse=True, kind='pending')['total_count'], 0)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "memory.sqlite3"

    def test_filtered_content_deletion_preserves_photo(self):
        from photo_memory import PhotoMemory
        photos = PhotoMemory(self.path, chunk_bytes=8)
        image = photos.save_image('a', b'\xff\xd8\xffimage')
        mid = photos.remember('a', image, 'OCR content')
        store = ExplicitMemoryStore(self.path)
        for n in range(26):
            tid = store.remember('b', str(n))
        self.assertEqual(memory_page(self.path, '', browse=True, kind='photo')['items'][0]['id'], mid)
        self.assertEqual(memory_page(self.path, '', browse=True, kind='text')['total_count'], 26)
        body = dict(action='delete_selected_content', user_id='a', memory_id=mid)
        with self.assertRaises(ValueError):
            memory_action(self.path, body)
        memory_action(self.path, dict(body, confirmed=True))
        self.assertEqual(photos.search('a','content'), [])
        self.assertEqual(photos.search('a','')[0]['content'], '')
        self.assertTrue(photos.path('a',image).exists())
        self.assertFalse(list(photos.root.glob('**/ocr/*/*.txt')))
        memory_action(self.path, dict(body, confirmed=True, user_id='b', memory_id=tid))
        self.assertEqual(memory_page(self.path, 'b')['total_count'],25)

    def test_admin_photo_preview_and_download(self):
        import http.client
        import threading
        from http.server import ThreadingHTTPServer
        from photo_memory import PhotoMemory
        photos = PhotoMemory(self.path)
        content = b'\x89PNG\r\n\x1a\noriginal'
        image = photos.save_image('a', content)
        mid = photos.remember('a', image, 'OCR')
        def get(owner='a', download=0):
            conn = http.client.HTTPConnection(*server.server_address, timeout=3)
            conn.request('GET', f'/api/memories/photo?user_id={owner}&memory_id={mid}&download={download}')
            response = conn.getresponse()
            body = response.read()
            conn.close()
            return response.status, response.headers, body
        with ThreadingHTTPServer(('127.0.0.1', 0), routing.RoutingHandler) as server, patch.object(
                routing, 'MEMORY_DB_PATH', self.path), patch.object(routing.RoutingHandler, 'is_authenticated') as auth:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                auth.return_value = False
                self.assertEqual(get()[0], 401)
                auth.return_value = True
                self.assertEqual(get('b')[0], 404)
                for mode, disposition in enumerate(('inline', 'attachment')):
                    status, headers, body = get(download=mode)
                    self.assertEqual((status, body), (200, content))
                    self.assertEqual(headers['Content-Type'], 'image/png')
                    self.assertTrue(headers['Content-Disposition'].startswith(disposition))
                photos.discard('a', image)
                self.assertEqual(get()[0], 404)
            finally:
                server.shutdown()
                thread.join()

    def test_photo_original_only_is_owner_scoped_and_confirmed(self):
        from photo_memory import PhotoMemory
        photos = PhotoMemory(self.path)
        image = photos.save_image('a', b'\xff\xd8\xffimage')
        mid = photos.remember('a', image, '영수증')
        self.assertEqual(memory_page(self.path, '', browse=True)['items'][0]['original_bytes'], 8)
        body = dict(action='delete_photo_original', user_id='a', memory_id=mid)
        with self.assertRaises(ValueError):
            memory_action(self.path, body)
        with self.assertRaises(ValueError):
            memory_action(self.path, dict(body, confirmed=True, user_id='b'))
        self.assertTrue(photos.path('a', image).exists())
        memory_action(self.path, dict(body, confirmed=True))
        row = memory_page(self.path, 'a')['items'][0]
        self.assertIsNone(row['original_bytes'])
        self.assertEqual(row['content'], '영수증')
        self.assertEqual(next(photos.root.glob('**/ocr/*/*.txt')).read_text(), '영수증')

    def test_admin_browse_all_and_filtered(self):
        store = ExplicitMemoryStore(self.path)
        for i in range(25):
            store.remember('browser', str(i))
        store.remember('telegram', '사진 원문', {'kind':'photo_ocr'})
        data = memory_page(self.path, '', browse=True)
        self.assertEqual(data['owners'], [{'id':'browser','count':25},{'id':'telegram','count':1}])
        self.assertEqual(data['items'][0]['user_id'], 'telegram')
        self.assertEqual(memory_page(self.path, '', 2, browse=True)['items'][0]['content'], '0')
        self.assertEqual(memory_page(self.path, 'telegram', browse=True)['total_count'], 1)
        self.assertNotIn('owners', memory_page(self.path, 'browser'))

    def test_paginated_owner_list_and_storage_usage_including_zero_files(self):
        store = ExplicitMemoryStore(self.path)
        for i in range(30):
            store.remember("person", f"기억 {i}")
        store.remember("other", "다른 사용자 내용")
        first = memory_page(self.path, "person")
        self.assertEqual(first["total_count"], 30)
        self.assertEqual(len(first["items"]), 25)
        self.assertEqual(first["items"][0]["content"], "기억 29")
        self.assertEqual(first["items"][0]["number"], 30)
        last = memory_page(self.path, "person", 100)
        self.assertEqual(last["page"], 2)
        self.assertEqual(len(last["items"]), 5)
        self.assertEqual(last["total_bytes"], sum(path.stat().st_size for path in store.files()))
        self.assertEqual(last["max_file_bytes"], 2 * 1024 * 1024)
        store.clear_user("person")
        store.clear_user("other")
        empty = memory_page(self.path, "person")
        self.assertEqual(empty["total_count"], 0)
        self.assertEqual(empty["total_bytes"], 0)
        self.assertEqual(empty["files"][0]["bytes"], 0)

    def test_save_and_item_delete_share_the_command_store_and_require_confirmation(self):
        saved = memory_action(self.path, {"user_id": "person", "action": "remember", "content": "회의 준비"})
        other = memory_action(self.path, {"user_id": "person", "action": "remember", "content": "회의 준비"})
        preview = memory_action(self.path, {"user_id": "person", "action": "delete_preview", "memory_id": saved["memory"]["id"]})
        self.assertEqual(preview["memory"]["count"], 1)
        self.assertEqual(memory_page(self.path, "person")["total_count"], 2)
        token = preview["memory"]["confirmation_token"]
        with self.assertRaises(ValueError):
            memory_action(self.path, {"user_id": "other", "action": "delete_confirm", "token": token})
        memory_action(self.path, {"user_id": "person", "action": "delete_confirm", "token": token})
        self.assertEqual(memory_page(self.path, "person")["items"][0]["id"], other["memory"]["id"])
        with self.assertRaises(ValueError):
            memory_action(self.path, {"user_id": "person", "action": "delete_confirm", "token": token})

    def test_validation_query_preview_and_cancellation(self):
        with self.assertRaises(ValueError):
            memory_page(self.path, "")
        with self.assertRaises(ValueError):
            memory_action(self.path, {"action": "remember", "content": "내용"})
        memory_action(self.path, {"user_id": "person", "action": "remember", "content": "보고서 제출"})
        preview = memory_action(self.path, {"user_id": "person", "action": "delete_preview", "query": "보고서"})
        memory_action(self.path, {"user_id": "person", "action": "delete_cancel", "token": preview["memory"]["confirmation_token"]})
        self.assertEqual(memory_page(self.path, "person")["total_count"], 1)
        with self.assertRaises(ValueError):
            memory_action(self.path, {"user_id": "person", "action": "delete", "confirmed": True})

    def handler(self, path):
        handler = routing.RoutingHandler.__new__(routing.RoutingHandler)
        handler.path = path
        handler.require_auth = Mock(return_value=True)
        handler.write_json = Mock()
        handler.read_json = Mock(return_value={})
        return handler

    def test_management_endpoints_require_login_before_accessing_store(self):
        with patch.object(routing, "memory_page") as listing, patch.object(routing, "memory_action") as action:
            for method in ("do_GET", "do_POST"):
                handler = self.handler("/api/memories?user_id=person" if method == "do_GET" else "/api/memories")
                handler.require_auth.return_value = False
                getattr(handler, method)()
            listing.assert_not_called()
            action.assert_not_called()

    def test_get_pagination_and_post_summary_route_to_existing_logic(self):
        with patch.object(routing, "MEMORY_DB_PATH", self.path):
            memory_action(self.path, {"user_id": "person", "action": "remember", "content": "회의"})
            handler = self.handler("/api/memories?user_id=person&page=1")
            handler.do_GET()
            self.assertEqual(handler.write_json.call_args.args[0]["total_count"], 1)
            handler = self.handler("/api/memories")
            handler.read_json.return_value = {"user_id": "person", "action": "summary"}
            with patch.object(routing, "route_prompt", return_value={"response": "요약"}) as route:
                handler.do_POST()
            self.assertEqual(route.call_args.args[1]["prompt"], "기억내용")
            self.assertEqual(route.call_args.args[1]["user_id"], "person")
            handler.write_json.assert_called_once_with({"response": "요약"})


if __name__ == "__main__":
    unittest.main()
