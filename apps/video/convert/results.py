"""Persist successful conversions independently from the ten recent commands."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import uuid


class Results:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS results (
                id TEXT PRIMARY KEY, source TEXT, target TEXT,
                original TEXT, converted TEXT, UNIQUE(source, target))''')

    def record(self, original, converted):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT OR REPLACE INTO results VALUES (?, ?, ?, ?, ?)',
                       (uuid.uuid4().hex, original[0], converted[0],
                        json.dumps(original), json.dumps(converted)))

    def read(self, roots, key=None):
        sql = 'SELECT id, original, converted FROM results'
        if key is not None:
            sql += ' WHERE id = ?'
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(sql + ' ORDER BY rowid DESC', () if key is None else (key,))
            for token, before, after in rows:
                source, target = json.loads(before), json.loads(after)
                if all(any(Path(item[0]).is_relative_to(root) for root in roots)
                       for item in (source, target)):
                    yield token, source, target
