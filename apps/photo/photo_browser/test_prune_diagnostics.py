import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace

from prune_diagnostics import create_snapshot, save_snapshot, mismatch_error


class DiagnosticTests(unittest.TestCase):
    def test_large_diff_is_streamed_with_bounded_error_and_no_unchanged_entries(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as old, sqlite3.connect(':memory:') as new:
            create_snapshot(new, 'observed_references')
            new.execute('INSERT INTO observed_references VALUES (?,?,?,?)', ('reference', 'same.json', 2, 'unchanged'))
            save_snapshot(old, new)
            new.executemany('INSERT INTO observed_references VALUES (?,?,?,?)',
                            (('reference', f'path/{i:06d}.json', 10, 'new') for i in range(2000)))
            error = mismatch_error(old, SimpleNamespace(connection=new), Path(folder) / 'plan.sqlite', '삭제 중단')
            self.assertEqual(error.reference_diagnostics['counts']['added'], 2000)
            self.assertEqual(str(error).count('추가 [reference]:'), 20)
            with Path(error.reference_diagnostics['report']).open() as stream:
                count = 0
                for line in stream:
                    row = json.loads(line)
                    self.assertEqual(row['reason'], 'added')
                    self.assertIsNone(row['before'])
                    self.assertNotEqual(row['path'], 'same.json')
                    count += 1
            self.assertEqual(count, 2000)

    def test_allocation_or_mtime_only_change_does_not_count_as_content_change(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as old, sqlite3.connect(':memory:') as new:
            create_snapshot(new, 'observed_references')
            new.execute('INSERT INTO observed_references VALUES (?,?,?,?)', ('reference', 'same.json', 2, 'sha'))
            save_snapshot(old, new)
            error = mismatch_error(old, SimpleNamespace(connection=new), Path(folder) / 'plan.sqlite', '중단')
            self.assertEqual(sum(error.reference_diagnostics['counts'].values()), 0)
            self.assertIn('파일별 내용 차이를 찾지 못했습니다', str(error))


if __name__ == '__main__': unittest.main()
