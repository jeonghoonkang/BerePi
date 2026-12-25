import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import bot


class OcrConversationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tasks = []
        self.context = SimpleNamespace(user_data={}, application=SimpleNamespace(create_task=self.create_task))
        remote = SimpleNamespace(file_path="/scan.pdf", download_as_bytearray=AsyncMock(return_value=b"%PDF-1.4\n"))
        self.document = SimpleNamespace(file_size=9, file_name="scan.pdf", mime_type="application/pdf", get_file=AsyncMock(return_value=remote))
        self.update = self.make_update(self.document)
        self.allowed = patch.object(bot, "is_allowed_user", return_value=True)
        self.prompt = patch.object(bot, "prompt_from_update", return_value="original request")
        self.allowed.start()
        self.prompt.start()

    def create_task(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.append(task)
        return task

    def use_binary(self):
        remote = SimpleNamespace(file_path="/data.bin", download_as_bytearray=AsyncMock(return_value=b"\x00\xffdata"))
        self.document.file_name = "data.bin"
        self.document.get_file = AsyncMock(return_value=remote)

    def make_update(self, document=None, room=1):
        return SimpleNamespace(
            effective_chat=SimpleNamespace(id=room, type="private"),
            effective_user=SimpleNamespace(id=7),
            message=SimpleNamespace(document=document, photo=[], reply_to_message=None,
                                    message_thread_id=None, reply_text=AsyncMock()))

    async def asyncTearDown(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.prompt.stop()
        self.allowed.stop()

    async def test_file_waits_then_unmentioned_reply_uses_original_prompt(self):
        self.use_binary()
        with patch.object(bot, "process_prompt", new_callable=AsyncMock) as process:
            await bot.handle_prompt(self.update, self.context)
            process.assert_not_awaited()
            self.assertIn("binary", self.update.message.reply_text.call_args.args[0])
            reply = self.make_update()
            # Group confirmations do not need to mention the bot a second time.
            with (patch.object(bot, "prompt_from_update", return_value=""),
                  patch.object(bot, "message_text", return_value="OCR 실행"),
                  patch.object(bot, "bot_usernames", return_value=set())):
                await bot.handle_prompt(reply, self.context)
            args = process.call_args.args
            self.assertEqual(args[2], "original request")
            self.assertEqual(args[3]["ocr_reply"], "OCR 실행")
            self.assertEqual(args[3]["files"][0]["name"], "data.bin")
            self.assertFalse(self.context.user_data["ocr_pending"])

    async def test_no_and_timeout_send_without_opt_in(self):
        self.use_binary()
        with patch.object(bot, "process_prompt", new_callable=AsyncMock) as process:
            await bot.handle_prompt(self.update, self.context)
            with (patch.object(bot, "message_text", return_value="아니요"),
                  patch.object(bot, "bot_usernames", return_value=set())):
                await bot.handle_prompt(self.make_update(), self.context)
            self.assertEqual(process.call_args.args[3]["ocr_reply"], "아니요")
            with patch.object(bot.asyncio, "sleep", new_callable=AsyncMock):
                await bot.handle_prompt(self.update, self.context)
                await self.tasks[-1]
            self.assertEqual(process.call_args.args[3]["ocr_reply"], "")
            self.assertEqual(process.await_count, 2)

    async def test_initial_ocr_request_sends_file_immediately(self):
        with (patch.object(bot, "process_prompt", new_callable=AsyncMock) as process,
              patch.object(bot, "prompt_from_update", return_value="첨부 파일 OCR 해주세요")):
            await bot.handle_prompt(self.update, self.context)
            process.assert_awaited_once()
            self.assertTrue(process.call_args.args[3]["ocr_reply"])
            self.assertEqual(process.call_args.args[2], "첨부 파일 OCR 해주세요")
            self.assertEqual(process.call_args.args[3]["files"][0]["name"], "scan.pdf")
            self.update.message.reply_text.assert_not_awaited()
            self.assertFalse(self.tasks)
            self.assertFalse(self.context.user_data["ocr_pending"])

    async def test_other_room_does_not_consume_pending_file(self):
        self.use_binary()
        with patch.object(bot, "process_prompt", new_callable=AsyncMock):
            await bot.handle_prompt(self.update, self.context)
            await bot.handle_prompt(self.make_update(room=2), self.context)
            self.assertIn("1:0", self.context.user_data["ocr_pending"])

    async def test_pdf_and_hwpx_are_sent_immediately_with_original_request(self):
        from test_document_support import hwpx_fixture
        for name, content in (("scan.pdf", b"%PDF-1.4"), ("report.hwpx", hwpx_fixture())):
            remote = SimpleNamespace(file_path="/" + name, download_as_bytearray=AsyncMock(return_value=content))
            self.document.file_name = name
            self.document.get_file = AsyncMock(return_value=remote)
            with patch.object(bot, "process_prompt", new_callable=AsyncMock) as process:
                await bot.handle_prompt(self.update, self.context)
                self.assertEqual(process.call_args.args[2], "original request")
                self.assertEqual(process.call_args.args[3]["files"][0]["name"], name)
                self.assertFalse(process.call_args.args[3]["ocr_reply"])
                self.update.message.reply_text.assert_not_awaited()
                self.assertFalse(self.tasks)

    async def test_image_document_word_stays_in_request_without_ocr_question(self):
        remote = SimpleNamespace(file_path="/image.jpg", download_as_bytearray=AsyncMock(return_value=b"\xff\xd8\xffdata"))
        self.document.file_name = "image.jpg"
        self.document.get_file = AsyncMock(return_value=remote)
        for prompt in ("문서 요약", "사진 설명"):
            with (patch.object(bot, "process_prompt", new_callable=AsyncMock) as process,
                  patch.object(bot, "prompt_from_update", return_value=prompt)):
                await bot.handle_prompt(self.update, self.context)
                self.assertEqual(process.call_args.args[2], prompt)
                self.assertFalse(process.call_args.args[3]["ocr_reply"])
                self.update.message.reply_text.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
