"""Track only videos moved to the system trash by this app."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

from converter import EXTENSIONS, fingerprint


def stamp(path):
    return hashlib.sha256(json.dumps(fingerprint(path)[1:]).encode()).hexdigest()


def gio(*args):
    result = subprocess.run(['gio', 'trash', *args], capture_output=True, text=True)
    if result.returncode:
        raise ValueError(result.stderr.strip() or 'GIO 휴지통에 접근할 수 없습니다.')
    return result.stdout


def gio_entries(path):
    entries = set()
    for line in gio('--list').splitlines():
        pair = line.split(maxsplit=1)
        if len(pair) == 2 and pair[1] == str(path):
            entries.add(pair[0])
    return entries


def trash(path):
    if sys.platform == 'darwin':
        from Foundation import NSFileManager, NSURL
        url = NSURL.fileURLWithPath_(str(path))
        ok, dest, error = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(
            url, None, None)
        if not ok:
            raise ValueError(str(error.localizedDescription()))
        return str(dest.path())
    before = gio_entries(path)
    gio('--', str(path))
    added = gio_entries(path) - before
    if len(added) != 1:
        raise ValueError('OS 휴지통으로 이동했습니다. 파일 관리자에서 복원하세요.')
    return added.pop()


def restore(path, record):
    if os.path.lexists(path):
        raise ValueError('원래 위치에 같은 이름의 파일이 있습니다.')
    dest = record['dest']
    if sys.platform == 'darwin':
        from Foundation import NSFileManager
        if Path(dest).is_symlink() or stamp(Path(dest)) != record['stamp']:
            raise ValueError('휴지통의 파일이 변경되었습니다.')
        ok, error = NSFileManager.defaultManager().moveItemAtPath_toPath_error_(dest, str(path), None)
        if not ok:
            raise ValueError(str(error.localizedDescription()))
    else:
        if dest not in gio_entries(path):
            raise ValueError('휴지통에서 해당 항목을 찾을 수 없습니다.')
        gio('--restore', dest)


class Recycle:
    def __init__(self, engine):
        self.engine = engine
        self.file = engine.state.with_name('trash.json')
        self.records = json.loads(self.file.read_text()) if self.file.exists() else {}

    def save(self):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile('w', dir=self.file.parent, delete=False) as stream:
            json.dump(self.records, stream, ensure_ascii=False)
        os.replace(stream.name, self.file)

    def directory(self, value):
        path = self.engine.path(value)
        if any(part.startswith(('.convert-', '.Trash')) for part in path.parts):
            raise ValueError('임시 폴더와 휴지통은 선택할 수 없습니다.')
        return path

    def listing(self, value):
        folder = self.directory(value)
        if folder.is_file():
            folder = folder.parent
        files = []
        if folder.exists():
            for p in folder.iterdir():
                if p.suffix.lower() == '.mp4' and not p.is_symlink() and p.is_file():
                    files.append(dict(name=p.name, size=p.stat().st_size, stamp=stamp(p)))
        deleted = [dict(id=key, name=Path(item['path']).name, size=item['size'])
                   for key, item in self.records.items()
                   if not item.get('original') and Path(item['path']).parent == folder]
        return dict(folder=str(folder), files=sorted(files, key=lambda x:x['name'].casefold()),
                    deleted=deleted[::-1])

    def unchanged(self, identity):
        path = Path(identity[0])
        try:
            return (self.directory(str(path)) == path and path.is_file()
                    and fingerprint(path) == identity)
        except (OSError, ValueError):
            return False

    def comparisons(self):
        rows = []
        for token, original, converted in self.engine.results.read(self.engine.roots):
            rows.append(dict(id=token, source=original[0], target=converted[0],
                             before=original[1], after=converted[1],
                             source_ok=self.unchanged(original), target_ok=self.unchanged(converted)))
        deleted = [dict(id=key, path=item['path'], size=item['size'])
                   for key, item in self.records.items()
                   if item.get('original') and any(Path(item['path']).is_relative_to(root)
                                                   for root in self.engine.roots)]
        return dict(rows=rows, deleted=deleted[::-1])

    def move_original(self, key):
        self.require_idle()
        if not isinstance(key, str) or not key:
            raise ValueError('변환 기록을 선택하세요.')
        result = next(self.engine.results.read(self.engine.roots, key), None)
        if not result:
            raise ValueError('변환 완료 기록이 없습니다.')
        _, original, converted = result
        path = Path(original[0])
        if (path.suffix.lower() not in EXTENSIONS or not self.unchanged(original)
                or not self.unchanged(converted)):
            raise ValueError('원본 또는 MP4가 변경되었거나 없습니다. 이동하지 않았습니다.')
        self.move(path, original=True)
        self.save()

    def move(self, path, original=False):
        item = dict(path=str(path), size=path.stat().st_size, stamp=stamp(path), original=original)
        item['dest'] = trash(path)
        self.records[uuid.uuid4().hex] = item

    def require_idle(self):
        if self.engine.worker and self.engine.worker.is_alive():
            raise ValueError('변환을 중지하거나 완료한 뒤 다시 시도하세요.')

    def change(self, body, restoring):
        folder = self.directory(body.get('folder'))
        self.require_idle()
        if restoring:
            key = body.get('id')
            item = self.records.get(key)
            if not item or Path(item['path']).parent != folder:
                raise ValueError('복원 기록을 찾을 수 없습니다.')
            restore(Path(item['path']), item)
            del self.records[key]
        else:
            name = body.get('name', '')
            path = folder / name
            if (Path(name).name != name or path.suffix.lower() != '.mp4' or path.is_symlink()
                    or not path.is_file() or stamp(path) != body.get('stamp')):
                raise ValueError('파일이 변경되었거나 유효하지 않습니다. 새로고침하세요.')
            self.move(path)
        self.save()
