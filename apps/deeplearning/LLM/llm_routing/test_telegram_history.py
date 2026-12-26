import json
import os
from pathlib import Path
import tempfile
import unittest

from telegram_bridge import atomic_json
from telegram_history import TelegramHistory, MAX_ARCHIVE_BYTES, MAX_TOTAL_BYTES


class TelegramHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'messages.json'
        self.history = TelegramHistory(self.path, atomic_json)

    def events(self, history=None):
        history = history or self.history
        text = ''.join(path.read_text(encoding='utf-8') for path in history._archive_files())
        events = []
        for line in text.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                pass
        return events

    def test_ignored_group_expiry_removes_active_and_archived_only(self):
        from unittest.mock import patch
        history = TelegramHistory(self.path, atomic_json, max_items=2)
        reason = '그룹에서 봇 멘션 또는 답장으로 요청하세요.'
        for identifier, date, status in [('old', '2020-01-01T00:00:00Z', 'ignored'),
                                          ('normal', '2020-01-01T00:00:00Z', 'replied'),
                                          ('recent', '2099-01-01T00:00:00Z', 'ignored'),
                                          ('old-active', '2020-01-01T00:00:00Z', 'ignored')]:
            history.record({'id': identifier, 'received_at': date, 'status': status, 'error': reason})
        history.expire_ignored_groups(force=True)
        self.assertEqual([item['id'] for item in history.page()['items']], ['recent'])
        self.assertEqual([event['item']['id'] for event in self.events(history)], ['normal'])

    def test_recent_three_hundred_messages_pagination_archives_and_restart(self):
        for i in range(305):
            self.history.record({'id': str(i), 'text': f'수신 {i}', 'response': f'회신 {i}', 'status': 'replied'})
        first = self.history.page()
        self.assertEqual(first['total_count'], 300)
        self.assertEqual(first['total_pages'], 12)
        self.assertEqual(len(first['items']), 25)
        self.assertEqual(first['items'][0]['id'], '304')
        reopened = TelegramHistory(self.path, atomic_json)
        last = reopened.page(999)
        self.assertEqual(last['page'], 12)
        self.assertEqual(last['items'][-1]['id'], '5')
        self.assertEqual([event['item']['id'] for event in self.events()], ['0', '1', '2', '3', '4'])
        self.assertEqual(self.events()[0]['item']['response'], '회신 0')
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        self.assertTrue(all(path.stat().st_mode & 0o777 == 0o600 for path in self.history._archive_files()))

    def test_web_keeps_three_hundred_even_when_active_json_exceeds_two_mib(self):
        items = [{'id': str(i), 'text': '한글🙂' * 2000, 'response': '답변🙂' * 2000} for i in range(305)]
        atomic_json(self.path, {'items': items})  # Existing JSON format migrates on access.
        page = self.history.page()
        self.assertEqual(page['total_count'], 300)
        self.assertEqual(page['items'][0]['id'], '304')
        self.assertGreater(self.path.stat().st_size, MAX_ARCHIVE_BYTES)
        self.assertLessEqual(page['total_bytes'], MAX_TOTAL_BYTES)
        self.assertEqual(len(self.events()), 5)

    def test_oversized_record_rotates_txt_at_utf8_boundaries_without_truncation(self):
        history = TelegramHistory(self.path, atomic_json, max_items=1)
        text = '한글🙂' * 300000
        self.assertGreater(len(text.encode('utf-8')), MAX_ARCHIVE_BYTES)
        history.record({'id': 'large', 'text': text, 'response': '원문 보존'})
        history.record({'id': 'latest', 'text': '최근 기록'})
        files = history._archive_files()
        self.assertGreater(len(files), 1)
        for path in files:
            self.assertLessEqual(path.stat().st_size, MAX_ARCHIVE_BYTES)
            path.read_text(encoding='utf-8')
        events = self.events(history)
        self.assertEqual(events[0]['item']['text'], text)
        self.assertEqual(events[0]['item']['response'], '원문 보존')
        self.assertEqual(history.page()['items'][0]['id'], 'latest')

    def test_total_budget_prunes_oldest_txt_and_includes_active_json(self):
        history = TelegramHistory(self.path, atomic_json, max_items=3, max_archive_bytes=512, max_total_bytes=4096)
        for i in range(40):
            history.record({'id': str(i), 'text': '한글🙂' * 40, 'status': 'replied'})
            page = history.page()
            physical = self.path.stat().st_size + sum(path.stat().st_size for path in history._archive_files())
            self.assertEqual(page['total_bytes'], physical)
            self.assertLessEqual(physical, 4096)
            self.assertTrue(all(path.stat().st_size <= 512 for path in history._archive_files()))
        self.assertGreater(page['pruned_files'], 0)
        self.assertEqual([item['id'] for item in page['items']], ['39', '38', '37'])
        self.assertEqual(page['archive_files'], sorted(page['archive_files'], key=lambda entry: entry['name']))
        reopened = TelegramHistory(self.path, atomic_json, max_items=3, max_archive_bytes=512, max_total_bytes=4096)
        self.assertEqual(reopened.page()['total_bytes'], physical)
        self.assertEqual(reopened.page()['pruned_files'], page['pruned_files'])

    def test_failed_commit_preserves_active_items_and_rolls_back_archive_tail(self):
        history = TelegramHistory(self.path, atomic_json, max_items=1, max_archive_bytes=512, max_total_bytes=4096)
        history.record({'id': '0', 'text': '보존할 기록'})
        history.record({'id': '1', 'text': '현재 기록'})
        before = {path.name: path.read_bytes() for path in history._archive_files()}
        def failed_writer(*args):
            raise OSError('interrupted commit')
        history.writer = failed_writer
        with self.assertRaises(OSError):
            history.record({'id': '2', 'text': '새 기록'})
        self.assertEqual({path.name: path.read_bytes() for path in history._archive_files()}, before)
        self.assertEqual(history.page()['items'][0]['id'], '1')
        history.writer = atomic_json
        history.record({'id': '2', 'text': '새 기록'})
        self.assertEqual([event['item']['id'] for event in self.events(history)], ['0', '1'])

    def test_restart_recovers_uncommitted_tail_and_orphan_without_duplicate_records(self):
        history = TelegramHistory(self.path, atomic_json, max_items=1)
        history.record({'id': '0', 'text': '이전'})
        history.record({'id': '1', 'text': '현재'})
        archive = history._archive_files()[-1]
        size = archive.stat().st_size
        with archive.open('ab') as stream:
            stream.write(b'uncommitted tail')
        orphan = history.archive_dir / 'messages.999999.txt'
        orphan.write_text('uncommitted file')
        reopened = TelegramHistory(self.path, atomic_json, max_items=1)
        self.assertEqual(reopened.page()['items'][0]['id'], '1')
        self.assertEqual(archive.stat().st_size, size)
        self.assertFalse(orphan.exists())
        self.assertEqual(len(self.events(history)), 1)

    def test_archive_is_not_deleted_if_the_commit_index_is_missing(self):
        history = TelegramHistory(self.path, atomic_json, max_items=1)
        history.record({'id': '0', 'text': '이전'})
        history.record({'id': '1', 'text': '현재'})
        original = {path.name: path.read_bytes() for path in history._archive_files()}
        self.path.unlink()
        with self.assertRaises(ValueError):
            history.page()
        self.assertEqual({path.name: path.read_bytes() for path in history._archive_files()}, original)

    def test_new_archive_is_rolled_back_when_first_rollover_commit_fails(self):
        history = TelegramHistory(self.path, atomic_json, max_items=1)
        history.record({'id': '0', 'text': '이전'})
        def fail(*args):
            raise OSError('failed active JSON commit')
        history.writer = fail
        with self.assertRaises(OSError):
            history.record({'id': '1', 'text': '새 기록'})
        self.assertEqual(history._archive_files(), [])
        self.assertEqual(history.page()['items'][0]['id'], '0')
        history.writer = atomic_json
        history.record({'id': '1', 'text': '새 기록'})
        self.assertEqual([event['item']['id'] for event in self.events(history)], ['0'])

    def test_archived_late_reply_is_appended_as_updated_snapshot(self):
        history = TelegramHistory(self.path, atomic_json, max_items=1)
        history.record({'id': '0', 'text': '질문', 'status': 'processing'})
        history.record({'id': '1', 'text': '최신'})
        history.update('0', status='replied', response='늦게 도착한 회신', delivery_status='sent')
        events = self.events(history)
        self.assertEqual([event['event'] for event in events], ['snapshot', 'update'])
        self.assertEqual(events[-1]['item']['response'], '늦게 도착한 회신')
        self.assertEqual(history.page()['total_count'], 1)
        self.assertEqual(history.page()['items'][0]['id'], '1')

    def test_web_preview_does_not_truncate_the_archived_full_reply(self):
        history = TelegramHistory(self.path, atomic_json, max_items=1)
        response = '한글🙂' * 4000
        history.record({'id': '0', 'text': '질문', 'response': response})
        preview = history.page()['items'][0]
        self.assertEqual(len(preview['response']), 8000)
        self.assertTrue(preview['response_truncated'])
        history.record({'id': '1', 'text': '다음 질문'})
        self.assertEqual(self.events(history)[0]['item']['response'], response)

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
