import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import server_routing as routing
from memory_management import memory_page, memory_action
from reliable_layer.memory import ExplicitMemoryStore


class MemoryManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "memory.sqlite3"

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
        self.assertEqual(next(photos.root.glob('*/*.txt')).read_text(), '영수증')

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
