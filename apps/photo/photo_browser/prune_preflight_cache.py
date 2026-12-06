"""Disposable, transactionally published per-JSON preparation evidence."""
import hashlib
import json
from pathlib import Path
import sqlite3

PARSER_VERSION = 1  # Bump whenever reference extraction or current-item validation changes.


class CacheInvalid(ValueError):
    pass


class PreflightCache:
    def __init__(self, db, maximum, force=False):
        self.path = Path(db) / '.prune-preflight.sqlite'
        self.maximum, self.force = maximum, force
        self.connection = None
        self.stats = dict(reused=0, rechecked=0)
        if any(Path(str(self.path) + suffix).is_symlink() for suffix in ('', '-journal', '-wal', '-shm')):
            raise ValueError('사전 검증 캐시와 보조 파일은 심볼릭 링크일 수 없습니다.')
        try:
            self.connection = sqlite3.connect(self.path)
            self.path.chmod(0o600)
            for sql in ('PRAGMA trusted_schema=OFF', 'PRAGMA foreign_keys=ON',
                        'PRAGMA cache_size=-512', 'PRAGMA mmap_size=0', 'PRAGMA temp_store=FILE'):
                self.execute(sql)
            self.execute('CREATE TABLE IF NOT EXISTS identity(version INTEGER, db TEXT)')
            identity = self.execute('SELECT version,db FROM identity').fetchone()
            if identity and identity != (PARSER_VERSION, str(Path(db).resolve())):
                self.connection.close(); self.connection = None
                self.remove(self.path)
                self.__init__(db, maximum, force)
                return
            self.execute('INSERT INTO identity SELECT ?,? WHERE NOT EXISTS(SELECT 1 FROM identity)',
                         (PARSER_VERSION, str(Path(db).resolve())))
            self.execute('CREATE TABLE IF NOT EXISTS files(role TEXT,path TEXT,signature TEXT,maximum INTEGER,sha TEXT,checksum TEXT,PRIMARY KEY(role,path)) WITHOUT ROWID')
            self.execute('CREATE TABLE IF NOT EXISTS payload(role TEXT,path TEXT,key TEXT,value TEXT,PRIMARY KEY(role,path,key),FOREIGN KEY(role,path) REFERENCES files ON DELETE CASCADE) WITHOUT ROWID')
            self.execute('CREATE TEMP TABLE seen(role TEXT,path TEXT,PRIMARY KEY(role,path)) WITHOUT ROWID')
            self.connection.commit()
        except (sqlite3.DatabaseError, CacheInvalid) as exc:
            if self.connection: self.connection.close()
            if isinstance(exc, sqlite3.DatabaseError) and (getattr(exc, 'sqlite_errorcode', 0) & 255) not in {1, 11, 17, 26}: raise
            raise CacheInvalid('사전 검증 캐시를 읽을 수 없습니다.') from exc

    @staticmethod
    def remove(path):
        for suffix in ('', '-journal', '-wal', '-shm'):
            target = Path(str(path) + suffix)
            if target.is_symlink(): raise ValueError('캐시와 캐시 보조 파일은 링크일 수 없습니다.')
            target.unlink(missing_ok=True)

    def execute(self, sql, parameters=()):
        try: return self.connection.execute(sql, parameters)
        except sqlite3.DatabaseError as exc:
            if (getattr(exc, 'sqlite_errorcode', 0) & 255) not in {1, 11, 17, 26}: raise
            raise CacheInvalid('사전 검증 SQLite 캐시 오류') from exc

    @staticmethod
    def encoded(info):
        from db_prune import signature
        return json.dumps(signature(info))

    def hit(self, role, path, info):
        self.execute('INSERT OR IGNORE INTO seen VALUES (?,?)', (role, path))
        row = self.execute('SELECT signature,maximum,sha,checksum FROM files WHERE role=? AND path=?', (role, path)).fetchone()
        if (not self.force and info.st_ino and getattr(info, 'st_mtime_ns', None) is not None and
                getattr(info, 'st_ctime_ns', None) is not None and row and
                row[:2] == (self.encoded(info), self.maximum)):
            if not isinstance(row[2], str) or len(row[2]) != 64 or not isinstance(row[3], str): raise CacheInvalid('캐시 해시가 올바르지 않습니다.')
            self.stats['reused'] += 1
            return row[2]
        self.stats['rechecked'] += 1
        return None

    def begin(self, role, path, info):
        self.execute('SAVEPOINT building_file')
        self.execute('DELETE FROM files WHERE role=? AND path=?', (role, path))
        self.execute('INSERT INTO files VALUES (?,?,?,?,?,NULL)', (role, path, self.encoded(info), self.maximum, ''))

    def add(self, role, path, key, value=''):
        self.execute('INSERT OR IGNORE INTO payload VALUES (?,?,?,?)', (role, path, key, value))

    def rows(self, role, path, verify=True):
        row = self.execute('SELECT signature,maximum,sha,checksum FROM files WHERE role=? AND path=?', (role, path)).fetchone()
        digest = hashlib.sha256(json.dumps([role, path, *row[:3]]).encode())
        try:
            for key, value in self.execute('SELECT key,value FROM payload WHERE role=? AND path=? ORDER BY key', (role, path)):
                digest.update(json.dumps([key, value], ensure_ascii=True).encode())
                yield key, value
        except sqlite3.DatabaseError as exc: raise CacheInvalid('캐시 항목을 읽을 수 없습니다.') from exc
        if verify and digest.hexdigest() != row[3]: raise CacheInvalid('사전 검증 캐시 내용 체크섬이 일치하지 않습니다.')
        if not verify: self.execute('UPDATE files SET checksum=? WHERE role=? AND path=?', (digest.hexdigest(), role, path))

    def finish(self, role, path, sha):
        self.execute('UPDATE files SET sha=? WHERE role=? AND path=?', (sha, role, path))
        for _ in self.rows(role, path, verify=False): pass
        self.execute('RELEASE building_file')
        self.connection.commit()

    def complete(self):
        self.execute('DELETE FROM files WHERE NOT EXISTS(SELECT 1 FROM seen WHERE seen.role=files.role AND seen.path=files.path)')
        self.connection.commit()

    def close(self):
        if self.connection: self.connection.close()
