import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import server_routing as routing
from memory_commands import handle_memory_command, with_memory_context, memory_summary_batches
from reliable_layer.memory import ExplicitMemoryStore


class MemoryCommandTests(unittest.TestCase):
    def test_one_level_category_saves_user_example_without_prefix_in_content(self):
        content = 'DB내용을 모두 불러와서 LLM이 요약하여 보여주는 경우, DB를 주기적으로 LLM이 메타데이터를 입력하여, 추후 LLM이 메타데이터로 검색하는 방법 비교'
        result = self.command('기억해 분류 논문  ' + content)
        self.assertIn('분류: 논문', result['response'])
        row = ExplicitMemoryStore(self.path).list_for_user('person-1', None)[0]
        self.assertEqual(row['content'], content)
        self.assertEqual(row['metadata']['category_path'], ['논문'])
    def test_categorized_remember_keeps_content_and_legacy_uncategorized(self):
        self.command('기억해 분류 업무/출장 오사카호텔 지급신청\n영수증 확인')
        self.command('기억해 일반 메모')
        rows = ExplicitMemoryStore(self.path).list_for_user('person-1', None)
        categorized = next(row for row in rows if row['metadata'].get('category_path'))
        self.assertEqual(categorized['metadata']['category_path'], ['업무', '출장'])
        self.assertEqual(categorized['content'], '오사카호텔 지급신청\n영수증 확인')
        self.assertNotIn('category_path', next(row for row in rows if row['content'] == '일반 메모')['metadata'])

    def test_invalid_category_command_does_not_save(self):
        for text in ('분류', '분류 업무/출장', '분류 미분류 내용', '분류 /출장 내용',
                     '분류 업무/ 내용', '분류 업무/출장/호텔 내용', '분류 ../출장 내용'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.command('기억해 ' + text)
        self.assertEqual(ExplicitMemoryStore(self.path).list_for_user('person-1', None), [])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "memory.sqlite3"
        self.owner = {"user_id": "person-1"}

    def command(self, text, **kwargs):
        return handle_memory_command({**self.owner, "prompt": text, **kwargs}, self.path)

    def test_search_all_categories_pages_and_owner(self):
        import unicodedata
        from memory_management import memory_action
        for i in range(11):
            self.command(f'기억해 분류 업무/출장 베트남 REPORT {i}')
        self.command('기억해 베트남 report 비공개', user_id='someone-else')
        result = self.command('기억 검색 ' + unicodedata.normalize('NFD', '베트남') + ' report')
        self.assertEqual(result['memory']['total'], 11)
        self.assertEqual(result['llm_dispatch_count'], 0)
        self.assertNotIn('비공개', result['response'])
        self.assertIn('페이지 2', result['response'])
        second = memory_action(self.path, dict(self.owner, action='search', query='업무 report 페이지 2'))
        self.assertEqual(second['memory']['page'], 2)
        self.assertIn('11. [업무/출장', second['response'])
        self.assertEqual(self.command('기억검색 제주')['memory']['total'], 0)
        with self.assertRaises(ValueError):
            self.command('기억검색')

    def test_search_across_shards_and_sql_card(self):
        from photo_memory import PhotoMemory
        import sqlite3
        from contextlib import closing
        photos = PhotoMemory(self.path)
        owner = self.owner['user_id']
        image = photos.save_image(owner, b'\xff\xd8\xffimage')
        photos.remember(owner, image, '{"ocr":"OCR sample","name":"홍길동"}', '기억해 명함')
        store = ExplicitMemoryStore(self.path)
        with closing(sqlite3.connect(store.category_file(['명함']))) as db, db:
            db.execute('UPDATE business_cards SET company=? WHERE user_id=?', ('TestCorp',owner))
        result = self.command('기억검색 명함 홍길동 testcorp')
        self.assertEqual(result['memory']['photos'][0]['image_id'], image)
        self.assertIn('OCR sample',result['response'])
        photos.path(owner,image).unlink()
        self.assertIn('다시 업로드',self.command('기억검색 sample')['response'])
        store.remember(owner,'x' * 2200000 + '베트남 결산')
        self.assertTrue(any('part-' in f.name for f in store.files()))
        self.assertIn('베트남 결산', self.command('기억검색 결산')['response'])

    def test_raw_recall_preserves_content_without_model_dispatch(self):
        content = "첫째 줄\n  들여쓰기 유지\n마지막 줄🙂"
        self.command("기억해 " + content)
        for text in ("기억내용 원본", "기억 내용 원본"):
            with patch.object(routing, "MEMORY_DB_PATH", self.path), patch.object(routing, "dispatch_prompt_to_target") as dispatch:
                result = routing.route_prompt(Mock(), {**self.owner, "prompt": text})
            dispatch.assert_not_called()
            self.assertFalse(result["memory"]["requires_summary"])
            self.assertTrue(result["memory"]["raw"])
            self.assertIn(content, result["response"])
            self.assertEqual(result["llm_dispatch_count"], 0)
        self.assertTrue(self.command("기억내용")["memory"]["requires_summary"])
        self.assertEqual(self.command("기억내용 원본", user_id="other")["memory"]["count"], 0)

    def test_save_reopen_recall_all_and_isolate_users(self):
        for index in range(25):
            self.command(f"기억해 할 일 {index}")
        # A new store instance reads the same disk database, beyond the context limit.
        self.assertEqual(len(ExplicitMemoryStore(self.path).list_for_user("person-1", None)), 25)
        result = self.command("기억내용")
        self.assertEqual(result["memory"]["count"], 25)
        self.assertEqual(result["memory"]["items"][0]["content"], "할 일 0")
        self.assertEqual(result["memory"]["items"][-1]["content"], "할 일 24")
        self.assertEqual(self.command("기억내용", user_id="person-2")["memory"]["count"], 0)

    def test_explicit_prefix_only_and_empty_validation(self):
        for text in ("기억해줘 내일 출근", "왜 기억해 라고 하나요?", "기억내용을 설명해줘"):
            self.assertIsNone(self.command(text))
        with self.assertRaises(ValueError):
            self.command("기억해:")
        with self.assertRaises(ValueError):
            handle_memory_command({"prompt": "기억내용"}, self.path)
        self.assertFalse(self.path.exists())
        self.command("기억해:\n보고서 제출\n회의 준비")
        self.assertIn("보고서 제출\n   회의 준비", self.command("기억내용")["response"])

    def test_history_does_not_replay_old_commands_and_multimodal_latest_user_works(self):
        payload = {**self.owner, "messages": [
            {"role": "user", "content": "기억해 예전 할 일"},
            {"role": "assistant", "content": "저장했습니다"},
            {"role": "user", "content": "일반 질문"},
        ]}
        self.assertIsNone(handle_memory_command(payload, self.path))
        self.assertFalse(self.path.exists())
        payload["messages"].append({"role": "user", "content": [
            {"type": "text", "text": "기억해 새 할 일"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}},
        ]})
        handle_memory_command(payload, self.path)
        self.assertEqual(self.command("기억내용")["memory"]["count"], 1)

    def test_context_is_bounded_keeps_history_images_and_does_not_mutate(self):
        self.command("기억해 " + "가" * 100)
        payload = {**self.owner, "messages": [
            {"role": "system", "content": "기존 시스템 지시"},
            {"role": "user", "content": [{"type": "text", "text": "오늘 할 일은?"}]},
        ], "images": ["data:image/png;base64,AA=="]}
        original = copy.deepcopy(payload)
        prepared = with_memory_context(payload, self.path, max_chars=10)
        self.assertIn('"' + "가" * 10 + '"', prepared["messages"][0]["content"])
        self.assertNotIn("가" * 11, prepared["messages"][0]["content"])
        self.assertEqual(prepared["messages"][1:], payload["messages"])
        self.assertEqual(prepared["images"], payload["images"])
        self.assertEqual(payload, original)
        for kind in ("openai", "vllm", "ollama"):
            target = routing.LLMTarget(id="test", name="test", host="localhost", port=1, api_type=kind)
            _, backend = routing.build_backend_payload(target, prepared)
            if kind == "ollama":
                self.assertIn("참고 데이터", backend["system"])
                self.assertIn("오늘 할 일은?", backend["prompt"])
                self.assertNotIn("참고 데이터", backend["prompt"])
            else:
                self.assertEqual(backend["messages"][0]["role"], "system")
        disabled = {**self.owner, "prompt": "질문", "use_memory": False}
        self.assertEqual(with_memory_context(disabled, self.path), disabled)
        self.assertEqual(with_memory_context({"prompt": "질문"}, self.path), {"prompt": "질문"})

    def test_commands_need_no_backend_and_compare_does_not_save_per_target(self):
        with patch.object(routing, "MEMORY_DB_PATH", self.path), patch.object(routing, "choose_target") as choose:
            result = routing.route_prompt(Mock(), {**self.owner, "prompt": "기억해 내일 회의"})
            self.assertEqual(result["llm_dispatch_count"], 0)
            choose.assert_not_called()
            routing.compare_prompt(Mock(), {**self.owner, "prompt": "기억해 다음 주 제출"})
            recalled = self.command("기억내용")
            self.assertEqual(recalled["memory"]["count"], 2)
            self.assertEqual(routing.route_bedrock_prompt(Mock(), {"user_id": "empty", "prompt": "기억내용"})["memory"]["count"], 0)
            self.assertEqual(routing.route_gcp_prompt(Mock(), {"user_id": "empty", "prompt": "기억내용"})["memory"]["count"], 0)
            openai = routing.openai_chat_response(recalled)
            self.assertEqual(openai["memory"]["count"], 2)
            self.assertIn("내일 회의", openai["choices"][0]["message"]["content"])

    def test_normal_route_injects_memory_once_and_preserves_request(self):
        self.command("기억해 금요일 보고서 제출")
        payload = {**self.owner, "prompt": "무엇을 준비할까요?"}
        original = copy.deepcopy(payload)
        target = routing.LLMTarget(id="test", name="test", host="localhost", port=1)
        with (patch.object(routing, "MEMORY_DB_PATH", self.path),
              patch.object(routing, "choose_target", return_value=target),
              patch.object(routing, "prompt_failover_targets", return_value=[target]),
              patch.object(routing, "dispatch_prompt_to_target", return_value={"response": "준비"}) as send):
            routing.route_prompt(Mock(), payload)
        sent = send.call_args.args[1]
        self.assertEqual(sent["messages"][-1]["content"], payload["prompt"])
        self.assertIn("금요일 보고서 제출", sent["messages"][0]["content"])
        self.assertEqual(payload, original)

    def test_streaming_memory_returns_saved_response_without_target_selection(self):
        handler = routing.RoutingHandler.__new__(routing.RoutingHandler)
        with (patch.object(routing, "MEMORY_DB_PATH", self.path),
              patch.object(routing, "choose_target") as choose,
              patch.object(handler, "start_sse"),
              patch.object(handler, "write_sse_event") as event):
            handler.write_prompt_sse({**self.owner, "prompt": "기억해 테스트"}, openai_compatible=True)
        choose.assert_not_called()
        self.assertEqual(event.call_args_list[0].args[0], "response")
        self.assertTrue(event.call_args_list[0].args[1]["memory"]["persisted"])
        self.assertEqual(event.call_args_list[-1].args, ("done", {"ok": True}))

    def test_deletion_requires_confirmation_and_keeps_new_matches_and_other_users(self):
        self.command("기억해 보고서 제출")
        self.command("기억해 회의 준비")
        self.command("기억해 보고서 제출", user_id="other")
        preview = self.command("기억킬 보고서")["memory"]
        token = preview["confirmation_token"]
        self.assertTrue(preview["confirmation_required"])
        self.assertEqual(self.command("기억내용")["memory"]["count"], 2)
        with self.assertRaises(ValueError):
            self.command(f"기억킬 확인 {token}", user_id="other")
        self.command("기억해 보고서 추가")
        # A fresh store after preview proves confirmation survives server restart.
        self.assertEqual(ExplicitMemoryStore(self.path).confirm_deletion("person-1", token), 1)
        remaining = [item["content"] for item in self.command("기억내용")["memory"]["items"]]
        self.assertEqual(remaining, ["회의 준비", "보고서 추가"])
        self.assertEqual(self.command("기억내용", user_id="other")["memory"]["count"], 1)
        with self.assertRaises(ValueError):
            self.command(f"기억킬 확인 {token}")

    def test_deletion_cancel_expiry_and_stale_snapshot_preserve_memories(self):
        self.command("기억해 회의 준비")
        token = self.command("기억킬 전체")["memory"]["confirmation_token"]
        self.assertEqual(self.command(f"기억킬 취소 {token}")["memory"]["action"], "delete_cancelled")
        with self.assertRaises(ValueError):
            self.command(f"기억킬 확인 {token}")
        token = self.command("기억킬 전체")["memory"]["confirmation_token"]
        store = ExplicitMemoryStore(self.path)
        import time
        with patch("reliable_layer.memory.time.time", return_value=time.time() + 601):
            with self.assertRaises(ValueError):
                self.command(f"기억킬 확인 {token}")
        token = self.command("기억킬 전체")["memory"]["confirmation_token"]
        store.clear_user("person-1")
        store.remember("person-1", "수정된 회의 준비")
        with self.assertRaises(ValueError):
            self.command(f"기억킬 확인 {token}")
        self.assertEqual(self.command("기억내용")["memory"]["count"], 1)

    def test_deletion_missing_description_and_no_matches_never_delete(self):
        self.command("기억해 회의 준비")
        for command in ("기억킬", "기억킬 확인", "기억킬 확인 invalid"):
            with self.assertRaises(ValueError):
                self.command(command)
        result = self.command("기억킬 없는 내용")["memory"]
        self.assertFalse(result["confirmation_required"])
        self.assertEqual(result["count"], 0)
        self.assertEqual(self.command("기억내용")["memory"]["count"], 1)

    def test_summary_uses_all_saved_text_without_history_or_attachments(self):
        self.command("기억해 " + "가" * 9000 + "끝표시")
        self.command("기억해 내일 10시 회의")
        original = {**self.owner, "prompt": "기억내용", "images": ["private-image"],
                    "messages": [{"role": "user", "content": "불필요한 과거 대화"}]}
        target = routing.LLMTarget(id="test", name="test", host="localhost", port=1)
        before = self.command("기억내용")["memory"]["items"]
        with (patch.object(routing, "MEMORY_DB_PATH", self.path),
              patch.object(routing, "choose_target", return_value=target),
              patch.object(routing, "prompt_failover_targets", return_value=[target]),
              patch.object(routing, "dispatch_prompt_to_target", return_value={"response": "요약 결과", "llm_dispatch_count": 1}) as send):
            result = routing.route_prompt(Mock(), original)
        self.assertEqual(send.call_count, 2)
        sent = [call.args[1] for call in send.call_args_list]
        self.assertTrue(all(p["use_memory"] is False and "images" not in p for p in sent))
        self.assertTrue(all("불필요한 과거 대화" not in str(p) for p in sent))
        self.assertIn("끝표시", str(sent))
        self.assertIn("내일 10시 회의", str(sent))
        self.assertEqual(result["llm_dispatch_count"], 2)
        self.assertTrue(result["memory"]["summarized"])
        self.assertIn("요약 결과", result["response"])
        self.assertEqual(self.command("기억내용")["memory"]["items"], before)
        chunks = memory_summary_batches(before)
        self.assertTrue(all(len(chunk) <= 8000 for chunk in chunks))
        self.assertIn("가" * 9000 + "끝표시", "".join(chunks))

    def test_summary_failure_does_not_modify_saved_memories(self):
        self.command("기억해 회의 준비")
        target = routing.LLMTarget(id="test", name="test", host="localhost", port=1)
        with (patch.object(routing, "MEMORY_DB_PATH", self.path),
              patch.object(routing, "choose_target", return_value=target),
              patch.object(routing, "prompt_failover_targets", return_value=[target]),
              patch.object(routing, "dispatch_prompt_to_target", side_effect=RuntimeError("offline"))):
            with self.assertRaisesRegex(RuntimeError, "offline"):
                routing.route_prompt(Mock(), {**self.owner, "prompt": "기억내용"})
        self.assertEqual(self.command("기억내용")["memory"]["count"], 1)


if __name__ == "__main__":
    unittest.main()
