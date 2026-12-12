import tempfile
import unittest
from io import BytesIO
from pathlib import Path
import urllib.error
from unittest.mock import MagicMock, patch

import server_routing


class DispatchInfoTests(unittest.TestCase):
    def test_model_lookup_by_saved_target_keeps_backend_credentials(self):
        target = server_routing.LLMTarget(
            id="mac-qwen", name="Mac", host="192.168.1.10", port=26000,
            model="qwen3.8:27b-q4_K_M", access_id="backend-user", password="test-secret",
        )
        with patch.object(server_routing, "load_targets", return_value=[target]):
            resolved = server_routing.target_from_lookup_payload({"target_id": "mac-qwen"})
            self.assertIs(resolved, target)
            target.enabled = False
            with self.assertRaises(ValueError):
                server_routing.target_from_lookup_payload({"target_id": "mac-qwen"})
            with self.assertRaises(ValueError):
                server_routing.target_from_lookup_payload({"target_id": "missing"})

    def test_selected_qwen_receives_prompt_and_clipboard_image_together(self):
        target = server_routing.LLMTarget(
            id="mac-qwen", name="Mac", host="localhost", port=26000, model="gemma4:31b",
        )
        sent = []
        def backend(url, payload=None, *_args, **_kwargs):
            if url.endswith("/api/tags"):
                return {"models": [{"name": "gemma4:31b"}, {"name": "qwen3.8:27b-q4_K_M"}]}
            sent.append((url, payload))
            return {"response": "사진 설명", "model": payload["model"]}
        with (
            patch.object(server_routing, "request_json", side_effect=backend),
            patch.object(server_routing, "record_access"),
            patch.object(server_routing, "update_client_stats"),
            patch.object(server_routing, "dispatch_target_fields", return_value={}),
        ):
            result = server_routing.execute_prompt(target, {
                "prompt": "이 사진의 글자를 읽어 주세요.",
                "images": ["data:image/png;base64,aW1hZ2U="],
                "model": "qwen3.8:27b-q4_K_M",
            }, "test-client")
        self.assertEqual(len(sent), 1)
        self.assertTrue(sent[0][0].endswith("/api/generate"))
        self.assertEqual(sent[0][1]["model"], "qwen3.8:27b-q4_K_M")
        self.assertEqual(sent[0][1]["prompt"], "이 사진의 글자를 읽어 주세요.")
        self.assertEqual(sent[0][1]["images"], ["aW1hZ2U="])
        self.assertEqual(result["model"], "qwen3.8:27b-q4_K_M")

    def test_uploaded_images_survive_history_for_vllm_and_ollama(self):
        import copy
        incoming = {'messages': [
            {'role': 'user', 'content': 'earlier'},
            {'role': 'assistant', 'content': 'earlier reply'},
            {'role': 'user', 'content': '사진과 파일을 정리해 주세요.\n[첨부 텍스트: memo.txt]\n내용'}],
            'images': ['data:image/jpeg;base64,aW1hZ2U=']}
        original = copy.deepcopy(incoming)
        for kind in ('openai', 'vllm', 'ollama'):
            target = server_routing.LLMTarget(id='test', name='test', host='localhost', port=8000, api_type=kind)
            with self.subTest(kind=kind):
                _, payload = server_routing.build_backend_payload(target, incoming)
                if kind == 'ollama':
                    self.assertEqual(payload['images'], ['aW1hZ2U='])
                    self.assertIn('[첨부 텍스트: memo.txt]', payload['prompt'])
                else:
                    self.assertEqual(payload['messages'][:2], incoming['messages'][:2])
                    self.assertIn('[첨부 텍스트: memo.txt]', payload['messages'][-1]['content'][0]['text'])
                    self.assertEqual(payload['messages'][-1]['content'][1]['image_url']['url'], incoming['images'][0])
                self.assertEqual(incoming, original)

    def setUp(self) -> None:
        server_routing.TARGET_RUNTIME.clear()
        server_routing.TARGET_QUEUES.clear()
        server_routing.TARGET_WORKERS.clear()
        server_routing.MODEL_DISPATCH_COUNTS.clear()
        server_routing.TARGET_MODEL_LIST_CACHE.clear()
        server_routing.TARGET_CURSOR = 0

    def test_missing_requested_model_uses_an_installed_model(self) -> None:
        target = server_routing.LLMTarget(
            id="target-1",
            name="Target",
            host="127.0.0.1",
            port=11434,
            model="gemma4:31b",
        )
        backend_models: list[str] = []

        def request_json(url, payload=None, *_args, **_kwargs):
            if url.endswith("/api/tags"):
                return {"models": [{"name": "llama3.2-vision:11b"}]}
            backend_models.append(payload["model"])
            return {"response": "ok"}

        with (
            patch.object(server_routing, "request_json", side_effect=request_json),
            patch.object(server_routing, "record_access"),
            patch.object(server_routing, "update_client_stats"),
            patch.object(server_routing, "dispatch_target_fields", return_value={}),
        ):
            result = server_routing.execute_prompt(
                target,
                {"prompt": "same data", "model": "gemma4:31b", "timeout": 1},
                "test-client",
            )

        self.assertEqual(backend_models, ["llama3.2-vision:11b"])
        self.assertEqual(result["model"], "llama3.2-vision:11b")
        self.assertEqual(result["requested_model"], "gemma4:31b")
        self.assertTrue(result["model_fallback_applied"])

    def test_model_fallback_prefers_same_model_family(self) -> None:
        selected = server_routing.choose_supported_model(
            "gemma4:31b",
            "gemma4:31b",
            ["llama3:8b", "gemma4:27b", "qwen3:14b"],
        )

        self.assertEqual(selected, "gemma4:27b")

    def test_api_password_gets_refreshing_status_payload(self) -> None:
        handler = server_routing.RoutingHandler.__new__(server_routing.RoutingHandler)
        handler.path = "/api/status"

        with (
            patch.object(handler, "is_authenticated", return_value=False),
            patch.object(server_routing, "prompt_api_authenticated", return_value=True),
            patch.object(server_routing, "status_payload", return_value={"detail": True}) as detailed,
            patch.object(server_routing, "api_status_payload", return_value={"detail": False}) as public,
            patch.object(handler, "write_json") as write_json,
        ):
            handler.do_GET()

        detailed.assert_called_once_with()
        public.assert_not_called()
        write_json.assert_called_once_with({"detail": True})

    def test_prompt_input_has_default_smoke_test_text(self) -> None:
        self.assertIn(
            '<textarea id="test_prompt" placeholder="전송할 prompt">'
            "다른 내용 없이 ok 만 회신</textarea>",
            server_routing.INDEX_HTML,
        )

    def test_prompt_test_can_remember_and_clear_conversation_history(self) -> None:
        html = server_routing.INDEX_HTML

        self.assertIn('id="test_remember_history" type="checkbox"', html)
        self.assertIn('id="test_clear_history"', html)
        self.assertIn('id="test_history_paths"', html)
        self.assertIn("function promptTestPayload(clientId)", html)
        self.assertIn("rememberPromptExchange(prompt, data.response, data)", html)
        self.assertIn("sessionStorage.getItem('llmRoutingRememberPromptHistory')", html)
        self.assertIn("api('/api/prompt-test-history'", html)
        self.assertNotIn("function promptHistoryKey()", html)

    def test_history_tab_lists_25_messages_per_page(self) -> None:
        html = server_routing.INDEX_HTML

        self.assertIn('data-tab="history">히스토리</button>', html)
        self.assertIn('id="history_items"', html)
        self.assertIn('id="history_prev"', html)
        self.assertIn('id="history_next"', html)
        self.assertIn("/api/prompt-test-history/items?page=", html)
        self.assertEqual(server_routing.PROMPT_TEST_HISTORY_PAGE_SIZE, 25)

        with tempfile.TemporaryDirectory() as temp_dir:
            current_path = Path(temp_dir) / "history.json"
            backup_path = Path(temp_dir) / "history_backup.txt"
            messages = [
                {"role": "user", "content": f"message-{index}"}
                for index in range(60)
            ]
            with (
                patch.object(server_routing, "PROMPT_TEST_HISTORY_PATH", current_path),
                patch.object(server_routing, "PROMPT_TEST_HISTORY_BACKUP_PATH", backup_path),
            ):
                server_routing.save_json(current_path, {"messages": messages})
                page_one = server_routing.prompt_test_history_page_payload(1)
                page_three = server_routing.prompt_test_history_page_payload(3)

        self.assertEqual(len(page_one["items"]), 25)
        self.assertEqual(page_one["total_pages"], 3)
        self.assertEqual(page_one["items"][0]["content"], "message-59")
        self.assertEqual(page_three["page"], 3)
        self.assertEqual(len(page_three["items"]), 10)
        self.assertEqual(page_three["items"][-1]["content"], "message-0")

    def test_prompt_history_rolls_over_to_text_backup_and_caps_total(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            current_path = Path(temp_dir) / "history.json"
            backup_path = Path(temp_dir) / "history_backup.txt"
            current = [
                {"role": "user", "content": f"current-{index}"}
                for index in range(server_routing.PROMPT_TEST_HISTORY_LIMIT)
            ]
            backup = [
                {"role": "assistant", "content": f"backup-{index}"}
                for index in range(server_routing.PROMPT_TEST_HISTORY_BACKUP_LIMIT)
            ]
            with (
                patch.object(server_routing, "PROMPT_TEST_HISTORY_PATH", current_path),
                patch.object(server_routing, "PROMPT_TEST_HISTORY_BACKUP_PATH", backup_path),
            ):
                server_routing.save_json(current_path, {"messages": current})
                server_routing.save_prompt_test_history_backup(backup)

                result = server_routing.append_prompt_test_history(
                    {"messages": [
                        {"role": "user", "content": "new-user"},
                        {"role": "assistant", "content": "new-assistant"},
                    ]}
                )

                self.assertEqual(result["current_count"], 1000)
                self.assertEqual(result["backup_count"], 9000)
                self.assertEqual(result["total_count"], 10000)
                self.assertEqual(result["current_path"], str(current_path))
                self.assertEqual(result["backup_path"], str(backup_path))
                self.assertEqual(result["messages"][-1]["content"], "new-assistant")
                backup_messages = server_routing.load_prompt_test_history_backup()
                self.assertEqual(backup_messages[-1]["content"], "current-1")
                self.assertEqual(len(backup_path.read_text(encoding="utf-8").splitlines()), 9000)

                cleared = server_routing.clear_prompt_test_history()
                self.assertEqual(cleared["current_count"], 0)
                self.assertEqual(cleared["backup_count"], 0)
                self.assertEqual(current_path.read_text(encoding="utf-8").count("content"), 0)
                self.assertEqual(backup_path.read_text(encoding="utf-8"), "")

    def test_ocr_tab_supports_clipboard_and_file_upload(self) -> None:
        html = server_routing.INDEX_HTML

        self.assertIn('data-tab="ocr">이미지 OCR</button>', html)
        for element_id in (
            "ocr_target",
            "ocr_paste_zone",
            "ocr_image",
            "ocr_prompt",
            "ocr_result",
            "ocr_raw_result",
        ):
            self.assertIn(f'id="{element_id}"', html)
        self.assertIn("navigator.clipboard.read()", html)
        self.assertIn("images: [dataUrl.base64]", html)
        self.assertIn("async function runOcr()", html)

    def test_ollama_backend_payload_preserves_ocr_images(self) -> None:
        target = server_routing.LLMTarget(
            id="vision-target",
            name="Vision Target",
            host="127.0.0.1",
            port=8082,
            model="vision-model",
            api_type="ollama",
        )

        url, payload = server_routing.build_backend_payload(
            target,
            {
                "prompt": "이미지의 문자를 추출해 주세요.",
                "images": ["aW1hZ2U="],
                "target_id": target.id,
                "client_id": "web-ui-ocr",
            },
        )

        self.assertEqual(url, "http://127.0.0.1:8082/api/generate")
        self.assertEqual(payload["images"], ["aW1hZ2U="])
        self.assertNotIn("target_id", payload)
        self.assertNotIn("client_id", payload)

    def test_openai_backend_payload_converts_ocr_images(self) -> None:
        target = server_routing.LLMTarget(
            id="openai-vision",
            name="OpenAI Vision",
            host="127.0.0.1",
            port=8000,
            model="vision-model",
            api_type="openai",
        )

        url, payload = server_routing.build_backend_payload(
            target,
            {"prompt": "read text", "images": ["aW1hZ2U="]},
        )

        self.assertEqual(url, "http://127.0.0.1:8000/v1/chat/completions")
        content = payload["messages"][0]["content"]
        self.assertEqual(content[0], {"type": "text", "text": "read text"})
        self.assertEqual(
            content[1],
            {
                "type": "image_url",
                "image_url": {"url": "data:image/png;base64,aW1hZ2U="},
            },
        )

    def test_ollama_backend_payload_flattens_chat_history(self) -> None:
        target = server_routing.LLMTarget(
            id="ollama-chat",
            name="Ollama Chat",
            host="127.0.0.1",
            port=11434,
            model="chat-model",
            api_type="ollama",
        )

        _url, payload = server_routing.build_backend_payload(
            target,
            {
                "messages": [
                    {"role": "user", "content": "내 이름은 베레야."},
                    {"role": "assistant", "content": "알겠습니다."},
                    {"role": "user", "content": "내 이름은?"},
                ]
            },
        )

        self.assertEqual(
            payload["prompt"],
            "user: 내 이름은 베레야.\nassistant: 알겠습니다.\nuser: 내 이름은?",
        )
        self.assertNotIn("messages", payload)

    def test_index_html_keeps_javascript_newline_escape(self) -> None:
        self.assertIn(
            "routing_messages || [String(err)]).join('\\n')",
            server_routing.INDEX_HTML,
        )

    def test_gcp_tab_uses_dedicated_endpoint(self) -> None:
        self.assertIn('data-tab="gcp">GCP 테스트</button>', server_routing.INDEX_HTML)
        self.assertIn('id="gcp_test_prompt"', server_routing.INDEX_HTML)
        self.assertIn('id="gcp_base_url"', server_routing.INDEX_HTML)
        self.assertIn("data.base_url || config.base_url", server_routing.INDEX_HTML)
        self.assertIn("api('/api/gcp/generate'", server_routing.INDEX_HTML)
        self.assertIn("자동 LLM 라우팅 대상에는 포함되지 않습니다", server_routing.INDEX_HTML)

    def test_runtime_gpu_cards_show_api_number(self) -> None:
        self.assertIn('class="api-number">#${esc(t.api_number', server_routing.INDEX_HTML)
        self.assertIn('<dt>API 번호</dt><dd>#${esc(t.api_number', server_routing.INDEX_HTML)

    def test_router_card_has_thicker_border(self) -> None:
        self.assertIn('.runtime-card.router-card { border-width:3px; }', server_routing.INDEX_HTML)
        self.assertIn('<div class="runtime-card router-card">', server_routing.INDEX_HTML)

    def test_prompt_target_list_is_at_bottom(self) -> None:
        answer_position = server_routing.INDEX_HTML.index('id="test_answer"')
        compare_position = server_routing.INDEX_HTML.index('id="compareRows"')
        target_list_position = server_routing.INDEX_HTML.index('class="target-list-bottom"')
        self.assertLess(answer_position, compare_position)
        self.assertLess(compare_position, target_list_position)

    def test_markdown_viewer_has_preview_source_and_rich_blocks(self) -> None:
        self.assertIn("setMarkdownMode('test_answer','preview')", server_routing.INDEX_HTML)
        self.assertIn("setMarkdownMode('test_answer','source')", server_routing.INDEX_HTML)
        self.assertIn("copyMarkdown('test_answer')", server_routing.INDEX_HTML)
        self.assertIn("html.push('<hr>')", server_routing.INDEX_HTML)
        self.assertIn("<blockquote><p>", server_routing.INDEX_HTML)
        self.assertIn("<table><thead><tr>", server_routing.INDEX_HTML)

    def test_edit_target_loads_numbered_gpu_options(self) -> None:
        self.assertIn('GPU 번호 선택', server_routing.INDEX_HTML)
        self.assertIn('async function editTarget(t)', server_routing.INDEX_HTML)
        self.assertIn('await loadModels(true);', server_routing.INDEX_HTML)
        self.assertIn('async function loadModels(preserveSelectionOnError = false)', server_routing.INDEX_HTML)

    def test_gcp_status_does_not_expose_api_key(self) -> None:
        settings = MagicMock()
        settings.configuration_status.return_value = {
            "configured": True,
            "model_id": "gemma-4-31b-it",
            "api_version": "v1beta",
            "base_url": "https://generativelanguage.googleapis.com",
            "key_source": "environment:GEMINI_API_KEY",
        }
        with patch.object(server_routing, "GoogleAIStudioClient", return_value=settings):
            result = server_routing.gcp_status_payload()

        self.assertTrue(result["ok"])
        self.assertTrue(result["configured"])
        self.assertEqual(result["model_id"], "gemma-4-31b-it")
        self.assertNotIn("api_key", result)

    def test_api_number_selects_exact_gpu_target(self) -> None:
        first = server_routing.LLMTarget(
            id="gpu-1", name="GPU 1", host="127.0.0.1", port=11434, api_number=1
        )
        second = server_routing.LLMTarget(
            id="gpu-2", name="GPU 2", host="127.0.0.2", port=11434, api_number=2
        )
        with (
            patch.object(server_routing, "load_targets", return_value=[first, second]),
            patch.object(server_routing, "ensure_target_queues"),
            patch.object(server_routing, "target_has_known_availability", return_value=True),
            patch.object(server_routing, "target_failover_open", return_value=False),
            patch.object(server_routing, "target_queue", return_value=MagicMock(qsize=lambda: 0)),
        ):
            selected = server_routing.choose_target({"api_number": 2, "prompt": "hello"})

        self.assertEqual(selected.id, "gpu-2")

    def test_gcp_target_id_selects_google_ai_studio(self) -> None:
        settings = MagicMock(
            model_id="gemma-4-31b-it",
            base_url="https://generativelanguage.googleapis.com",
        )
        with patch.object(server_routing, "GoogleAIStudioClient", return_value=settings):
            selected = server_routing.choose_target(
                {"target_id": "google-ai-studio-endpoint", "prompt": "hello"}
            )

        self.assertEqual(selected.id, "google-ai-studio-endpoint")
        self.assertEqual(selected.api_type, "google_ai_studio")
        self.assertEqual(selected.model, "gemma-4-31b-it")

    def test_direct_api_number_disables_cross_gpu_failover(self) -> None:
        target = server_routing.LLMTarget(
            id="gpu-2", name="GPU 2", host="127.0.0.2", port=11434, api_number=2
        )
        handler = MagicMock(headers={}, client_address=("127.0.0.1", 12345))
        with (
            patch.object(server_routing, "choose_target", return_value=target),
            patch.object(server_routing, "prompt_failover_targets") as failover,
            patch.object(
                server_routing,
                "dispatch_prompt_to_target",
                return_value={"ok": True, "llm_dispatch_count": 1},
            ) as dispatch,
        ):
            result = server_routing.route_prompt(
                handler, {"api_number": 2, "prompt": "hello"}
            )

        failover.assert_not_called()
        dispatch.assert_called_once_with(handler, {"api_number": 2, "prompt": "hello"}, target)
        self.assertTrue(result["ok"])

    def test_sse_event_format(self) -> None:
        encoded = server_routing.sse_event_bytes("dispatch_info", {"value": "한글"})

        self.assertEqual(
            encoded.decode("utf-8"),
            'event: dispatch_info\ndata: {"value":"한글"}\n\n',
        )

    def test_stream_sends_dispatch_info_before_response(self) -> None:
        target = server_routing.LLMTarget(
            id="target-1",
            name="Test LLM",
            host="127.0.0.1",
            port=11434,
            model="test-model",
        )
        handler = server_routing.RoutingHandler.__new__(server_routing.RoutingHandler)
        handler.wfile = BytesIO()

        with (
            patch.object(handler, "start_sse"),
            patch.object(server_routing, "choose_target", return_value=target),
            patch.object(server_routing, "load_targets", return_value=[target]),
            patch.object(
                server_routing,
                "route_prompt",
                return_value={"ok": True, "response": "hello"},
            ) as route,
        ):
            handler.write_prompt_sse({"prompt": "hello"})

        events = handler.wfile.getvalue().decode("utf-8")
        self.assertLess(events.index("event: dispatch_info"), events.index("event: response"))
        self.assertLess(events.index("event: response"), events.index("event: done"))
        route.assert_called_once_with(handler, {"prompt": "hello"}, selected_target=target)

    def test_dispatch_info_contains_selected_target(self) -> None:
        target = server_routing.LLMTarget(
            id="target-1",
            name="Test LLM",
            host="127.0.0.1",
            port=11434,
            model="test-model",
        )

        with patch.object(server_routing, "load_targets", return_value=[target]):
            fields = server_routing.dispatch_info_fields(target)

        self.assertEqual(fields["dispatch_info"]["status"], "selected")
        self.assertEqual(fields["dispatch_info"]["model_number"], 1)
        self.assertEqual(fields["dispatch_info"]["target"]["target_id"], "target-1")
        self.assertEqual(fields["dispatch_info"]["target"]["model"], "test-model")

    def test_dispatch_info_reports_no_selection(self) -> None:
        self.assertEqual(
            server_routing.dispatch_info_fields(None),
            {
                "dispatch_info": {
                    "status": "not_selected",
                    "model_number": None,
                    "target": None,
                }
            },
        )

    def test_openai_response_keeps_dispatch_info(self) -> None:
        dispatch_info = {
            "status": "selected",
            "model_number": 2,
            "target": {"target_id": "target-2"},
        }

        response = server_routing.openai_chat_response(
            {
                "model": "test-model",
                "response": "hello",
                "dispatch_info": dispatch_info,
            }
        )

        self.assertEqual(response["dispatch_info"], dispatch_info)
        self.assertEqual(response["routing"]["dispatch_info"], dispatch_info)

    def test_three_errors_fail_over_to_a_different_model(self) -> None:
        failed = server_routing.LLMTarget(
            id="failed-target",
            name="Failed",
            host="127.0.0.1",
            port=11434,
            model="model-a",
        )
        same_model = server_routing.LLMTarget(
            id="same-model-target",
            name="Same model",
            host="127.0.0.2",
            port=11434,
            model="model-a",
        )
        fallback = server_routing.LLMTarget(
            id="fallback-target",
            name="Fallback",
            host="127.0.0.3",
            port=11434,
            model="model-b",
        )
        metric = server_routing.metric_for(failed.id)
        metric.consecutive_errors = 3
        metric.available_targets = 1
        server_routing.store_metric(failed.id, metric)
        for target in (same_model, fallback):
            metric = server_routing.metric_for(target.id)
            metric.available_targets = 1
            server_routing.store_metric(target.id, metric)

        with (
            patch.object(
                server_routing,
                "load_targets",
                return_value=[failed, same_model, fallback],
            ),
            patch.object(server_routing, "ensure_target_queues"),
        ):
            selected = server_routing.choose_target({"prompt": "same data"})
            explicitly_selected = server_routing.choose_target(
                {"prompt": "same data", "target_id": failed.id}
            )

        self.assertEqual(selected.id, fallback.id)
        self.assertEqual(explicitly_selected.id, fallback.id)
        self.assertNotEqual(selected.model, failed.model)

    def test_explicit_failed_target_requests_router_restart(self) -> None:
        failed = server_routing.LLMTarget(
            id="failed-target",
            name="Failed",
            host="127.0.0.1",
            port=11434,
            model="model-a",
        )
        same_model = server_routing.LLMTarget(
            id="same-model-target",
            name="Same model",
            host="127.0.0.2",
            port=11434,
            model="model-a",
        )
        for target in (failed, same_model):
            metric = server_routing.metric_for(target.id)
            metric.available_targets = 1
            server_routing.store_metric(target.id, metric)
        metric = server_routing.metric_for(failed.id)
        metric.consecutive_errors = server_routing.FAILOVER_AFTER_ERRORS
        server_routing.store_metric(failed.id, metric)

        with (
            patch.object(server_routing, "load_targets", return_value=[failed, same_model]),
            patch.object(server_routing, "ensure_target_queues"),
        ):
            with self.assertRaisesRegex(ValueError, "Restart the LLM Router") as raised:
                server_routing.choose_target({"target_id": failed.id})

        message = str(raised.exception)
        self.assertIn(
            f"consecutive_errors={server_routing.FAILOVER_AFTER_ERRORS}", message
        )
        self.assertIn(f"threshold={server_routing.FAILOVER_AFTER_ERRORS}", message)
        self.assertIn("No eligible fallback model exists", message)

    def test_success_resets_consecutive_error_count(self) -> None:
        target = server_routing.LLMTarget(
            id="target-1",
            name="Target",
            host="127.0.0.1",
            port=11434,
            model="model-a",
        )
        metric = server_routing.metric_for(target.id)
        metric.consecutive_errors = 2
        server_routing.store_metric(target.id, metric)

        with (
            patch.object(
                server_routing,
                "request_json",
                return_value={"response": "ok"},
            ),
            patch.object(server_routing, "record_access"),
            patch.object(server_routing, "update_client_stats"),
            patch.object(server_routing, "dispatch_target_fields", return_value={}),
        ):
            result = server_routing.execute_prompt(
                target,
                {"prompt": "same data", "timeout": 1},
                "test-client",
            )

        self.assertTrue(result["ok"])
        self.assertEqual(
            server_routing.metric_for(target.id).consecutive_errors,
            0,
        )

    def test_backend_error_increments_consecutive_error_count(self) -> None:
        target = server_routing.LLMTarget(
            id="target-1",
            name="Target",
            host="127.0.0.1",
            port=11434,
            model="model-a",
        )
        with (
            patch.object(
                server_routing,
                "request_json",
                side_effect=TimeoutError("backend timeout"),
            ),
            patch.object(server_routing, "record_access"),
        ):
            for expected in range(1, 4):
                with self.assertRaises(TimeoutError):
                    server_routing.execute_prompt(
                        target,
                        {"prompt": "same data", "timeout": 1},
                        "test-client",
                    )
                self.assertEqual(
                    server_routing.metric_for(target.id).consecutive_errors,
                    expected,
                )

    def test_backend_unauthorized_is_reported_as_authentication_failure(self) -> None:
        http_error = urllib.error.HTTPError(
            "http://backend/v1/chat/completions",
            401,
            "Unauthorized",
            {},
            BytesIO(b'{"error":"bad credentials"}'),
        )
        with patch("urllib.request.urlopen", side_effect=http_error):
            with self.assertRaises(server_routing.BackendAuthenticationError) as raised:
                server_routing.request_json(
                    "http://backend/v1/chat/completions",
                    {"model": "model-a", "prompt": "hello"},
                )
        http_error.close()

        self.assertEqual(raised.exception.status_code, 401)

    def test_authentication_failure_calls_next_model_once(self) -> None:
        first = server_routing.LLMTarget(
            id="target-1",
            name="First",
            host="127.0.0.1",
            port=11434,
            model="model-a",
        )
        second = server_routing.LLMTarget(
            id="target-2",
            name="Second",
            host="127.0.0.2",
            port=11434,
            model="model-b",
        )
        auth_error = server_routing.PromptDispatchError(
            "Backend request failed: authentication failed",
            1,
            first,
        )
        auth_error.__cause__ = server_routing.BackendAuthenticationError(401)
        handler = MagicMock(headers={}, client_address=("127.0.0.1", 12345))

        with (
            patch.object(server_routing, "load_targets", return_value=[first, second]),
            patch.object(server_routing, "choose_target", return_value=first),
            patch.object(
                server_routing,
                "dispatch_prompt_to_target",
                side_effect=[
                    auth_error,
                    {
                        "ok": True,
                        "model": second.model,
                        "llm_dispatch_count": 1,
                        "failover_from_models": [],
                    },
                ],
            ) as dispatch,
        ):
            result = server_routing.route_prompt(handler, {"prompt": "hello"})

        self.assertEqual([call.args[2].id for call in dispatch.call_args_list], [first.id, second.id])
        self.assertEqual(result["llm_dispatch_count"], 2)
        self.assertTrue(result["failover_applied"])
        self.assertTrue(result["model_failures"][0]["authentication_failed"])
        self.assertIn("암호", result["routing_messages"][0])
        self.assertIn("다음 모델", result["routing_messages"][0])

    def test_all_models_fail_once_and_stop_at_last_model(self) -> None:
        first = server_routing.LLMTarget(
            id="target-1",
            name="First",
            host="127.0.0.1",
            port=11434,
            model="model-a",
        )
        duplicate_model = server_routing.LLMTarget(
            id="target-duplicate",
            name="Duplicate",
            host="127.0.0.2",
            port=11434,
            model="model-a",
        )
        last = server_routing.LLMTarget(
            id="target-2",
            name="Last",
            host="127.0.0.3",
            port=11434,
            model="model-b",
        )
        first_error = server_routing.PromptDispatchError("first failed", 1, first)
        first_error.__cause__ = server_routing.BackendAuthenticationError(401)
        last_error = server_routing.PromptDispatchError("last failed", 1, last)
        handler = MagicMock(headers={}, client_address=("127.0.0.1", 12345))

        with (
            patch.object(
                server_routing,
                "load_targets",
                return_value=[first, duplicate_model, last],
            ),
            patch.object(server_routing, "choose_target", return_value=first),
            patch.object(
                server_routing,
                "dispatch_prompt_to_target",
                side_effect=[first_error, last_error],
            ) as dispatch,
        ):
            with self.assertRaises(server_routing.AllModelsFailedError) as raised:
                server_routing.route_prompt(handler, {"prompt": "hello"})

        error = raised.exception
        self.assertEqual([call.args[2].id for call in dispatch.call_args_list], [first.id, last.id])
        self.assertEqual(error.dispatch_count, 2)
        self.assertEqual(error.target.id, last.id)
        self.assertTrue(error.response_fields["all_models_failed"])
        self.assertTrue(error.response_fields["execution_stopped"])
        self.assertEqual(error.response_fields["last_model"], last.model)
        self.assertIn("반복 호출하지 않고", str(error))
        self.assertIn("실행을 중지", str(error))

    def test_unknown_availability_target_is_skipped(self) -> None:
        unknown = server_routing.LLMTarget(
            id="unknown-target",
            name="Unknown",
            host="127.0.0.1",
            port=11434,
            model="model-a",
        )
        available = server_routing.LLMTarget(
            id="available-target",
            name="Available",
            host="127.0.0.2",
            port=11434,
            model="model-b",
        )
        metric = server_routing.metric_for(available.id)
        metric.available_targets = 1
        server_routing.store_metric(available.id, metric)

        with (
            patch.object(server_routing, "load_targets", return_value=[unknown, available]),
            patch.object(server_routing, "ensure_target_queues"),
            patch.object(
                server_routing,
                "target_health",
                return_value={"ok": True, "data": {}},
            ),
        ):
            selected = server_routing.choose_target({"prompt": "same data"})
            explicit = server_routing.choose_target(
                {"prompt": "same data", "target_id": unknown.id}
            )

        self.assertEqual(selected.id, available.id)
        self.assertEqual(explicit.id, available.id)
        self.assertIsNone(
            server_routing.metric_for(unknown.id).available_targets
        )

    def test_all_unknown_availability_targets_reject_dispatch(self) -> None:
        unknown = server_routing.LLMTarget(
            id="unknown-target",
            name="Unknown",
            host="127.0.0.1",
            port=11434,
            model="model-a",
        )
        with (
            patch.object(server_routing, "load_targets", return_value=[unknown]),
            patch.object(server_routing, "ensure_target_queues"),
            patch.object(
                server_routing,
                "target_health",
                return_value={"ok": True, "data": {}},
            ),
        ):
            with self.assertRaisesRegex(
                ValueError,
                "No LLM targets have known positive availability",
            ):
                server_routing.choose_target({"prompt": "same data"})

    def test_available_targets_is_derived_from_health_models(self) -> None:
        self.assertEqual(
            server_routing.available_targets_from_health(
                {"models": [{"name": "model-a"}, {"name": "model-b"}]}
            ),
            2,
        )
        self.assertEqual(
            server_routing.available_targets_from_health(
                {"available_targets": 0}
            ),
            0,
        )
        self.assertIsNone(
            server_routing.available_targets_from_health({"status": "ok"})
        )

    def test_repeated_model_dispatch_reduces_timeout_to_100_seconds(self) -> None:
        first_target = server_routing.LLMTarget(
            id="target-1",
            name="First",
            host="127.0.0.1",
            port=11434,
            model="shared-model",
        )
        second_target = server_routing.LLMTarget(
            id="target-2",
            name="Second",
            host="127.0.0.2",
            port=11434,
            model="shared-model",
        )
        observed_timeouts = []

        def fake_request(_url, _payload, timeout, headers=None):
            observed_timeouts.append(timeout)
            return {"response": "ok"}

        with (
            patch.object(server_routing, "request_json", side_effect=fake_request),
            patch.object(server_routing, "record_access"),
            patch.object(server_routing, "update_client_stats"),
            patch.object(server_routing, "dispatch_target_fields", return_value={}),
        ):
            first = server_routing.execute_prompt(
                first_target,
                {"prompt": "first", "timeout": 600},
                "test-client",
            )
            second = server_routing.execute_prompt(
                second_target,
                {"prompt": "second", "timeout": 600},
                "test-client",
            )

        self.assertEqual(observed_timeouts, [600, 100])
        self.assertEqual(first["model_dispatch_attempt"], 1)
        self.assertFalse(first["repeated_model_timeout_applied"])
        self.assertEqual(second["model_dispatch_attempt"], 2)
        self.assertTrue(second["repeated_model_timeout_applied"])
        self.assertEqual(second["backend_timeout_seconds"], 100)

    def test_repeated_model_timeout_does_not_raise_shorter_requested_timeout(self) -> None:
        target = server_routing.LLMTarget(
            id="target-1",
            name="Target",
            host="127.0.0.1",
            port=11434,
            model="model-a",
        )
        server_routing.MODEL_DISPATCH_COUNTS["model-a"] = 1

        self.assertEqual(server_routing.repeated_model_timeout(target, 45), 45)
        self.assertEqual(server_routing.repeated_model_timeout(target, 600), 100)

    def test_dedicated_bedrock_route_does_not_use_configured_targets(self) -> None:
        handler = server_routing.RoutingHandler.__new__(server_routing.RoutingHandler)
        settings = MagicMock(region="us-east-1", model_id="amazon.nova-micro-v1:0")
        with (
            patch.object(server_routing, "BedrockClient", return_value=settings),
            patch.object(server_routing, "route_prompt", return_value={"ok": True}) as route,
        ):
            result = server_routing.route_bedrock_prompt(
                handler,
                {"prompt": "hello", "target_id": "local-target"},
            )

        self.assertTrue(result["ok"])
        selected = route.call_args.kwargs["selected_target"]
        forwarded = route.call_args.args[1]
        self.assertEqual(selected.api_type, "bedrock")
        self.assertEqual(selected.model, "amazon.nova-micro-v1:0")
        self.assertNotIn("target_id", forwarded)

    def test_dedicated_gcp_route_does_not_use_configured_targets(self) -> None:
        handler = server_routing.RoutingHandler.__new__(server_routing.RoutingHandler)
        settings = MagicMock(
            model_id="gemma-4-31b-it",
        )
        with (
            patch.object(server_routing, "GoogleAIStudioClient", return_value=settings),
            patch.object(server_routing, "route_prompt", return_value={"ok": True}) as route,
        ):
            result = server_routing.route_gcp_prompt(
                handler,
                {"prompt": "hello", "target_id": "local-target"},
            )

        self.assertTrue(result["ok"])
        selected = route.call_args.kwargs["selected_target"]
        forwarded = route.call_args.args[1]
        self.assertEqual(selected.api_type, "google_ai_studio")
        self.assertEqual(selected.model, "gemma-4-31b-it")
        self.assertNotIn("target_id", forwarded)


if __name__ == "__main__":
    unittest.main()
