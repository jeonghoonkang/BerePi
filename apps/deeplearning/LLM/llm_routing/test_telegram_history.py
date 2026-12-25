import os
from pathlib import Path
import tempfile
import unittest

from telegram_bridge import atomic_json
from telegram_history import TelegramHistory, MAX_BYTES


class TelegramHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'messages.json'
        self.history = TelegramHistory(self.path, atomic_json)

    def test_recent_hundred_messages_pagination_and_restart(self):
        for i in range(105):
            self.history.record({'id': str(i), 'text': f'수신 {i}', 'status': 'received'})
        first = self.history.page()
        self.assertEqual(first['total_count'], 100)
        self.assertEqual(first['total_pages'], 4)
        self.assertEqual(len(first['items']), 25)
        self.assertEqual(first['items'][0]['id'], '104')
        reopened = TelegramHistory(self.path, atomic_json)
        last = reopened.page(999)
        self.assertEqual(last['page'], 4)
        self.assertEqual(last['items'][-1]['id'], '5')
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_unicode_history_stays_within_two_mib_and_retains_newest(self):
        for i in range(100):
            self.history.record({'id': str(i), 'text': '한글🙂' * 2000, 'response': '답변🙂' * 2000})
        page = self.history.page()
        self.assertLessEqual(self.path.stat().st_size, MAX_BYTES)
        self.assertLess(page['total_count'], 100)
        self.assertGreater(page['total_count'], 1)
        self.assertEqual(page['items'][0]['id'], '99')

    def test_updates_do_not_duplicate_receipts_and_persist_processing_errors(self):
        self.history.record({'id': 'one', 'text': '질문', 'status': 'received'})
        self.history.update('one', status='error', response='오류 안내', error='timeout', delivery_status='sent')
        page = TelegramHistory(self.path, atomic_json).page()
        self.assertEqual(page['total_count'], 1)
        self.assertEqual(page['items'][0]['status'], 'error')
        self.assertEqual(page['items'][0]['response'], '오류 안내')
        self.history.update('evicted', status='replied')
        self.assertEqual(self.history.page()['total_count'], 1)

    def test_restart_marks_unfinished_work_but_preserves_pending_delivery_and_other_bots(self):
        for item_id in ('123:1', '123:2', '456:1'):
            self.history.record({'id': item_id, 'text': '질문', 'status': 'processing'})
        self.history.interrupt_unfinished('123', '123:2')
        items = {item['id']: item for item in self.history.page()['items']}
        self.assertEqual(items['123:1']['delivery_status'], 'interrupted')
        self.assertEqual(items['123:1']['status'], 'error')
        self.assertEqual(items['123:2']['status'], 'processing')
        self.assertEqual(items['456:1']['status'], 'processing')


if __name__ == '__main__':
    unittest.main()
