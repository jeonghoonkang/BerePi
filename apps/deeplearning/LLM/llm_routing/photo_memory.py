"""Private original images linked to persistent, owner-scoped OCR memories."""
import hashlib
import os
import re
import uuid
from pathlib import Path
from reliable_layer.memory import ExplicitMemoryStore


def search_query(text):
    for pattern in (r'사진\s*(?:내용\s*)?검색\s*[:：]?\s*(.+)',
                    r'사진\s*(?:내용에서|내용을|내용)?\s*(.+?)\s*(?:검색해\s*줘|검색해줘|검색해|검색|찾아줘|찾아\s*줘)[.!?]?'):
        match = re.fullmatch(pattern, text.strip(), re.DOTALL)
        if match:
            return match[1].strip()
    return None


class PhotoMemory:
    def __init__(self, memory_path):
        self.memory_path = Path(memory_path)
        self.root = self.memory_path.parent / (self.memory_path.stem + '_photos')

    def path(self, owner, image_id):
        if not re.fullmatch(r'[0-9a-f]{32}\.(jpg|png|gif|webp)', image_id):
            raise ValueError('잘못된 사진 ID입니다.')
        return self.root / hashlib.sha256(owner.encode()).hexdigest() / image_id

    def save_image(self, owner, content):
        ext = ('jpg' if content.startswith(b'\xff\xd8\xff') else
               'png' if content.startswith(b'\x89PNG\r\n\x1a\n') else
               'gif' if content.startswith((b'GIF87a', b'GIF89a')) else
               'webp' if content.startswith(b'RIFF') and content[8:12] == b'WEBP' else None)
        if not ext:
            raise ValueError('사진 기억에는 JPG·PNG·GIF·WebP 이미지를 보내세요.')
        image_id = uuid.uuid4().hex + '.' + ext
        path = self.path(owner, image_id)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        return image_id

    def remember(self, owner, image_id, text, note=''):
        return ExplicitMemoryStore(self.memory_path).remember(owner, text,
            {'kind': 'photo_ocr', 'image_id': image_id, 'note': note, 'source': 'telegram'})

    def search(self, owner, query):
        terms = query.casefold().split()
        return [item for item in reversed(ExplicitMemoryStore(self.memory_path).list_for_user(owner, None))
                if item['metadata'].get('kind') == 'photo_ocr'
                and all(term in (item['content'] + ' ' + item['metadata'].get('note', '')).casefold() for term in terms)]
