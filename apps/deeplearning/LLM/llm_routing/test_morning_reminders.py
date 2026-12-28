import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from telegram_bridge import TelegramBridge, KST, atomic_json, morning_time
from reliable_layer.memory import ExplicitMemoryStore


class MorningReminderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.bridge = TelegramBridge(root / 'settings.json', root / 'state.json', Mock())
        self.bridge._bot_id = '123'
        self.bridge._pending_reply = Mock(side_effect=lambda message, history, text: {
            'chat_id': message['chat']['id'], 'parts': [text], 'next': 0})
        self.bridge._record_message = Mock(return_value='reminder-history')
        self.config = {'enabled': True, 'allowed_user_ids': ['42'], 'allowed_chat_ids': []}
        self.message = {'from': {'id': 42}, 'chat': {'id': 42, 'type': 'private'}}
        self.state = {'bot_id': '123', 'offset': 0, 'pending': None, 'morning_reminders': {
            '42:42:0': {'user_id': '42', 'chat_id': 42, 'last_date': ''}}}

    def queue(self, hour=7, date=1):
        return self.bridge._queue_morning_reminder(
            self.config, self.state, dt.datetime(2026, 1, date, hour, tzinfo=KST))

    def test_kst_boundary_current_user_tasks_and_no_llm(self):
        with patch('telegram_bridge.ExplicitMemoryStore') as store:
            store.return_value.list_for_user.return_value = [
                {'content': '보고서 제출', 'metadata': {'kind': 'todo'}},
                {'content': '사진 비밀', 'metadata': {'kind': 'photo_ocr'}}]
            self.assertFalse(self.queue(6))
            store.assert_not_called()
            self.assertTrue(self.queue(7))
            store.return_value.list_for_user.assert_called_once_with('telegram:123:42:42:0', limit=None)
        text = self.state['pending']['parts'][0]
        self.assertIn('보고서 제출', text)
        self.assertNotIn('사진 비밀', text)
        self.bridge.route.assert_not_called()

    def test_claim_survives_restart_and_catchup_next_day(self):
        with patch('telegram_bridge.ExplicitMemoryStore') as store:
            store.return_value.list_for_user.return_value = []
            self.assertTrue(self.queue(9))
            saved = self.bridge._state('123')
            self.assertEqual(saved['morning_reminders']['42:42:0']['last_date'], '2026-01-01')
            self.assertIsNotNone(saved['pending'])
            self.state = saved
            self.assertFalse(self.queue(9))
            self.state['pending'] = None
            self.assertFalse(self.queue(10))
            self.assertTrue(self.queue(7, date=2))
            self.assertIn('기억한 할 일이 없습니다', self.state['pending']['parts'][0])

    def test_reads_saved_tasks_without_other_user_or_photo_memory(self):
        store = ExplicitMemoryStore(self.bridge.photo_memory.memory_path)
        store.remember('telegram:123:42:42:0', '내 할 일', {'kind': 'todo'})
        store.remember('telegram:123:42:42:0', '사진 내용', {'kind': 'photo_ocr'})
        store.remember('telegram:123:99:99:0', '다른 사용자 비밀', {'kind': 'todo'})
        self.assertTrue(self.queue())
        text = self.state['pending']['parts'][0]
        self.assertIn('내 할 일', text)
        self.assertNotIn('사진 내용', text)
        self.assertNotIn('다른 사용자 비밀', text)

    def test_utc_time_is_converted_to_kst(self):
        with patch('telegram_bridge.ExplicitMemoryStore') as store:
            store.return_value.list_for_user.return_value = []
            self.assertFalse(self.bridge._queue_morning_reminder(self.config, self.state,
                dt.datetime(2025, 12, 31, 21, 59, tzinfo=dt.timezone.utc)))
            self.assertTrue(self.bridge._queue_morning_reminder(self.config, self.state,
                dt.datetime(2025, 12, 31, 22, 0, tzinfo=dt.timezone.utc)))
            self.assertEqual(self.state['morning_reminders']['42:42:0']['last_date'], '2026-01-01')

    def test_custom_time_minutes_midnight_and_no_second_send_after_change(self):
        self.config['morning_reminder_time'] = '08:30'
        with patch('telegram_bridge.ExplicitMemoryStore') as store:
            store.return_value.list_for_user.return_value = []
            self.assertFalse(self.bridge._queue_morning_reminder(self.config, self.state,
                dt.datetime(2026, 1, 1, 8, 29, tzinfo=KST)))
            self.assertTrue(self.bridge._queue_morning_reminder(self.config, self.state,
                dt.datetime(2026, 1, 1, 8, 30, tzinfo=KST)))
            self.assertIn('08:30', self.state['pending']['parts'][0])
            self.state['pending'] = None
            self.config['morning_reminder_time'] = '09:00'
            self.assertFalse(self.queue(10))
            self.config['morning_reminder_time'] = '00:00'
            self.assertTrue(self.queue(0, date=2))

    def test_settings_validate_persist_and_preserve_time_when_omitted(self):
        self.assertEqual(self.bridge.settings()['morning_reminder_time'], '07:00')
        result = self.bridge.save({'morning_reminder_time': '06:45'})
        self.assertEqual(result['morning_reminder_time'], '06:45')
        self.bridge.save({'request_timeout': 200})
        restarted = TelegramBridge(self.bridge.config_path, self.bridge.state_path, Mock())
        self.assertEqual(restarted.settings()['morning_reminder_time'], '06:45')
        for invalid in ('7:00', '24:00', '12:60', '', None, 700, True):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.bridge.save({'morning_reminder_time': invalid})
        self.assertEqual(restarted.settings()['morning_reminder_time'], '06:45')
        self.assertEqual(morning_time('23:59'), '23:59')

    def test_revoked_user_or_chat_and_disabled_bridge_do_not_send(self):
        for values in ({'allowed_user_ids': []}, {'allowed_chat_ids': ['99']}, {'enabled': False}):
            config = {**self.config, **values}
            with self.subTest(values=values), patch('telegram_bridge.ExplicitMemoryStore') as store:
                self.assertFalse(self.bridge._queue_morning_reminder(config, self.state,
                    dt.datetime(2026, 1, 1, 7, tzinfo=KST)))
                store.assert_not_called()

    def test_subscribe_status_unsubscribe_and_group_refusal(self):
        atomic_json(self.bridge.state_path, {'bot_id': '123', 'offset': 0, 'pending': None})
        self.bridge._morning_command(self.message, 'h', '아침알림 켜기')
        self.assertIn('42:42:0', self.bridge._state('123')['morning_reminders'])
        self.bridge._morning_command(self.message, 'h', '아침알림 상태')
        self.assertIn('켜짐', self.bridge._pending_reply.call_args.args[2])
        self.bridge._morning_command(self.message, 'h', '아침알림 끄기')
        self.assertEqual(self.bridge._state('123')['morning_reminders'], {})
        self.message['chat']['type'] = 'group'
        self.bridge._morning_command(self.message, 'h', '아침알림 켜기')
        self.assertEqual(self.bridge._state('123')['morning_reminders'], {})


if __name__ == '__main__':
    unittest.main()
