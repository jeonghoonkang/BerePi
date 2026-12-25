import base64
import copy
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import attachment_inputs as attachments
import server_routing as routing
from document_support import DOCUMENT_SYSTEM_PROMPT
from test_document_support import hwpx_fixture


def file(name, data):
    return {"name": name, "content_base64": base64.b64encode(data).decode("ascii")}


class AttachmentInputTests(unittest.TestCase):
    def test_explicit_ocr_renders_pdf_pages_and_adds_instructions(self):
        incoming = {"prompt": "내용 요약해주세요", "ocr_reply": True,
                    "files": [file("report.pdf", b"%PDF-1.4")], "system": "existing instruction"}
        with patch.object(attachments, "pdf_text") as text, patch.object(attachments, "pdf_images", return_value=["data:image/png;base64,eA=="]) as images:
            prepared = attachments.prepare_attachments(incoming)
            text.assert_not_called()
            images.assert_called_once()
        self.assertEqual(prepared["prompt"], incoming["prompt"])
        self.assertIn(attachments.OCR_SYSTEM_PROMPT, prepared["system"])
        self.assertIn("existing instruction", prepared["system"])
        self.assertEqual(attachments.prepare_attachments(prepared), prepared)

    def test_ocr_decline_does_not_add_ocr_instruction(self):
        with patch.object(attachments, "pdf_text", return_value="actual text"), patch.object(attachments, "pdf_images") as images:
            prepared = attachments.prepare_attachments({"prompt": "요약", "ocr_reply": False,
                "files": [file("report.pdf", b"%PDF-1.4")]})
            images.assert_not_called()
        self.assertIn("actual text", prepared["prompt"])
        self.assertNotIn(attachments.OCR_SYSTEM_PROMPT, prepared.get("system", ""))

    def test_pdf_summary_and_original_request_reach_all_backends(self):
        incoming = {"prompt": "첨부 문서 요약해 주세요", "ocr_reply": "아니요",
                    "files": [file("FN_CADENCE.pdf", b"%PDF-1.4\n")], "use_memory": False}
        original = copy.deepcopy(incoming)
        with patch.object(attachments, "pdf_text", return_value="Cadence revenue 123"):
            for kind in ("ollama", "openai", "vllm"):
                target = routing.LLMTarget(id="test", name="test", host="localhost", port=1, api_type=kind)
                _, body = routing.build_backend_payload(target, incoming)
                text = body["prompt"] if kind == "ollama" else body["messages"][-1]["content"]
                self.assertIn("첨부 문서 요약해 주세요", text)
                self.assertIn("Cadence revenue 123", text)
                self.assertIn("FN_CADENCE.pdf", text)
                self.assertNotIn("files", body)
        self.assertEqual(incoming, original)

    def test_history_preserves_current_images_and_text(self):
        incoming = {"messages": [{"role": "user", "content": "old"},
                    {"role": "assistant", "content": "previous answer"},
                    {"role": "user", "content": [{"type": "text", "text": "요약"}]}],
                    "files": [file("memo.txt", "문서 내용".encode()),
                              file("misnamed.pdf", b"\x89PNG\r\n\x1a\nrest")]}
        original = copy.deepcopy(incoming)
        prepared = attachments.prepare_attachments(incoming)
        self.assertEqual(prepared["messages"][:2], original["messages"][:2])
        self.assertIn("문서 내용", prepared["messages"][-1]["content"][-1]["text"])
        self.assertTrue(prepared["images"][0].startswith("data:image/png;"))
        self.assertEqual(attachments.prepare_attachments(prepared), prepared)
        self.assertEqual(incoming, original)

    def test_cloud_receives_document_text(self):
        target = routing.LLMTarget(id="cloud", name="cloud", host="localhost", port=1, api_type="bedrock")
        with (patch.object(routing, "BedrockClient") as client,
              patch.object(routing, "record_access"), patch.object(routing, "update_client_stats")):
            client.return_value.converse.return_value = {"response": "summary"}
            routing.execute_prompt(target, {"prompt": "summarize", "files": [file("memo.txt", b"actual text")]}, "test")
            body = client.return_value.converse.call_args.args[0]
            self.assertIn("actual text", body["prompt"])
            self.assertNotIn("files", body)

    def test_invalid_files_fail_before_model_call(self):
        for files in ("invalid", [None], [{}], [file("empty", b"")],
                      [{"name": "x", "content_base64": "!!!!"}],
                      [file("binary.pdf", b"\x00\xff")], [file("binary", b"a\x00b")],
                      [file("a", b"x")] * 11):
            with self.subTest(files=files):
                with self.assertRaises(ValueError):
                    attachments.prepare_attachments({"prompt": "summarize", "files": files})

    def test_text_limit_rejects_without_truncation(self):
        with patch.object(attachments, "MAX_TEXT_BYTES", 3):
            with self.assertRaises(ValueError):
                attachments.prepare_attachments({"files": [file("a", b"ab"), file("b", b"cd")]})

    def test_scanned_pdf_is_not_forwarded_as_empty_prompt(self):
        with (patch.object(attachments, "pdf_text", return_value=""),
              patch.object(attachments, "pdf_images", return_value=["page-image"])):
            body = attachments.prepare_attachments({"prompt": "요약", "files": [file("scan.pdf", b"%PDF-1.4")]})
            self.assertEqual(body["images"], ["page-image"])
            self.assertIn(DOCUMENT_SYSTEM_PROMPT, body["system"])

    def test_hwpx_text_reaches_models_without_ocr(self):
        for kind in ("ollama", "openai", "vllm"):
            target = routing.LLMTarget(id="test", name="test", host="localhost", port=1, api_type=kind)
            _, body = routing.build_backend_payload(target, {"prompt": "요약해 주세요",
                "files": [file("보고서.hwpx", hwpx_fixture())]})
            text = body["prompt"] if kind == "ollama" else body["messages"][-1]["content"]
            self.assertIn("한글 보고서", text)
            self.assertIn("요약해 주세요", text)

    def test_image_document_mode_uses_current_request_only(self):
        for kind in ("ollama", "openai", "vllm"):
            target = routing.LLMTarget(id="test", name="test", host="localhost", port=1, api_type=kind)
            for prompt, expected in (("이 문서를 요약해 주세요", True), ("사진 설명", False),
                                     ("문서가 아닙니다", False)):
                with self.subTest(kind=kind, prompt=prompt):
                    _, body = routing.build_backend_payload(target, {
                        "messages": [{"role": "user", "content": "이전 문서 요청"},
                                     {"role": "user", "content": prompt}], "images": ["image"]})
                    system = body.get("system", "") if kind == "ollama" else "\n".join(
                        row["content"] for row in body["messages"] if row["role"] == "system")
                    self.assertEqual(DOCUMENT_SYSTEM_PROMPT in system, expected)

    def test_poppler_failure_and_limits(self):
        with patch.object(attachments.shutil, "which", return_value=None):
            with self.assertRaisesRegex(ValueError, "Poppler"):
                attachments.pdf_text(b"%PDF-1.4")
        def poppler(command, **kwargs):
            if command[0] == "pdfinfo":
                return subprocess.CompletedProcess(command, 0, stdout=b"Pages: 1\n")
            Path(command[-1]).write_bytes(b"\x0c")
            return subprocess.CompletedProcess(command, 0)
        with (patch.object(attachments.shutil, "which", return_value="poppler"),
              patch.object(attachments.subprocess, "run", side_effect=poppler)):
            self.assertEqual(attachments.pdf_text(b"%PDF-1.4"), "")
            with patch.object(attachments, "MAX_PDF_PAGES", 0):
                with self.assertRaisesRegex(ValueError, "페이지"):
                    attachments.pdf_text(b"%PDF-1.4")


if __name__ == "__main__":
    unittest.main()
