"""Private original images linked to persistent, owner-scoped OCR memories."""
from reliable_layer import memory_layout as layout
import fcntl
import json
import time
from contextlib import contextmanager
import os
import re
import uuid
from pathlib import Path
from reliable_layer.memory import ExplicitMemoryStore


from memory_commands import REMEMBER_COMMAND, parse_categorized_memory, category_matches
from business_card import parse_card


def photo_category(note):
    match = REMEMBER_COMMAND.fullmatch(note.strip())
    tokens = (match[1] or '').split() if match else []
    if tokens and tokens[0] == '분류':
        tokens.pop(0)
    if tokens:
        return parse_categorized_memory(f'분류 {tokens[0]} 사진')[1]
    return []


def search_query(text):
    recall = re.fullmatch(r'기억\s*사진(?:\s+(.*))?', text.strip(), re.DOTALL)
    if recall:
        return (recall.group(1) or '').strip()
    for pattern in (r'사진\s*(?:내용\s*)?검색\s*[:：]?\s*(.+)',
                    r'사진\s*(?:내용에서|내용을|내용)?\s*(.+?)\s*(?:검색해\s*줘|검색해줘|검색해|검색|찾아줘|찾아\s*줘)[.!?]?'):
        match = re.fullmatch(pattern, text.strip(), re.DOTALL)
        if match:
            return match[1].strip()
    return None


class PhotoMemory:
    def __init__(self, memory_path, *, result_limit=1000, chunk_bytes=2*1024*1024, text_limit=500*1024*1024, upload_limit=10*1024**3):
        self.memory_path = Path(memory_path)
        self.result_limit, self.chunk_bytes = result_limit, chunk_bytes
        self.text_limit, self.upload_limit = text_limit, upload_limit
        if min(result_limit, chunk_bytes, text_limit, upload_limit) <= 0:
            raise ValueError('사진 보관 한도는 양수여야 합니다.')
        self.root = ExplicitMemoryStore(self.memory_path).root
        self._defaults = (result_limit, chunk_bytes, text_limit, upload_limit)
        self._loaded_limits = False

    def path(self, owner, image_id):
        if not re.fullmatch(r'[0-9a-f]{32}\.(jpg|png|gif|webp)', image_id):
            raise ValueError('잘못된 사진 ID입니다.')
        user = layout.owner_dir(owner)
        for folder in layout.folders(self.root):
            image = folder/'images'/user/image_id
            if image.exists() or self._meta(image).exists():
                return image
        return self.root/'default/images'/user/image_id

    @staticmethod
    def _meta(image):
        return layout.asset(image,'metadata').with_name(image.name+'.meta.json')

    def _images(self):
        for folder in layout.folders(self.root):
            yield from (folder/'images').glob('*/*')

    @contextmanager
    def _guard(self):
        with layout.storage_lock(self.memory_path), self._photo_lock():
            yield

    @contextmanager
    def _photo_lock(self):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.root / '.lock', os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, 'a') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                location = self.root / 'limits.json'
                if self._loaded_limits and not location.exists():
                    self.result_limit, self.chunk_bytes, self.text_limit, self.upload_limit = self._defaults
                    self._loaded_limits = False
                if location.exists():
                    self._loaded_limits = True
                    for key,value in self._validate_limits(json.loads(location.read_text())).items():
                        setattr(self,key,value)
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    @staticmethod
    def _validate_limits(values):
        ranges = {'result_limit':(1,100000), 'chunk_bytes':(4,64*1024**2),
                  'text_limit':(4,1024**4), 'upload_limit':(1,100*1024**4)}
        result = {}
        for key,(low,high) in ranges.items():
            value = values.get(key)
            if isinstance(value,bool) or not isinstance(value,int) or not low <= value <= high:
                raise ValueError(f'{key}: {low}~{high} 범위의 정수를 입력하세요.')
            result[key] = value
        if result['chunk_bytes'] > result['text_limit']:
            raise ValueError('TXT 파일당 한도는 TXT 전체 한도 이하여야 합니다.')
        return result

    def limits(self):
        with self._guard():
            return {key:getattr(self,key) for key in ('result_limit','chunk_bytes','text_limit','upload_limit')}

    def save_limits(self, values):
        limits = self._validate_limits(values)
        with self._guard():
            # Persist independently of bot credentials; no password is stored here.
            self._write(self.root/'limits.json',json.dumps(limits).encode())
            self._loaded_limits = True
            for key,value in limits.items():
                setattr(self,key,value)
            self._prune()
            for _,row in self._records():
                image = self.path(row['owner'],row['image_id'])
                files = sorted(layout.asset(image,'ocr').parent.glob(image.name+'.*.txt'))
                if any(path.stat().st_size > self.chunk_bytes for path in files):
                    content = b''.join(path.read_bytes() for path in files)
                    offset,index = 0,0
                    while offset < len(content):
                        end = min(offset+self.chunk_bytes,len(content))
                        while end < len(content) and end > offset and content[end] & 0xc0 == 0x80:
                            end -= 1
                        self._write(layout.asset(image,'ocr').with_name(image.name+f'.{index:06d}.txt'),content[offset:end])
                        offset,index = end,index+1
                    for path in files:
                        if int(path.name.split('.')[-2]) >= index:
                            path.unlink(missing_ok=True)
            return limits

    def _write(self, path, content):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
        fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _records(self):
        return [(path, json.loads(path.read_text())) for folder in layout.folders(self.root)
                for path in (folder/'metadata').glob('*/*.meta.json')]

    def _remove(self, record, *, original_only=False):
        path, row = record
        image = self.path(row['owner'], row['image_id'])
        image.unlink(missing_ok=True)
        image.with_name(image.name+'.active').unlink(missing_ok=True)
        if not original_only:
            ExplicitMemoryStore(self.memory_path).delete(row['owner'], row['memory_id'])
            for text in layout.asset(image,'ocr').parent.glob(image.name + '.*.txt'):
                text.unlink(missing_ok=True)
            path.unlink(missing_ok=True)

    def _prune(self, protected=None):
        records = sorted(self._records(), key=lambda record: record[1]['created_at'])
        text_size = sum(row['text_bytes'] for _, row in records)
        while len(records) > self.result_limit or text_size > self.text_limit:
            record = records.pop(0)
            text_size -= record[1]['text_bytes']
            self._remove(record)
        images = sorted((path for path in self._images() if re.fullmatch(r'[0-9a-f]{32}\.(jpg|png|gif|webp)', path.name)), key=lambda path:path.stat().st_mtime)
        size = sum(path.stat().st_size for path in images)
        for path in images:
            if size <= self.upload_limit:
                break
            active = path.with_name(path.name+'.active')
            if path == protected or (active.exists() and time.time()-active.stat().st_mtime < 3600):
                continue
            size -= path.stat().st_size
            path.unlink(missing_ok=True)

    def _sync_owner(self, owner):
        # Upgrade older photo memories without changing their memory IDs.
        for item in ExplicitMemoryStore(self.memory_path).list_for_user(owner,None):
            if item['metadata'].get('kind') != 'photo_ocr':
                continue
            image = self.path(owner,item['metadata']['image_id'])
            meta = self._meta(image)
            if meta.exists():
                continue
            content = item['content'].encode('utf-8')
            image.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            offset, index = 0, 0
            while offset < len(content):
                end = min(offset+self.chunk_bytes,len(content))
                while end < len(content) and end > offset and content[end] & 0xc0 == 0x80:
                    end -= 1
                if end == offset:
                    raise ValueError('TXT 분할 크기가 UTF-8 문자보다 작습니다.')
                self._write(layout.asset(image,'ocr').with_name(image.name+f'.{index:06d}.txt'),content[offset:end])
                offset,index = end,index+1
            self._write(meta,json.dumps({'owner':owner,'image_id':image.name,'memory_id':item['id'],
                'created_at':item['created_at'],'text_bytes':len(content)}).encode())

    def delete_ocr(self, owner, memory_id):
        with self._guard():
            self._sync_owner(owner)
            store = ExplicitMemoryStore(self.memory_path)
            for path, row in self._records():
                if row['owner'] != owner or row['memory_id'] != memory_id:
                    continue
                image = self.path(owner, row['image_id'])
                if not image.is_file():
                    self._remove((path, row))
                    return
                store.erase_ocr(owner, memory_id)
                for text in layout.asset(image,'ocr').parent.glob(image.name+'.*.txt'):
                    text.unlink(missing_ok=True)
                self._write(path, json.dumps(dict(row, text_bytes=0)).encode())
                return
            raise ValueError('사진 기억을 찾을 수 없습니다.')

    def discard(self, owner, image_id):
        with self._guard():
            image = self.path(owner,image_id)
            image.unlink(missing_ok=True)
            image.with_name(image.name+'.active').unlink(missing_ok=True)

    def cleanup(self, owner):
        with self._guard():
            self._sync_owner(owner)
            live = {item['id'] for item in ExplicitMemoryStore(self.memory_path).list_for_user(owner, None)}
            for record in self._records():
                if record[1]['owner'] == owner and record[1]['memory_id'] not in live:
                    self._remove(record)
            self._prune()

    def deletion_command(self, owner, text):
        match = re.fullmatch(r'기억\s*사진\s+(원본삭제|삭제|삭제확인|삭제취소)\s+(.+)', text.strip(), re.DOTALL)
        if not match:
            return None
        action, value = match.groups()
        self.cleanup(owner)
        with self._guard():
            location = self.root / 'deletions.json'
            requests = json.loads(location.read_text()) if location.exists() else {}
            requests = {key:row for key,row in requests.items() if row['deadline'] > time.time()}
            if action in {'삭제확인','삭제취소'}:
                request = requests.get(value)
                if not request or request['owner'] != owner:
                    raise ValueError('삭제 확인 코드가 없거나 만료되었습니다. 다시 삭제를 요청하세요.')
                del requests[value]
                self._write(location, json.dumps(requests).encode())
                if action == '삭제취소':
                    return '사진 삭제를 취소했습니다.'
                count = 0
                for record in self._records():
                    row = record[1]
                    if row['owner'] == owner and row['memory_id'] in request['ids']:
                        self._remove(record, original_only=request['original_only'])
                        count += 1
                return f"확인한 사진 {count}건의 " + ('원본만 삭제했습니다. OCR TXT와 기억은 유지합니다.' if request['original_only'] else '원본·OCR TXT·기억을 삭제했습니다.')
            items = [item for item in ExplicitMemoryStore(self.memory_path).list_for_user(owner,None)
                     if item['metadata'].get('kind') == 'photo_ocr'
                     and (value == '전체' or all(term in (item['content']+' '+item['metadata'].get('note','')).casefold() for term in value.casefold().split()))]
            if not items:
                return '삭제할 사진 기억이 없습니다.'
            if len(requests) >= 128:
                raise ValueError('삭제 확인 대기가 많습니다. 잠시 후 다시 요청하세요.')
            token = uuid.uuid4().hex
            requests[token] = {'owner':owner,'ids':[item['id'] for item in items],
                               'original_only':action=='원본삭제','deadline':time.time()+600}
            self._write(location,json.dumps(requests).encode())
            preview = '\n'.join(f"- {item['metadata'].get('note','사진')} · {item['content'][:120]}" for item in items[:20])
            scope = '원본만 삭제 (OCR TXT와 기억 유지)' if action=='원본삭제' else '원본·OCR TXT·기억 전체 삭제'
            return f'{len(items)}건 {scope}를 진행할까요? 아직 삭제하지 않았습니다.\n{preview}\n확인: 기억사진 삭제확인 {token}\n취소: 기억사진 삭제취소 {token}\n확인 코드는 10분간 유효합니다.'

    def save_image(self, owner, content):
        self.limits()
        if not content or len(content) > min(20*1024*1024, self.upload_limit):
            raise ValueError('사진은 20MiB 이하이며 원본 보관 한도 이하여야 합니다.')
        ext = ('jpg' if content.startswith(b'\xff\xd8\xff') else
               'png' if content.startswith(b'\x89PNG\r\n\x1a\n') else
               'gif' if content.startswith((b'GIF87a', b'GIF89a')) else
               'webp' if content.startswith(b'RIFF') and content[8:12] == b'WEBP' else None)
        if not ext:
            raise ValueError('사진 기억에는 JPG·PNG·GIF·WebP 이미지를 보내세요.')
        image_id = uuid.uuid4().hex + '.' + ext
        path = self.path(owner, image_id)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._guard():
            self._write(path, content)
            self._write(path.with_name(path.name+'.active'),b'')
            self._prune(protected=path)
            total = sum(image.stat().st_size for image in self._images() if re.fullmatch(r'[0-9a-f]{32}\.(jpg|png|gif|webp)',image.name))
            if total > self.upload_limit:
                path.unlink(missing_ok=True)
                path.with_name(path.name+'.active').unlink(missing_ok=True)
                raise ValueError('사진 보관 한도에 도달했습니다. 처리 중인 사진이 끝난 뒤 다시 요청하세요.')
        return image_id

    def remember(self, owner, image_id, text, note='', *, source_url='', image_url=''):
        image = self.path(owner, image_id)
        metadata = {'kind':'photo_ocr', 'image_id':image_id, 'note':note, 'source':'telegram'}
        category = photo_category(note)
        if category:
            metadata['category_path'] = category
        if '명함' in category:
            text, metadata['business_card'] = parse_card(text)
            metadata.update(source_url=source_url, image_url=image_url)
        content = text.encode('utf-8')
        with self._guard():
            if len(content) > self.text_limit:
                raise ValueError('사진 OCR 내용이 TXT 전체 보관 한도를 초과합니다.')
            if not image.is_file():
                raise ValueError('사진 원본이 정리되었습니다. 다시 업로드하세요.')
            if category:
                target = layout.register(self.root,category)/'images'/layout.owner_dir(owner)/image_id
                target.parent.mkdir(exist_ok=True,mode=0o700)
                image.replace(target)
                image.with_name(image.name+'.active').replace(target.with_name(image.name+'.active'))
                image = target
            memory_id = None
            try:
                offset, index = 0, 0
                while offset < len(content):
                    end = min(offset+self.chunk_bytes, len(content))
                    while end < len(content) and end > offset and content[end] & 0xc0 == 0x80:
                        end -= 1
                    if end == offset:
                        raise ValueError('TXT 분할 크기가 UTF-8 문자보다 작습니다.')
                    self._write(layout.asset(image,'ocr').with_name(image.name+f'.{index:06d}.txt'), content[offset:end])
                    offset, index = end, index+1
                memory_id = ExplicitMemoryStore(self.memory_path).remember(owner, text, metadata)
                self._write(self._meta(image), json.dumps({
                    'owner':owner, 'image_id':image_id, 'memory_id':memory_id,
                    'created_at':time.time(), 'text_bytes':len(content)},ensure_ascii=False).encode())
                image.with_name(image.name+'.active').unlink(missing_ok=True)
                self._prune()
                return memory_id
            except Exception:
                if memory_id:
                    ExplicitMemoryStore(self.memory_path).delete(owner,memory_id)
                for path in layout.asset(image,'ocr').parent.glob(image.name+'.*.txt'):
                    path.unlink(missing_ok=True)
                self._meta(image).unlink(missing_ok=True)
                raise

    def search(self, owner, query):
        self.cleanup(owner)
        photos = [item for item in reversed(ExplicitMemoryStore(self.memory_path).list_for_user(owner, None))
                  if item['metadata'].get('kind') == 'photo_ocr']
        terms = query.split()
        if terms:
            selected = [item for item in photos if category_matches(item['metadata'], terms[0])]
            if selected:
                photos = selected
                terms.pop(0)
        for term in terms:
            photos = [item for item in photos if term.casefold() in ' '.join([
                item['content'], item['metadata'].get('note', ''),
                *item['metadata'].get('business_card', {}).values()]).casefold()]
        return photos
