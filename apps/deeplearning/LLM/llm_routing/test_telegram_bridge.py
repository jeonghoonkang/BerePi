import json
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch
import urllib.error

from telegram_bridge import TelegramBridge, TelegramAPIError, read_json, split_reply
import server_routing as routing

TOKEN = '123456:' + 'A' * 30


class TelegramBridgeTests(unittest.TestCase):
    def test_korean_command_list_needs_no_llm_and_preserves_group_addressing(self):
        self.poll(self.update('명령어', update_id=101))
        text = '\n'.join(item['text'] for item in self.sent)
        for command in ('/help', '/ask', '기억해', '기억내용', '기억킬', '기억사진',
                        '파일선택', 'OCR 실행', '아침알림 켜기', '아침알림 끄기', '아침알림 상태'):
            self.assertIn(command, text)
        self.route.assert_not_called()
        count = len(self.sent)
        self.poll(self.update('명령어', update_id=102, chat=-100, kind='group'))
        self.assertEqual(len(self.sent), count)
        self.poll(self.update('@' + self.bridge._username + ' 명령어', update_id=103, chat=-100, kind='group'))
        self.assertGreater(len(self.sent), count)
        self.route.assert_not_called()

    def test_help_confirmation(self):
        self.poll(self.update('사용방법'))
        self.assertIn('AI 텔레그램 사용법 말씀이죠?', self.sent[-1]['text'])
        def click(uid, seq, chat, data):
            self.poll({'update_id': seq, 'callback_query': {'id': str(seq), 'from': {'id': uid},
                'message': {'message_id': 10, 'chat': {'id': chat}}, 'data': data}})
        no = self.sent[-1]['reply_markup']['inline_keyboard'][0][1]['callback_data']
        click(42, 2, 42, no)
        self.assertIn('취소', self.sent[-1]['text'])
        self.poll(self.update('사용법', 3, chat=-100, kind='group'))
        yes = self.sent[-1]['reply_markup']['inline_keyboard'][0][0]['callback_data']
        click(43, 4, -100, yes)
        self.assertEqual(len(self.sent), 3)
        click(42, 5, -100, yes)
        self.assertIn('/ask', self.sent[-1]['text'])
        self.assertNotIn('사용자 ID: 42', self.sent[-1]['text'])
        click(42, 6, -100, yes)
        self.assertEqual(len(self.sent), 4)
        self.route.assert_not_called()
        self.poll(self.update('사용법 알려줘', 7))
        self.route.assert_called_once()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.route = Mock(return_value={'response': '회신입니다.'})
        self.bridge = TelegramBridge(root / 'settings.json', root / 'state.json', self.route,
            identity=lambda: {'ip': '192.0.2.10', 'port': 4004})
        self.config = self.bridge.save({'enabled': True, 'bot_token': TOKEN, 'allowed_user_ids': '42'})
        self.updates = []
        self.sent = []
        self.bridge.api = Mock(side_effect=self.fake_api)

    def test_status_after_settings_change_excludes_bot_token(self):
        self.bridge.save({'target_id': 'chosen', 'request_timeout': 180})
        status = self.bridge.status()
        self.assertEqual(status['target_id'], 'chosen')
        self.assertEqual(status['request_timeout'], 180)
        self.assertTrue(status['token_configured'])
        self.assertEqual(status['router_port'], 4004)
        self.assertNotIn('bot_token', status)
        self.assertNotIn(TOKEN, json.dumps(status))

    def fake_api(self, token, method, payload=None, timeout=15):
        if method == 'getMe':
            return {'id': 123456, 'username': 'router_bot', 'first_name': 'BerePi Router'}
        if method == 'getWebhookInfo':
            return {'url': ''}
        if method == 'getUpdates':
            return self.updates
        if method in ('answerCallbackQuery', 'editMessageReplyMarkup'):
            return True
        if method == 'sendMessage':
            self.sent.append(payload)
            return {'message_id': 10}
        raise AssertionError(method)

    def update(self, text='질문입니다.', update_id=1, user=42, chat=42, kind='private', **extras):
        return {'update_id': update_id, 'message': {'message_id': update_id, 'text': text,
            'from': {'id': user}, 'chat': {'id': chat, 'type': kind}, **extras}}

    def poll(self, update):
        self.updates = [update]
        self.bridge.poll_once()

    def file_update(self, update_id=1, *, name='report.pdf', caption='내용 요약해주세요', **extras):
        return self.update(None, update_id, caption=caption,
                           document={'file_id': 'file-1', 'file_name': name, 'file_size': 100}, **extras)

    def mock_download(self):
        self.bridge.download_file = Mock(return_value={'name': 'report.pdf', 'content_base64': 'JVBERi0='})

    def stored_library(self):
        import base64
        from document_library import DocumentLibrary
        library = DocumentLibrary(Path(self.temp.name) / 'documents', Mock(return_value={'response':'done'}))
        ids = []
        for content in (b'one', b'two'):
            with patch.object(library, '_launch'):
                job = library.submit({'files':[{'name':'출장.txt','content_base64':base64.b64encode(content).decode()}]})['job']['id']
            library._run(job, {})
            ids.append(job)
        self.bridge.document_library = lambda: library
        return library, ids

    def test_stored_duplicate_selection_survives_restart(self):
        import unicodedata
        library, _ = self.stored_library()
        self.poll(self.update(unicodedata.normalize('NFD','출장.txt')+' 요약'))
        self.route.assert_not_called()
        self.assertIn('파일선택 1', self.sent[-1]['text'])
        self.bridge = TelegramBridge(self.bridge.config_path, self.bridge.state_path, self.route,
                                     document_library=lambda: library)
        self.bridge.api = Mock(side_effect=self.fake_api)
        self.poll(self.update('파일선택 2', 2))
        self.assertEqual(self.route.call_args.args[0]['files'][0]['content_base64'], 'dHdv')
        self.assertFalse(read_json(self.bridge.state_path)['file_choices'])

    def test_stored_deleted_selection_requires_reupload(self):
        library, ids = self.stored_library()
        self.poll(self.update('출장.txt 요약'))
        library.delete(ids[1], confirmed=True, mode='source')
        self.poll(self.update('파일선택 2', 2))
        self.route.assert_not_called()
        self.assertIn('다시 업로드', self.sent[-1]['text'])

    def test_stored_unique_original_and_missing_original(self):
        library, ids = self.stored_library()
        library.delete(ids[1], confirmed=True, mode='source')
        self.poll(self.update('출장.txt 요약'))
        self.assertEqual(self.route.call_args.args[0]['files'][0]['content_base64'], 'b25l')
        self.route.reset_mock()
        library.delete(ids[0], confirmed=True, mode='source')
        self.poll(self.update('출장.txt 요약', 2))
        self.route.assert_not_called()
        self.assertIn('다시 업로드', self.sent[-1]['text'])

    def test_stored_selection_is_scoped_to_topic_and_expires(self):
        self.stored_library()
        self.poll(self.update('@router_bot 출장.txt 요약', chat=-42, kind='supergroup', message_thread_id=10))
        self.poll(self.update('파일선택 1', 2, chat=-42, kind='supergroup', message_thread_id=11))
        self.route.assert_not_called()
        with patch('telegram_bridge.time.time', return_value=10**12):
            self.poll(self.update('파일선택 1', 3, chat=-42, kind='supergroup', message_thread_id=10))
        self.route.assert_not_called()
        self.assertIn('만료', self.sent[-1]['text'])

    def test_stored_selection_cancel_and_invalid_number(self):
        self.stored_library()
        self.poll(self.update('출장.txt 요약'))
        self.poll(self.update('파일선택 9', 2))
        self.assertIn('목록에 있는', self.sent[-1]['text'])
        self.poll(self.update('파일선택 취소', 3))
        self.route.assert_not_called()
        self.assertFalse(read_json(self.bridge.state_path)['file_choices'])

    def test_upload_decline_preserves_prompt_and_does_not_route_confirmation(self):
        self.mock_download()
        self.bridge.save({'target_id': 'chosen', 'model': 'vision'})
        self.poll(self.file_update())
        self.route.assert_not_called()
        self.bridge.download_file.assert_not_called()
        self.assertIn('라우터 IP:', self.sent[-1]['text'])
        self.assertIn('OCR을 실행할까요?', self.sent[-1]['text'])
        self.assertEqual(self.bridge.history.page()['items'][0]['status'], 'awaiting_ocr')
        state = read_json(self.bridge.state_path)
        self.assertNotIn(TOKEN, json.dumps(state))
        self.assertNotIn('content_base64', json.dumps(state))
        self.poll(self.update('아니오', 2))
        self.assertEqual(self.route.call_count, 1)
        payload = self.route.call_args.args[0]
        self.assertEqual(payload['prompt'], '내용 요약해주세요')
        self.assertFalse(payload['ocr_reply'])
        self.assertEqual(payload['target_id'], 'chosen')
        self.assertEqual(payload['model'], 'vision')
        self.assertEqual(payload['files'][0]['name'], 'report.pdf')
        self.assertEqual(self.sent[-1]['reply_parameters']['message_id'], 1)
        self.assertFalse(read_json(self.bridge.state_path)['ocr_requests'])
        self.poll(self.update('아니오', 3))
        self.assertEqual(self.route.call_count, 1)
        self.assertIn('대기 중인 파일 요청이 없습니다', self.sent[-1]['text'])

    def test_group_ocr_reply_matches_sent_question_after_poll_delay(self):
        self.mock_download()
        group = dict(chat=-100, kind='supergroup')
        self.poll(self.update(None, caption='@router_bot 이거 분석해줘',
                              photo=[{'file_id': 'photo'}], **group))
        request = next(iter(read_json(self.bridge.state_path)['ocr_requests'].values()))
        self.assertEqual(request['question_id'], 10)
        reply = dict(message_id=10, **{'from': {'id': 123456}})
        with patch('telegram_bridge.time.time', return_value=request['deadline'] + 30):
            self.poll(self.update('아니오', 2, reply_to_message=reply, message_thread_id=1,
                                  date=int(request['deadline']) - 5, **group))
        self.route.assert_called_once()
        payload = self.route.call_args.args[0]
        self.assertIs(payload['ocr_reply'], False)
        self.assertEqual(payload['prompt'], '이거 분석해줘')
        self.assertIn('‘아니오’를 확인', self.sent[-2]['text'])
        self.assertEqual(self.sent[-2]['reply_parameters']['message_id'], 2)
        self.assertEqual(self.sent[-1]['reply_parameters']['message_id'], 1)
        self.assertFalse(read_json(self.bridge.state_path)['ocr_requests'])

    def test_ocr_wrong_reply_and_other_user_cannot_claim_question(self):
        self.mock_download()
        self.bridge.save({'allowed_user_ids': ['42', '43']})
        group = dict(chat=-100, kind='supergroup')
        self.poll(self.file_update(caption='@router_bot 분석', **group))
        for index, (user, mid) in enumerate([(42, 9), (43, 10)], 2):
            self.poll(self.update('아니오', index, user=user,
                                  reply_to_message={'message_id': mid, 'from': {'id': 123456}}, **group))
        self.route.assert_not_called()
        self.poll(self.update('OCR 실행', 4,
                              reply_to_message={'message_id': 10, 'from': {'id': 123456}}, **group))
        self.assertTrue(self.route.call_args.args[0]['ocr_reply'])
        self.assertIn('OCR 실행을 선택', self.sent[-2]['text'])

    def test_ocr_accept_and_photo_with_empty_caption(self):
        self.mock_download()
        self.poll(self.update(None, photo=[{'file_id': 'small'}, {'file_id': 'large'}]))
        request = next(iter(read_json(self.bridge.state_path)['ocr_requests'].values()))
        self.assertEqual(request['attachment']['file_id'], 'large')
        self.poll(self.update('OCR 실행', 2))
        self.assertTrue(self.route.call_args.args[0]['ocr_reply'])
        self.assertIn('첨부 파일', self.route.call_args.args[0]['prompt'])

    def test_confirmation_survives_restart_and_timeout_runs_once_without_ocr(self):
        self.poll(self.file_update())
        replacement = TelegramBridge(self.bridge.config_path, self.bridge.state_path, self.route)
        replacement.api = Mock(side_effect=self.fake_api)
        replacement.download_file = Mock(return_value={'name': 'report.pdf', 'content_base64': 'JVBERi0='})
        with patch('telegram_bridge.time.time', return_value=10**12):
            replacement.poll_once()
            replacement.poll_once()
        self.assertEqual(self.route.call_count, 1)
        self.assertFalse(self.route.call_args.args[0]['ocr_reply'])
        self.assertIn('60초 동안 선택이 없어', self.sent[-2]['text'])
        self.assertEqual(self.sent[-1]['reply_parameters']['message_id'], 1)
        self.assertFalse(read_json(self.bridge.state_path)['ocr_requests'])

    def test_cancel_and_new_file_replace_pending_request(self):
        self.mock_download()
        self.poll(self.file_update())
        self.poll(self.file_update(2, name='second.txt', caption='두 번째 파일 요약'))
        self.assertIn('교체했습니다', self.sent[-1]['text'])
        self.poll(self.update('취소', 3))
        self.route.assert_not_called()
        self.bridge.download_file.assert_not_called()
        self.assertFalse(read_json(self.bridge.state_path)['ocr_requests'])
        statuses = {i['message_id']: i['status'] for i in self.bridge.history.page()['items']}
        self.assertEqual(statuses[1], 'cancelled')
        self.assertEqual(statuses[2], 'cancelled')

    def test_confirmations_are_scoped_to_user_chat_and_topic(self):
        self.mock_download()
        self.bridge.save({'allowed_user_ids': ['42', '43']})
        self.poll(self.file_update(chat=-100, kind='supergroup', message_thread_id=7,
                                   caption='@router_bot 원래 요청'))
        self.poll(self.update('아니오', 2, user=43))
        self.poll(self.update('아니오', 3))
        self.poll(self.update('@router_bot 아니오', 4, chat=-100, kind='supergroup', message_thread_id=8))
        self.route.assert_not_called()
        self.poll(self.update('아니오', 5, chat=-100, kind='supergroup', message_thread_id=7))
        self.assertEqual(self.route.call_count, 1)
        self.assertEqual(self.route.call_args.args[0]['prompt'], '원래 요청')

    def test_unauthorized_upload_and_revoked_timeout_never_download(self):
        self.mock_download()
        self.poll(self.file_update(user=99))
        self.assertNotIn('ocr_requests', read_json(self.bridge.state_path))
        self.poll(self.file_update(2))
        self.bridge.save({'allowed_user_ids': []})
        self.updates = [self.update('/id', 3)]
        with patch('telegram_bridge.time.time', return_value=10**12):
            self.bridge.poll_once()
        self.route.assert_not_called()
        self.bridge.download_file.assert_not_called()
        self.assertFalse(read_json(self.bridge.state_path)['ocr_requests'])

    def test_download_and_model_errors_reply_with_router_identity(self):
        self.mock_download()
        self.bridge.download_file.side_effect = OSError('download unavailable')
        self.poll(self.file_update())
        self.poll(self.update('아니오', 2))
        self.assertIn('download unavailable', self.sent[-1]['text'])
        self.assertIn('라우터 IP:', self.sent[-1]['text'])
        self.route.assert_not_called()
        self.bridge.download_file.side_effect = None
        self.route.side_effect = ValueError('PDF는 1~20페이지를 지원합니다.')
        self.poll(self.file_update(3))
        self.poll(self.update('아니오', 4))
        self.assertIn('PDF는 1~20페이지', self.sent[-1]['text'])
        self.assertEqual(self.bridge.history.page()['items'][1]['status'], 'error')

    def test_access_revoked_during_download_prevents_model_call(self):
        self.poll(self.file_update())
        def download(*args):
            self.bridge.save({'allowed_user_ids': []})
            return {'name': 'report.pdf', 'content_base64': 'JVBERi0='}
        self.bridge.download_file = Mock(side_effect=download)
        self.poll(self.update('아니오', 2))
        self.route.assert_not_called()
        self.assertFalse(read_json(self.bridge.state_path)['ocr_requests'])

    def test_download_uses_getfile_and_checks_actual_size_and_safe_path(self):
        attachment = {'file_id': 'id', 'file_name': 'report.txt'}
        self.bridge.api = Mock(return_value={'file_path': 'documents/file.txt'})
        with patch('telegram_bridge.urllib.request.urlopen') as open_url:
            open_url.return_value.__enter__.return_value = BytesIO(b'actual contents')
            file = self.bridge.download_file(TOKEN, attachment)
            self.assertEqual(file['content_base64'], 'YWN0dWFsIGNvbnRlbnRz')
            self.assertIn('/file/bot' + TOKEN + '/documents/file.txt', open_url.call_args.args[0])
        self.bridge.api.assert_called_with(TOKEN, 'getFile', {'file_id': 'id'})
        for path in ('https://evil.test/file', '../secret', '/etc/passwd', 'file?token=x'):
            self.bridge.api.return_value = {'file_path': path}
            with self.assertRaises(ValueError):
                self.bridge.download_file(TOKEN, attachment)
        self.bridge.api.return_value = {'file_path': 'documents/file.txt'}
        with patch('telegram_bridge.MAX_BYTES', 4), patch('telegram_bridge.urllib.request.urlopen') as open_url:
            open_url.return_value.__enter__.return_value = BytesIO(b'12345')
            with self.assertRaises(ValueError):
                self.bridge.download_file(TOKEN, attachment)
        with self.assertRaises(ValueError):
            self.bridge.download_file(TOKEN, {'file_id': 'id', 'file_size': 21 * 1024 * 1024})

    def test_prompt_dispatch_reply_and_durable_offset(self):
        self.poll(self.update())
        payload = self.route.call_args.args[0]
        self.assertEqual(payload['prompt'], '질문입니다.')
        self.assertEqual(payload['user_id'], 'telegram:123456:42:42:0')
        self.assertEqual(self.sent[0]['chat_id'], 42)
        self.assertEqual(self.sent[0]['text'].split('\n\n', 1)[1], '회신입니다.')
        self.assertIn('라우터 IP: 192.0.2.10:4004', self.sent[0]['text'])
        self.assertIn('봇: BerePi Router (@router_bot)', self.sent[0]['text'])
        self.assertEqual(self.sent[0]['reply_parameters']['message_id'], 1)
        self.assertEqual(read_json(self.bridge.state_path)['offset'], 2)
        self.bridge.poll_once()  # Same update returned again, already claimed.
        self.assertEqual(self.route.call_count, 1)
        self.assertEqual(len(self.sent), 1)

    def test_permissions_fail_closed_but_id_discovery_needs_no_llm(self):
        self.bridge.save({'allowed_user_ids': []})
        self.poll(self.update())
        self.route.assert_not_called()
        self.assertIn('허용되지 않은 사용자', self.sent[0]['text'])
        self.poll(self.update('/id', 2))
        self.route.assert_not_called()
        self.assertIn('사용자 ID: 42', self.sent[1]['text'])
        self.assertIn('기억 ID: telegram:123456:42:42:0', self.sent[1]['text'])
        self.bridge.save({'allowed_chat_ids': [-100]})
        self.poll(self.update('/id', 3))
        self.assertEqual(len(self.sent), 2)

    def test_group_mentions_topics_and_other_bots_are_isolated(self):
        self.poll(self.update('일반 대화', 1, chat=-100, kind='supergroup'))
        self.route.assert_not_called()
        self.poll(self.update('/ask@other_bot 질문', 2, chat=-100, kind='supergroup'))
        self.route.assert_not_called()
        self.poll(self.update('/ask@router_bot 회의 요약', 3, chat=-100, kind='supergroup', message_thread_id=7))
        payload = self.route.call_args.args[0]
        self.assertEqual(payload['prompt'], '회의 요약')
        self.assertEqual(payload['user_id'], 'telegram:123456:42:-100:7')
        self.assertEqual(self.sent[0]['message_thread_id'], 7)
        self.poll(self.update('@router_bot 안녕', 4, chat=-100, kind='supergroup'))
        self.assertEqual(self.route.call_args.args[0]['prompt'], '안녕')
        self.poll(self.update('/ask@router_bot 개인 질문', 5))
        self.assertEqual(self.route.call_args.args[0]['prompt'], '개인 질문')

    def test_long_emoji_reply_is_split_and_all_segments_are_preserved(self):
        response = '한글🙂' * 3000
        self.route.return_value = {'response': response}
        self.poll(self.update())
        while read_json(self.bridge.state_path)['pending']:
            self.bridge.poll_once()
        self.assertEqual(''.join(message['text'].split('\n\n', 1)[1] for message in self.sent), response)
        self.assertTrue(all('192.0.2.10:4004' in message['text'] and '@router_bot' in message['text'] for message in self.sent))
        self.assertTrue(all(len(message['text'].encode('utf-16-le')) // 2 <= 3800 for message in self.sent))
        self.assertEqual(read_json(self.bridge.history.path)['items'][0]['response'], response)
        preview = self.bridge.history.page()['items'][0]
        self.assertEqual(len(preview['response']), 8000)
        self.assertTrue(preview['response_truncated'])
        self.assertEqual(self.route.call_count, 1)

    def test_repeated_at_mentions_and_whitespace_are_accepted_without_altering_question(self):
        for index, text in enumerate(('@@router_bot 일정 정리해 주세요',
                                      '@@@ROUTER_BOT\n일정 정리해 주세요',
                                      '@router_bot\t일정 정리해 주세요'), 1):
            self.poll(self.update(text, index, chat=-100, kind='supergroup', message_thread_id=7))
            self.assertEqual(self.route.call_args.args[0]['prompt'], '일정 정리해 주세요')
            self.assertEqual(self.sent[-1]['message_thread_id'], 7)
            self.assertEqual(self.bridge.history.page()['items'][0]['text'], text)
        self.assertEqual(self.route.call_count, 3)

    def test_duplicate_at_in_slash_command_and_newline_arguments(self):
        for index, text in enumerate(('/ask@@router_bot\n일정 정리', '/ask@router_bot\t일정 정리'), 1):
            self.poll(self.update(text, index, chat=-100, kind='supergroup'))
            self.assertEqual(self.route.call_args.args[0]['prompt'], '일정 정리')
        self.assertEqual(self.route.call_count, 2)

    def test_repeated_at_does_not_match_a_different_bot_or_username_prefix(self):
        for index, text in enumerate(('@@other_bot 질문', '@@router_bot_extra 질문',
                                      '@@router_botx 질문', '/ask@@other_bot 질문'), 1):
            self.poll(self.update(text, index, chat=-100, kind='supergroup'))
        self.route.assert_not_called()
        self.assertEqual(self.sent, [])

    def test_one_time_card_buttons(self):
        def click(update_id, button, user=42, thread=7):
            self.poll({'update_id': update_id, 'callback_query': {
                'id': str(update_id), 'from': {'id':user}, 'data':button['callback_data'],
                'message': {'chat': {'id':42}, 'message_id':10, 'message_thread_id':thread}}})

        with patch('telegram_bridge.discover', return_value=([str(i) for i in range(21)], None)), \
             patch('card_url.fetch', return_value=('src', b'image', False)) as get, \
             patch.object(self.bridge, '_save_photo', return_value=('ocr', {})):
            self.poll(self.update('기억해 명함 https://example.org', message_thread_id=7))
            buttons = self.sent[-1]['reply_markup']['inline_keyboard'][0]
            self.assertEqual([b['text'] for b in buttons], ['명함 계속','명함 중지'])
            self.assertIn('callback_query', next(c.args[2] for c in self.bridge.api.call_args_list
                                                 if c.args[1] == 'getUpdates')['allowed_updates'])
            click(2, buttons[0], user=43)
            click(3, buttons[1], thread=8)
            self.assertEqual(get.call_count, 10)
            click(4, buttons[0])
            self.assertEqual(get.call_count, 20)
            next_buttons = self.sent[-1]['reply_markup']['inline_keyboard'][0]
            self.assertNotEqual(buttons, next_buttons)
            click(5, buttons[0])
            click(6, next_buttons[1])
            self.assertIn('중지했습니다', self.sent[-1]['text'])
            self.assertNotIn('reply_markup', self.sent[-1])
            click(7, next_buttons[0])
            self.assertEqual(get.call_count, 20)
            methods = [c.args[1] for c in self.bridge.api.call_args_list]
            self.assertEqual(methods.count('answerCallbackQuery'), 6)
            self.assertEqual(methods.count('editMessageReplyMarkup'), 2)

    def test_card_batches_wait_for_owner_and_finish_without_refetch(self):
        url = 'https://example.org/cards'
        html = ''.join(f'<img src="/{i}">' for i in range(21)).encode()
        def fetch(src, limit):
            if src == url:
                return url, html, True
            if src.endswith('/4'):
                raise ValueError('20 MiB 초과')
            return src, b'image', False

        with patch('card_url.fetch', side_effect=fetch) as get, patch.object(
                self.bridge, '_save_photo', return_value=('ocr', {})):
            self.poll(self.update(f'기억해 명함 "{url}"'))
            self.assertEqual(get.call_count, 11)
            self.assertIn('남은 11장', self.sent[-1]['text'])
            self.poll(self.update('명함 계속', 2, chat=43))
            self.assertIn('대기 중인 명함 수집이 없습니다', self.sent[-1]['text'])
            self.poll(self.update('명함 계속', 3, user=43))
            self.assertEqual(get.call_count, 11)
            self.poll(self.update('명함 계속', 4))
            self.assertEqual(get.call_count, 21)
            self.assertIn('남은 1장', self.sent[-1]['text'])
            self.poll(self.update('계속', 5))
            self.assertIn('21/21장 · 누적 저장 20장 · 실패 1장', self.sent[-1]['text'])
            self.assertNotIn('처리할까요', self.sent[-1]['text'])
            self.poll(self.update('명함 계속', 6))
            self.assertEqual([c.args[0] for c in get.call_args_list],
                             [url] + [f'https://example.org/{i}' for i in range(21)])

    def test_card_batches_stop_or_expire(self):
        with patch('telegram_bridge.discover', return_value=([str(i) for i in range(11)], None)), \
             patch('card_url.fetch', return_value=('src', b'image', False)) as get, \
             patch.object(self.bridge, '_save_photo', return_value=('ocr', {})):
            self.poll(self.update('기억해 명함 https://example.org'))
            self.poll(self.update('명함 중지', 2))
            self.assertIn('중지했습니다', self.sent[-1]['text'])
            self.poll(self.update('명함 계속', 3))
            self.assertEqual(get.call_count, 10)
            self.poll(self.update('기억해 명함 https://example.org', 4))
            with patch('telegram_bridge.time.time', return_value=9999999999):
                self.poll(self.update('명함 계속', 5))
            self.assertIn('대기 중인 명함 수집이 없습니다', self.sent[-1]['text'])
            self.assertEqual(get.call_count, 20)

    def test_card_web_import_continues_after_failure(self):
        from contextlib import closing
        import sqlite3
        from reliable_layer.memory import ExplicitMemoryStore
        url = 'https://example.org/cards'
        image = bytes.fromhex('89504e470d0a1a0a') + b'card'
        self.route.return_value = {'response':'이름: 홍길동'}
        with patch('card_url.fetch', side_effect=[
                (url, b'<img src="/a"><img src="/a"><img src="/bad"><img data-src="/b">', True),
                ('a',image,False), ValueError('HTTP 404'), ('b',image,False)]):
            self.poll(self.update(f'기억해 명함 "{url}"'))
        self.assertIn('3장 중 2장 저장', self.sent[-1]['text'])
        self.assertIn('HTTP 404', self.sent[-1]['text'])
        store = ExplicitMemoryStore(self.bridge.photo_memory.memory_path)
        with closing(sqlite3.connect(store.category_file(['명함']))) as db:
            self.assertEqual(db.execute('SELECT source_url,image_url,name FROM business_cards ORDER BY image_url').fetchall(),
                             [(url,'https://example.org/'+x,'홍길동') for x in 'ab'])

    def test_album_caption_is_reused_only_in_matching_album(self):
        import base64
        data = bytes.fromhex('89504e470d0a1a0a') + b'card'
        self.bridge.download_file = Mock(return_value={'name':'card.png','content_base64':base64.b64encode(data).decode()})
        self.route.return_value = {'response':'이름: 김하나'}
        self.poll(self.file_update(name='x.png', caption='기억해 명함 "https://example.org"', media_group_id='A'))
        self.poll(self.file_update(2, name='y.png', caption='', media_group_id='A'))
        self.poll(self.file_update(3, name='z.png', caption='', media_group_id='B'))
        items = self.bridge.photo_memory.search('telegram:123456:42:42:0', '명함')
        self.assertEqual(len(items), 2)
        self.assertTrue(all(item['metadata']['source_url']=='https://example.org' for item in items))

    def test_card_direct_image_excludes_logo(self):
        image = bytes.fromhex('89504e470d0a1a0a') + b'logo'
        self.route.return_value = {'response':'NOT_A_CARD'}
        with patch('card_url.fetch', return_value=('url',image,False)):
            self.poll(self.update('기억해 명함 https://example.org/logo.png'))
        self.assertIn('명함이 아닌', self.sent[-1]['text'])
        self.assertEqual(self.bridge.photo_memory.search('telegram:123456:42:42:0', ''), [])

    def test_card_blocks_private_addresses(self):
        from card_url import fetch
        with self.assertRaisesRegex(ValueError,'내부망'):
            fetch('http://127.0.0.1/', 1024)

    def test_card_category_storage_and_ocr_removal(self):
        import base64
        import json
        import sqlite3
        from contextlib import closing
        from reliable_layer.memory import ExplicitMemoryStore
        from memory_management import memory_page
        from business_card import parse_card

        owner = 'telegram:123456:42:42:0'
        photos = self.bridge.photo_memory
        self.bridge.download_file = Mock(return_value={'name': 'card.png',
            'content_base64': base64.b64encode(bytes.fromhex('89504e470d0a1a0a') + b'card').decode()})
        fields = dict(name='홍길동', company='테스트', title='이사', phone='010-1234-5678',
                      email='test@example.org', address='서울')
        raw = '\n'.join(fields.values())
        self.route.return_value = {'response': '~~~' + json.dumps(dict(fields, ocr=raw)) + '~~~'}
        self.poll(self.file_update(name='card.png', caption='기억해 명함'))
        self.assertIn('company', self.route.call_args.args[0]['prompt'])
        store = ExplicitMemoryStore(photos.memory_path)
        store.remember(owner, '다른 기억', {'category_path':['업무']})
        db = store.category_file(['명함'])
        self.assertTrue(store.category_file(['업무']).is_file())
        self.assertNotEqual(db, store.category_file(['업무']))
        item, = memory_page(photos.memory_path, owner, category='명함')['items']
        self.assertEqual(item['content'], raw)
        self.assertEqual(item['metadata']['business_card'], fields)
        self.assertEqual(photos.search(owner, '명함 홍길동')[0]['id'], item['id'])
        self.assertEqual(parse_card('이름: 홍길동\n' + raw)[1]['email'], fields['email'])
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute('SELECT name,company,title,phone,email,address,ocr FROM business_cards WHERE user_id=?',
                                          (owner,)).fetchone(), (*fields.values(), raw))
        photos.delete_ocr(owner, item['id'])
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM business_cards').fetchone()[0], 0)
        self.assertNotIn('business_card', photos.search(owner,'명함')[0]['metadata'])

    def test_photo_memory_caption_and_search_upload_original(self):
        import base64
        image = b'\x89PNG\r\n\x1a\noriginal image bytes'
        self.bridge.download_file = Mock(return_value={'name': 'capture.png', 'content_base64': base64.b64encode(image).decode()})
        self.route.return_value = {'response': '영수증 금액 12345', 'target_host': 'vision-server'}
        self.poll(self.file_update(name='capture.png', caption='기억해 영수증'))
        self.assertTrue(self.route.call_args.args[0]['ocr_reply'])
        self.assertFalse(self.route.call_args.args[0]['use_memory'])
        self.assertIn('기억했습니다', self.sent[-1]['text'])
        self.assertIn('사진으로 저장하겠습니다.',self.sent[-2]['text'])
        self.assertTrue(list(self.bridge.photo_memory.root.glob('**/ocr/*/*.txt')))
        owner = 'telegram:123456:42:42:0'
        items = self.bridge.photo_memory.search(owner, '영수증 12345')
        self.assertEqual(len(items), 1)
        self.assertEqual(self.bridge.photo_memory.path(owner, items[0]['metadata']['image_id']).read_bytes(), image)
        self.assertEqual(self.bridge.photo_memory.search('another-owner', '영수증'), [])
        self.bridge._send_saved_photo = Mock()
        self.route.reset_mock()
        self.poll(self.update('사진 검색 12345', 2))
        self.route.assert_not_called()
        self.assertIsNotNone(read_json(self.bridge.state_path)['pending'])
        self.bridge.poll_once()
        self.bridge._send_saved_photo.assert_called_once()
        self.assertIsNone(read_json(self.bridge.state_path)['pending'])

    def test_unified_search_sends_text_and_photo_without_model(self):
        from reliable_layer.memory import ExplicitMemoryStore
        owner = 'telegram:123456:42:42:0'
        photos = self.bridge.photo_memory
        image = photos.save_image(owner, b'\xff\xd8\xffimage')
        photos.remember(owner, image, '베트남 영수증', '기억해 영수증')
        ExplicitMemoryStore(photos.memory_path).remember(owner, '베트남 출장')
        self.bridge._send_saved_photo = Mock()
        self.poll(self.update('/ask 기억검색 베트남'))
        self.assertIn('검색 중', self.sent[-2]['text'])
        self.assertIn('베트남 출장', self.sent[-1]['text'])
        self.assertIn('베트남 영수증', self.sent[-1]['text'])
        self.bridge.poll_once()
        self.bridge._send_saved_photo.assert_called_once()
        self.route.assert_not_called()

    def test_remembered_photo_command_returns_images_without_model_and_guides_deleted_original(self):
        owner = 'telegram:123456:42:42:0'
        image_id = self.bridge.photo_memory.save_image(owner,b'\xff\xd8\xffimage')
        self.bridge.photo_memory.remember(owner,image_id,'영수증 1000','기억해 영수증')
        self.bridge._send_saved_photo = Mock()
        self.poll(self.update('기억사진'))
        self.route.assert_not_called()
        self.assertIn('1건',self.sent[-1]['text'])
        self.bridge.poll_once()
        self.bridge._send_saved_photo.assert_called_once()
        self.bridge.photo_memory.path(owner,image_id).unlink()
        self.poll(self.update('기억사진 영수증',2))
        self.assertIn('다시 업로드',self.sent[-1]['text'])
        self.route.assert_not_called()

    def test_photo_followup_remember_and_failed_ocr_cleanup(self):
        import base64
        self.bridge.download_file = Mock(return_value={'name': 'photo.jpg', 'content_base64': base64.b64encode(b'\xff\xd8\xffimage').decode()})
        self.poll(self.file_update(caption=''))
        self.route.side_effect = RuntimeError('vision unavailable')
        self.poll(self.update('기억해', 2))
        self.assertFalse(read_json(self.bridge.state_path)['ocr_requests'])
        self.assertIn('vision unavailable', self.sent[-1]['text'])
        self.assertEqual(list(self.bridge.photo_memory.root.rglob('*.jpg')), [])

    def test_saved_photo_multipart_contains_original_and_chat_context(self):
        image = b'\xff\xd8\xfforiginal'
        owner = 'telegram:123456:42:42:0'
        image_id = self.bridge.photo_memory.save_image(owner, image)
        pending = {'photos': [image_id], 'photo_next': 0, 'photo_owner': owner,
                   'chat_id': -100, 'thread_id': 7, 'reply_to': 2}
        with patch('telegram_bridge.urllib.request.urlopen') as open_url:
            open_url.return_value.__enter__.return_value = BytesIO(b'{"ok": true}')
            self.bridge._send_saved_photo(TOKEN, pending)
            request = open_url.call_args.args[0]
            self.assertTrue(request.full_url.endswith('/sendPhoto'))
            self.assertIn(image, request.data)
            self.assertIn(b'message_thread_id', request.data)
            self.assertIn(b'reply_parameters', request.data)

    def test_photo_search_parser_and_unsafe_image_id(self):
        from photo_memory import search_query
        self.assertEqual(search_query('사진 내용에서 영수증 검색해줘'), '영수증')
        self.assertEqual(search_query('사진 검색 카드'), '카드')
        self.assertIsNone(search_query('일반 질문'))
        with self.assertRaises(ValueError):
            self.bridge.photo_memory.path('owner', '../secret')

    def test_pdf_progress_is_sent_before_final_response(self):
        def route(payload):
            payload.progress('PDF 진행 20/45페이지 · 완료 1구간')
            self.assertIn('20/45', self.sent[-1]['text'])
            return {'response': '최종 통합 결과'}
        self.route.side_effect = route
        self.poll(self.update('문서 요약'))
        self.assertIn('최종 통합 결과', self.sent[-1]['text'])
        self.assertIn('20/45', self.bridge.history.page()['items'][0]['progress'])

    def test_nested_backend_error_is_reported_in_telegram(self):
        def route(payload):
            try:
                raise TimeoutError('real backend timed out')
            except Exception as exc:
                raise RuntimeError('all models failed') from exc
        self.route.side_effect = route
        self.poll(self.update('문서 요약'))
        self.assertIn('real backend timed out', self.sent[-1]['text'])

    def test_memory_commands_send_notice_before_processing_and_final_result(self):
        commands = ('기억해 내일 회의', '기억해: 보고서 작성', '기억내용', '기억 내용',
                    '기억내용 원본', '기억 내용 원본', '저장킬 회의', '저장킬 확인 ' + 'a' * 32, '기억킬 회의', '기억킬 확인 ' + 'a' * 32, '기억킬 취소 ' + 'a' * 32,
                    '/ask 기억내용')
        def route(payload):
            self.assertTrue('잠시 기다려 주세요' in self.sent[-1]['text'] or '삭제 진행을 시작합니다' in self.sent[-1]['text'])
            item = self.bridge.history.page()['items'][0]
            self.assertEqual(item['acknowledgement_status'], 'sent')
            self.assertEqual(item['status'], 'processing')
            return {'response': '기억 처리 결과'}
        self.route.side_effect = route
        for index, command in enumerate(commands, 1):
            with self.subTest(command=command):
                self.poll(self.update(command, index))
                self.assertEqual(len(self.sent), index * 2)
                if command.startswith('기억해'):
                    self.assertIn('기억하겠습니다', self.sent[-2]['text'])
                if '기억내용' in command or '기억 내용' in command:
                    self.assertIn('기억 내용을 확인 중입니다', self.sent[-2]['text'])
                self.assertIn('라우터 IP:', self.sent[-2]['text'])
                self.assertIn('@router_bot', self.sent[-2]['text'])
                self.assertIn('기억 처리 결과', self.sent[-1]['text'])
                self.assertEqual(self.sent[-2]['reply_parameters']['message_id'], index)
                self.assertEqual(self.bridge.history.page()['items'][0]['response'], '기억 처리 결과')
        self.assertEqual(self.bridge.status()['replied'], len(commands) * 2)

    def test_memory_notice_is_scoped_to_authorized_addressed_commands(self):
        self.poll(self.update('기억내용', user=99))
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn('잠시 기다려 주세요', self.sent[0]['text'])
        self.poll(self.update('기억내용', 2, chat=-100, kind='supergroup'))
        self.assertEqual(len(self.sent), 1)
        self.route.assert_not_called()
        self.poll(self.update('@@router_bot 기억내용', 3, chat=-100, kind='supergroup', message_thread_id=7))
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(self.sent[-2]['chat_id'], -100)
        self.assertEqual(self.sent[-2]['message_thread_id'], 7)
        self.assertEqual(self.sent[-2]['reply_parameters']['message_id'], 3)

    def test_ordinary_questions_and_similar_words_do_not_send_memory_notice(self):
        for index, text in enumerate(('일반 질문', '기억해주세요', '기억내용을 알려줘'), 1):
            self.poll(self.update(text, index))
            self.assertEqual(len(self.sent), index)
        self.assertEqual(self.route.call_count, 3)

    def test_failed_notice_does_not_prevent_command_and_final_result(self):
        sends = 0
        def fail_notice(token, method, payload=None, timeout=15):
            nonlocal sends
            if method == 'sendMessage':
                sends += 1
                if sends == 1:
                    raise TelegramAPIError('temporary error ' + TOKEN, code=429)
            return self.fake_api(token, method, payload, timeout)
        self.bridge.api.side_effect = fail_notice
        self.poll(self.update('기억내용'))
        self.route.assert_called_once()
        self.assertEqual(len(self.sent), 1)
        item = self.bridge.history.page()['items'][0]
        self.assertEqual(item['acknowledgement_status'], 'failed')
        self.assertNotIn(TOKEN, item['acknowledgement_error'])
        self.assertEqual(item['delivery_status'], 'sent')
        self.assertEqual(item['response'], '회신입니다.')

    def test_memory_error_still_follows_notice(self):
        self.route.side_effect = ValueError('기억 조회 오류')
        self.poll(self.update('기억내용'))
        self.assertEqual(len(self.sent), 2)
        self.assertIn('잠시 기다려 주세요', self.sent[0]['text'])
        self.assertIn('기억 조회 오류', self.sent[1]['text'])
        self.assertEqual(self.bridge.history.page()['items'][0]['status'], 'error')

    def test_final_retry_after_notice_does_not_resend_notice_or_repeat_memory_action(self):
        sends = 0
        def fail_final(token, method, payload=None, timeout=15):
            nonlocal sends
            if method == 'sendMessage':
                sends += 1
                if sends == 2:
                    raise TelegramAPIError('temporary error', code=429)
            return self.fake_api(token, method, payload, timeout)
        self.bridge.api.side_effect = fail_final
        with self.assertRaises(TelegramAPIError):
            self.poll(self.update('기억해 내일 회의'))
        self.assertEqual(len(self.sent), 1)
        restarted = TelegramBridge(self.bridge.config_path, self.bridge.state_path, Mock())
        restarted.api = Mock(side_effect=self.fake_api)
        restarted.poll_once()
        restarted.route.assert_not_called()
        self.route.assert_called_once()
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(sum('잠시 기다려 주세요' in item['text'] for item in self.sent), 1)

    def test_revoking_access_during_memory_notice_prevents_execution(self):
        def revoke(token, method, payload=None, timeout=15):
            result = self.fake_api(token, method, payload, timeout)
            if method == 'sendMessage':
                self.bridge.save({'allowed_user_ids': []})
            return result
        self.bridge.api.side_effect = revoke
        self.poll(self.update('기억해 내일 회의'))
        self.route.assert_not_called()
        self.assertIsNone(read_json(self.bridge.state_path)['pending'])

    def test_send_retry_after_restart_does_not_execute_prompt_again(self):
        def fail_delivery(token, method, payload=None, timeout=15):
            if method == 'sendMessage':
                raise TelegramAPIError('rate limited', retry_after=2, code=429)
            return self.fake_api(token, method, payload, timeout)
        self.bridge.api.side_effect = fail_delivery
        with self.assertRaises(TelegramAPIError):
            self.poll(self.update('기억해 내일 회의'))
        restarted = TelegramBridge(self.bridge.config_path, self.bridge.state_path, Mock())
        restarted.api = Mock(side_effect=self.fake_api)
        restarted.poll_once()
        restarted.route.assert_not_called()
        self.assertEqual(self.sent[0]['text'].split('\n\n', 1)[1], '회신입니다.')
        self.assertIsNone(read_json(self.bridge.state_path)['pending'])

    def test_stop_during_generation_defers_reply_and_reenable_reuses_outbox(self):
        def route(payload):
            self.bridge.save({'enabled': False})
            return {'response': '생성된 답변'}
        self.route.side_effect = route
        self.poll(self.update())
        self.assertEqual(self.sent, [])
        self.assertIsNotNone(read_json(self.bridge.state_path)['pending'])
        self.bridge.save({'enabled': True})
        self.bridge.poll_once()
        self.assertEqual(self.sent[0]['text'].split('\n\n', 1)[1], '생성된 답변')
        self.assertEqual(self.route.call_count, 1)

    def test_revoked_user_does_not_receive_pending_private_response(self):
        self.route.side_effect = lambda payload: (self.bridge.save({'allowed_user_ids': []}) and {'response': 'private'})
        self.poll(self.update())
        self.assertEqual(self.sent, [])
        self.assertIsNone(read_json(self.bridge.state_path)['pending'])

    def test_permanent_send_failure_does_not_block_other_conversations(self):
        def fail_delivery(token, method, payload=None, timeout=15):
            if method == 'sendMessage':
                raise TelegramAPIError('bot blocked', code=403)
            return self.fake_api(token, method, payload, timeout)
        self.bridge.api.side_effect = fail_delivery
        self.poll(self.update())
        self.assertIsNone(read_json(self.bridge.state_path)['pending'])
        self.bridge.api.side_effect = self.fake_api
        self.poll(self.update(update_id=2))
        self.assertEqual(self.route.call_count, 2)
        self.assertEqual(len(self.sent), 1)

    def test_token_hidden_permissions_private_and_blank_preserves_secret(self):
        public = self.bridge.save({'bot_token': '', 'model': 'qwen'})
        self.assertNotIn(TOKEN, json.dumps(public))
        self.assertEqual(self.bridge.settings()['bot_token'], TOKEN)
        self.assertEqual(os.stat(self.bridge.config_path).st_mode & 0o777, 0o600)
        self.poll(self.update())
        self.assertEqual(os.stat(self.bridge.state_path).st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            self.bridge.save({'allowed_user_ids': 'not-a-number'})
        with self.assertRaises(ValueError):
            self.bridge.save({'enabled': 'false'})
        with self.assertRaises(ValueError):
            self.bridge.save({'request_timeout': 0})

    def test_connection_test_only_reads_bot_and_webhook_without_sending(self):
        self.assertTrue(self.bridge.test_connection()['ok'])
        methods = [call.args[1] for call in self.bridge.api.call_args_list]
        self.assertEqual(methods, ['getMe', 'getWebhookInfo'])
        self.assertEqual(self.sent, [])
        self.route.assert_not_called()

    def test_manual_string_allowlist_is_normalized_without_substring_authorization(self):
        config = read_json(self.bridge.config_path)
        config['allowed_user_ids'] = '142'
        self.bridge.config_path.write_text(json.dumps(config))
        self.poll(self.update(user=42))
        self.route.assert_not_called()
        self.assertEqual(self.bridge.settings()['allowed_user_ids'], ['142'])
    def test_verified_bot_and_users_follow_token_change(self):
        self.assertFalse(self.bridge.status()['bot_id'])
        self.bridge.test_connection()
        status = self.bridge.status()
        self.assertEqual(status['bot_id'], '123456')
        self.assertEqual(status['bot_username'], 'router_bot')
        self.assertEqual(status['allowed_user_ids'], ['42'])
        self.assertNotIn(TOKEN, json.dumps(status))
        changed = self.bridge.save({'bot_token': '654321:' + 'B' * 30})
        self.assertFalse(changed['bot_id'])
        self.assertFalse(changed['bot_username'])

    def test_telegram_startup_output_and_poll_identity(self):
        self.bridge.save({'allowed_user_ids': ['42123', '43123']})
        for interactive in (True, False):
            with patch.object(self.bridge, 'start'), patch('sys.stdout.isatty', return_value=interactive), patch('builtins.print') as output:
                self.bridge.start_on_server_start()
                text = output.call_args.args[0]
                self.assertIn('허용 사용자 2명', text)
                self.assertEqual('***2123, ***3123' in text, interactive)
                self.assertNotIn('42123', text)
                self.assertNotIn(TOKEN, text)
        with patch('builtins.print') as output:
            self.bridge.poll_once()
            self.assertIn('@router_bot · Bot ID ***3456', output.call_args.args[0])
        self.assertEqual(self.bridge.status()['bot_id'], '123456')


    def test_selected_model_and_target_are_forwarded_to_existing_router(self):
        self.bridge.save({'target_id': 'mac', 'model': 'qwen'})
        self.poll(self.update())
        payload = self.route.call_args.args[0]
        self.assertEqual(payload['target_id'], 'mac')
        self.assertEqual(payload['model'], 'qwen')

    def test_process_lease_rejects_duplicate_polling_worker(self):
        import fcntl
        with self.bridge.state_path.with_name(self.bridge.state_path.name + '.poll.lock').open('a+b') as lease:
            fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.bridge._run()
            fcntl.flock(lease.fileno(), fcntl.LOCK_UN)
        self.bridge.api.assert_not_called()
        self.assertIn('다른 라우터', self.bridge.status()['last_error'])

    def test_http_error_never_exposes_token_and_preserves_retry_delay(self):
        bridge = TelegramBridge(self.bridge.config_path, self.bridge.state_path, self.route)
        error = urllib.error.HTTPError(f'https://api.telegram.org/bot{TOKEN}/sendMessage', 429, 'rate limited', {},
            BytesIO(json.dumps({'description': 'token ' + TOKEN, 'parameters': {'retry_after': 3}}).encode()))
        with patch('telegram_bridge.urllib.request.urlopen', side_effect=error):
            with self.assertRaises(TelegramAPIError) as raised:
                bridge.api(TOKEN, 'sendMessage', {})
        self.assertNotIn(TOKEN, str(raised.exception))
        self.assertEqual(raised.exception.retry_after, 3)
        self.assertEqual(raised.exception.code, 429)

    def test_receipt_is_visible_during_generation_and_reply_records_backend_identity(self):
        def route(payload):
            item = self.bridge.history.page()['items'][0]
            self.assertEqual(item['status'], 'processing')
            self.assertEqual(item['text'], '질문입니다.')
            return {'response': '결과입니다.', 'target_host': '198.51.100.20', 'target_port': 26000, 'model': 'qwen'}
        self.route.side_effect = route
        self.poll(self.update())
        item = self.bridge.history.page()['items'][0]
        self.assertEqual(item['status'], 'replied')
        self.assertEqual(item['delivery_status'], 'sent')
        self.assertEqual(item['response'], '결과입니다.')
        self.assertEqual(item['model'], 'qwen')
        self.assertIn('LLM 주소: 198.51.100.20:26000', self.sent[0]['text'])
        self.assertEqual(item['router_ip'], '192.0.2.10')
        self.assertIn('회신 모델: qwen', self.sent[0]['text'])

    def test_telegram_model_is_final_backend_model(self):
        self.route.return_value = {'response': '완료', 'api_type': 'llm_routing',
                                   'requested_model': 'auto', 'model': 'google/gemma-4-31b-it'}
        self.poll(self.update())
        self.assertIn('회신 모델: google/gemma-4-31b-it', self.sent[-1]['text'])
        self.poll(self.update('/id', 2))
        self.assertNotIn('회신 모델:', self.sent[-1]['text'])

    def test_reply_elapsed_includes_route_and_repeats_on_split_parts(self):
        update = self.update()
        with patch('telegram_bridge.time.time', return_value=100.0) as clock:
            def route(payload):
                clock.return_value = 112.34
                return {'response': '가' * 4500}
            self.route.side_effect = route
            self.poll(update)
            self.poll(update)
        self.assertEqual(len(self.sent), 2)
        for part in self.sent:
            self.assertIn('회신 소요 시간: 12.34초', part['text'])

    def test_llm_error_is_replied_and_recorded_without_token_exposure(self):
        self.route.side_effect = TimeoutError('timed out ' + TOKEN)
        self.poll(self.update())
        item = self.bridge.history.page()['items'][0]
        self.assertEqual(item['status'], 'error')
        self.assertEqual(item['delivery_status'], 'sent')
        self.assertIn('timed out', self.sent[0]['text'])
        self.assertIn('@router_bot', self.sent[0]['text'])
        self.assertNotIn(TOKEN, json.dumps(item))
        self.assertNotIn(TOKEN, self.sent[0]['text'])
        self.assertIn('timed out', self.bridge.status()['last_error'])

    def test_error_result_empty_response_and_input_errors_get_error_replies(self):
        for index, result in enumerate(({'ok': False, 'error': 'backend failed'}, {'response': ''}), 1):
            self.route.return_value = result
            self.poll(self.update(update_id=index))
            self.assertIn('LLM 요청을 처리하지 못했습니다', self.sent[-1]['text'])
        self.route.reset_mock()
        for index, command in enumerate(('/unknown', '/ask'), 3):
            self.poll(self.update(command, index))
            self.assertIn('입력 오류', self.sent[-1]['text'])
        self.route.assert_not_called()

    def test_delivery_errors_are_visible_and_retry_result_survives_restart(self):
        normal_api = self.fake_api
        def fail(token, method, payload=None, timeout=15):
            if method == 'sendMessage':
                raise TelegramAPIError('temporary failure', code=429)
            return normal_api(token, method, payload, timeout)
        self.bridge.api.side_effect = fail
        with self.assertRaises(TelegramAPIError):
            self.poll(self.update())
        self.assertEqual(self.bridge.history.page()['items'][0]['delivery_status'], 'retrying')
        restarted = TelegramBridge(self.bridge.config_path, self.bridge.state_path, Mock())
        restarted.api = Mock(side_effect=normal_api)
        restarted.poll_once()
        self.assertEqual(restarted.history.page()['items'][0]['delivery_status'], 'sent')
        restarted.route.assert_not_called()

    def test_unaddressed_and_disallowed_messages_have_explanations_in_web_history(self):
        self.poll(self.update('일반 대화', 1, chat=-100, kind='supergroup'))
        self.assertEqual(self.bridge.history.page()['items'][0]['status'], 'ignored')
        self.bridge.save({'allowed_chat_ids': [-200]})
        self.poll(self.update(update_id=2))
        item = self.bridge.history.page()['items'][0]
        self.assertEqual(item['status'], 'rejected')
        self.assertIn('허용되지 않은 채팅', item['error'])
        self.assertEqual(self.sent, [])

    def test_native_memory_save_preview_and_explicit_confirmation(self):
        memory_path = Path(self.temp.name) / 'memory.sqlite3'
        def route(payload):
            return routing.route_prompt(Mock(), payload)
        self.bridge.route = route
        with patch.object(routing, 'MEMORY_DB_PATH', memory_path):
            self.poll(self.update('기억해 회의 준비'))
            self.poll(self.update('기억킬 회의', 2))
            from reliable_layer.memory import ExplicitMemoryStore
            store = ExplicitMemoryStore(memory_path)
            owner = 'telegram:123456:42:42:0'
            self.assertEqual(len(store.list_for_user(owner)), 1)
            preview_reply = self.sent[-1]['text']
            self.assertIn('삭제할 내용이 확실합니까?', preview_reply)
            self.assertNotIn('기억킬 확인', preview_reply)
            def click(index, uid, seq):
                button = self.sent[-1]['reply_markup']['inline_keyboard'][0][index]
                self.poll({'update_id': seq, 'callback_query': {'id': str(seq), 'from': {'id': uid},
                    'message': {'message_id': 10, 'chat': {'id': 42, 'type': 'private'}},
                    'data': button['callback_data']}})
            self.bridge.manage_user({'action':'add', 'user_id':'43'})
            click(0, 43, 3)
            self.assertEqual(len(store.list_for_user(owner)), 1)
            click(1, 42, 4)
            self.assertIn('취소했습니다', self.sent[-1]['text'])
            self.assertEqual(len(store.list_for_user(owner)), 1)
            self.poll(self.update('기억킬 회의', 5))
            click(0, 42, 6)
            self.assertEqual(store.list_for_user(owner), [])

    def test_group_reply_chain(self):
        group = dict(chat=-123, kind='supergroup')
        def unique_ids(token, method, payload=None, timeout=15):
            result = self.fake_api(token, method, payload, timeout)
            return {'message_id': 9 + len(self.sent)} if method == 'sendMessage' else result
        self.bridge.api.side_effect = unique_ids
        self.poll(self.update('@router_bot 원문', **group))
        reply = {'message_id': 10, 'from': {'id': 123456}, 'text': '헤더'}
        self.poll(self.update('번역', 2, reply_to_message=reply, **group))
        prompt = self.route.call_args[0][0]['prompt']
        self.assertIn('원문', prompt)
        self.assertIn('회신입니다.', prompt)
        self.assertTrue(prompt.endswith('번역'))
        reply['message_id'] = 11
        self.poll(self.update('요약', 3, reply_to_message=reply, **group))
        prompt = self.route.call_args[0][0]['prompt']
        self.assertIn('번역', prompt)
        self.assertIn('원문', prompt)
        self.assertEqual(prompt.count('회신입니다.'), 2)
        self.poll(self.update('질문', 4, reply_to_message=reply))
        self.assertNotIn('원문', self.route.call_args[0][0]['prompt'])

    def test_user_add_note_update_delete_and_restart_preserve_existing_ids(self):
        self.assertEqual(self.bridge.users()['users'], [{'user_id': '42', 'note': ''}])
        self.bridge.manage_user({'action': 'add', 'user_id': '00043', 'note': '홍길동\n개발 서버 담당'})
        self.bridge.manage_user({'action': 'update', 'user_id': '42', 'note': '운영 관리자'})
        restarted = TelegramBridge(self.bridge.config_path, self.bridge.state_path, self.route)
        self.assertEqual(restarted.users()['users'], [
            {'user_id': '42', 'note': '운영 관리자'}, {'user_id': '43', 'note': '홍길동\n개발 서버 담당'}])
        self.assertTrue(restarted.settings()['enabled'])
        self.assertEqual(restarted.settings()['bot_token'], TOKEN)
        restarted.manage_user({'action': 'delete', 'user_id': '43'})
        self.assertEqual(restarted.settings()['allowed_user_ids'], ['42'])
        self.assertEqual(restarted.settings()['allowed_user_notes'], {'42': '운영 관리자'})
        self.route.assert_not_called()

    def test_invalid_and_duplicate_users_do_not_overwrite_notes_or_grant_access(self):
        self.bridge.manage_user({'action': 'update', 'user_id': '42', 'note': '보존할 메모'})
        original = self.bridge.users()
        for payload in ({'action': 'add', 'user_id': '42', 'note': '덮어쓰기'},
                        {'action': 'add', 'user_id': '42,43'}, {'action': 'add', 'user_id': '-1'},
                        {'action': 'add', 'user_id': '0'}, {'action': 'add', 'user_id': ''},
                        {'action': 'update', 'user_id': '99', 'note': '미등록'},
                        {'action': 'delete', 'user_id': '99'},
                        {'action': 'add', 'user_id': '99', 'note': '가' * 1001}):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    self.bridge.manage_user(payload)
                self.assertEqual(self.bridge.users(), original)

    def test_settings_save_and_legacy_bulk_updates_preserve_notes_for_remaining_ids(self):
        self.bridge.manage_user({'action': 'update', 'user_id': '42', 'note': '운영'})
        self.bridge.manage_user({'action': 'add', 'user_id': '43', 'note': '개발'})
        before = self.bridge.users()
        self.bridge.save({'model': 'qwen'})
        self.assertEqual(self.bridge.users(), before)
        self.bridge.save({'allowed_user_ids': ['43', '44']})
        self.assertEqual(self.bridge.settings()['allowed_user_notes'], {'43': '개발', '44': ''})
        self.assertGreater(int(self.bridge.users()['version']), int(before['version']))

    def test_admin_notes_are_not_sent_to_the_model(self):
        self.bridge.manage_user({'action': 'update', 'user_id': '42', 'note': '관리용 전용 메모'})
        self.poll(self.update())
        self.assertNotIn('관리용 전용 메모', json.dumps(self.route.call_args.args[0], ensure_ascii=False))
        self.assertNotIn('allowed_user_notes', self.route.call_args.args[0])

    def test_user_removed_during_long_poll_cannot_execute_a_prompt(self):
        normal_api = self.fake_api
        def api(token, method, payload=None, timeout=15):
            if method == 'getUpdates':
                self.bridge.manage_user({'action': 'delete', 'user_id': '42'})
                return [self.update()]
            return normal_api(token, method, payload, timeout)
        self.bridge.api.side_effect = api
        self.bridge.poll_once()
        self.route.assert_not_called()
        self.assertIn('허용되지 않은 사용자', self.sent[-1]['text'])

    def test_user_added_during_long_poll_can_execute_without_restarting(self):
        normal_api = self.fake_api
        def api(token, method, payload=None, timeout=15):
            if method == 'getUpdates':
                self.bridge.manage_user({'action': 'add', 'user_id': '43', 'note': '추가됨'})
                return [self.update(user=43, chat=43)]
            return normal_api(token, method, payload, timeout)
        self.bridge.api.side_effect = api
        self.bridge.poll_once()
        self.assertIn(':43:43:', self.route.call_args.args[0]['user_id'])

    def test_concurrent_admin_additions_do_not_lose_users(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda i: self.bridge.manage_user({'action': 'add', 'user_id': str(i), 'note': f'담당 {i}'}), range(100, 110)))
        users = {user['user_id']: user['note'] for user in self.bridge.users()['users']}
        self.assertEqual(len(users), 11)
        for i in range(100, 110):
            self.assertEqual(users[str(i)], f'담당 {i}')

    def test_user_edit_preserves_environment_only_token_source(self):
        self.bridge.config_path.write_text(json.dumps({'enabled': False, 'allowed_user_ids': ['42']}))
        with patch.dict(os.environ, {'LLM_ROUTING_TELEGRAM_BOT_TOKEN': TOKEN}):
            self.bridge.manage_user({'action': 'add', 'user_id': '43', 'note': '메모'})
            self.assertEqual(self.bridge.settings()['bot_token'], TOKEN)
        self.assertNotIn('bot_token', read_json(self.bridge.config_path))

    def test_server_start_enables_previously_stopped_reception_and_preserves_settings_and_cursor(self):
        self.bridge.save({'enabled': False, 'model': 'qwen', 'target_id': 'mac', 'allowed_chat_ids': ['-100']})
        self.bridge.manage_user({'action': 'update', 'user_id': '42', 'note': '보존할 메모'})
        before = read_json(self.bridge.config_path)
        state = {'bot_id': '123456', 'offset': 99, 'pending': None}
        self.bridge.state_path.write_text(json.dumps(state))
        with patch.object(self.bridge, 'start') as start:
            self.bridge.start_on_server_start()
        start.assert_called_once_with()
        self.assertEqual(read_json(self.bridge.config_path), {**before, 'enabled': True})
        self.assertEqual(read_json(self.bridge.state_path), state)
        self.assertEqual(self.bridge.status()['status'], 'starting')
        self.bridge.api.assert_not_called()

    def test_server_start_without_token_waits_without_api_calls(self):
        self.bridge.config_path.write_text(json.dumps({'enabled': True, 'allowed_user_ids': ['42']}))
        with patch.dict(os.environ, {'LLM_ROUTING_TELEGRAM_BOT_TOKEN': ''}), patch.object(self.bridge, 'start') as start:
            self.bridge.start_on_server_start()
            self.assertFalse(self.bridge.settings()['enabled'])
            self.assertEqual(self.bridge.status()['status'], 'waiting_token')
        start.assert_called_once_with()
        self.bridge.api.assert_not_called()

    def test_server_start_with_environment_token_does_not_save_token_to_file(self):
        self.bridge.config_path.write_text(json.dumps({'enabled': False, 'allowed_user_ids': ['42']}))
        with patch.dict(os.environ, {'LLM_ROUTING_TELEGRAM_BOT_TOKEN': TOKEN}), patch.object(self.bridge, 'start'):
            self.bridge.start_on_server_start()
            self.assertTrue(self.bridge.settings()['enabled'])
            self.assertEqual(self.bridge.settings()['bot_token'], TOKEN)
        self.assertNotIn('bot_token', read_json(self.bridge.config_path))

    def test_web_stop_remains_effective_until_the_next_server_start(self):
        with patch.object(self.bridge, 'start'):
            self.bridge.start_on_server_start()
        self.bridge.save({'enabled': False})
        with patch('telegram_bridge.threading.Thread') as thread:
            self.bridge.start()
        thread.return_value.start.assert_called_once_with()
        self.assertFalse(self.bridge.settings()['enabled'])
        with patch.object(self.bridge, 'start'):
            self.bridge.start_on_server_start()
        self.assertTrue(self.bridge.settings()['enabled'])


class TelegramEndpointTests(unittest.TestCase):
    def handler(self, path, payload=None):
        handler = routing.RoutingHandler.__new__(routing.RoutingHandler)
        handler.path = path
        handler.read_json = Mock(return_value=payload or {})
        handler.require_auth = Mock(return_value=True)
        handler.write_json = Mock()
        return handler

    def test_admin_auth_required_for_status_settings_and_connection_test(self):
        with patch.object(routing, 'get_telegram_bridge') as get:
            for path, method in [('/api/telegram', 'do_GET'), ('/api/telegram/users', 'do_GET'), ('/api/telegram/users', 'do_POST'), ('/api/telegram/messages?page=1', 'do_GET'), ('/api/telegram/settings', 'do_POST'), ('/api/telegram/test', 'do_POST')]:
                handler = self.handler(path)
                handler.require_auth.return_value = False
                getattr(handler, method)()
            get.assert_not_called()

    def test_can_stop_even_if_selected_target_has_been_deleted(self):
        bridge = Mock()
        bridge.settings.return_value = {'target_id': 'removed', 'enabled': True}
        bridge.save.return_value = {'enabled': False}
        handler = self.handler('/api/telegram/settings', {'enabled': False})
        with patch.object(routing, 'get_telegram_bridge', return_value=bridge), patch.object(routing, 'target_by_id') as target:
            handler.do_POST()
        target.assert_not_called()
        bridge.save.assert_called_once_with({'enabled': False})
        bridge.start.assert_called_once()
        handler.write_json.assert_called_once_with({'ok': True, 'enabled': False})

    def test_message_endpoint_returns_history_and_ip_override_is_used(self):
        bridge = Mock()
        bridge.history.page.return_value = {'ok': True, 'items': [], 'page': 2}
        handler = self.handler('/api/telegram/messages?page=2')
        with patch.object(routing, 'get_telegram_bridge', return_value=bridge):
            handler.do_GET()
        bridge.history.page.assert_called_once_with(2)
        with patch.dict(os.environ, {'LLM_ROUTING_TELEGRAM_REPLY_IP': '203.0.113.7'}), patch.object(routing, 'PORT', 4004):
            self.assertEqual(routing.telegram_router_identity(), {'ip': '203.0.113.7', 'port': 4004})

    def test_user_management_endpoints_forward_list_and_mutation_only(self):
        bridge = Mock()
        bridge.users.return_value = {'ok': True, 'users': [{'user_id': '42', 'note': '메모'}]}
        bridge.manage_user.return_value = {'ok': True, 'users': []}
        with patch.object(routing, 'get_telegram_bridge', return_value=bridge):
            get = self.handler('/api/telegram/users')
            get.do_GET()
            post = self.handler('/api/telegram/users', {'action': 'delete', 'user_id': '42'})
            post.do_POST()
        get.write_json.assert_called_once_with(bridge.users.return_value)
        bridge.manage_user.assert_called_once_with({'action': 'delete', 'user_id': '42'})
        bridge.start.assert_not_called()


if __name__ == '__main__':
    unittest.main()
