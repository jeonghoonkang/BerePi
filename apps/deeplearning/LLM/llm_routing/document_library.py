"""Persistent document jobs with bounded TXT results and oldest-first upload retention."""
from __future__ import annotations

import base64
import fcntl
import json
import os
import re
import tempfile
import threading
import time
import uuid
import unicodedata
from contextlib import contextmanager
from pathlib import Path

from attachment_inputs import decode_files
from pdf_summary import RoutingRequest, error_detail
from service_activity import activity_payload
from token_usage import output_tokens


class DocumentLibrary:
    def __init__(self, root, route, *, result_limit=1000, chunk_bytes=2*1024*1024,
                 text_limit=500*1024*1024, upload_limit=10*1024**3):
        self.root, self.route = Path(root), route
        self.result_limit, self.chunk_bytes = result_limit, chunk_bytes
        self.text_limit, self.upload_limit = text_limit, upload_limit
        if min(result_limit, chunk_bytes, text_limit, upload_limit) < 1:
            raise ValueError('보관 한도는 양수여야 합니다.')
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.sources, self.texts = self.root/'uploads', self.root/'results'
        self.sources.mkdir(exist_ok=True, mode=0o700)
        self.texts.mkdir(exist_ok=True, mode=0o700)
        self.index = self.root/'index.json'
        self.lock = threading.RLock()

    @contextmanager
    def _guard(self):
        with self.lock:
            fd = os.open(self.root/'library.lock', os.O_CREAT | os.O_RDWR, 0o600)
            with os.fdopen(fd, 'a+b') as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                try:
                    settings = self.root/'limits.json'
                    if settings.exists():
                        from photo_memory import PhotoMemory
                        for key,value in PhotoMemory._validate_limits(json.loads(settings.read_text())).items():
                            setattr(self,key,value)
                    yield
                finally:
                    fcntl.flock(stream, fcntl.LOCK_UN)

    def limits(self):
        with self._guard():
            return {key:getattr(self,key) for key in ('result_limit','chunk_bytes','text_limit','upload_limit')}

    def save_limits(self, values):
        from photo_memory import PhotoMemory
        values = PhotoMemory._validate_limits(values)
        with self._guard():
            data = self._load()
            active = {job['source_id'] for job in data['jobs'] if job['status'] in {'queued','running'}}
            if sum(row['bytes'] for row in data['sources'] if row['id'] in active) > values['upload_limit']:
                raise ValueError('처리 중인 원본 용량보다 한도를 낮출 수 없습니다. 작업 완료 후 다시 설정하세요.')
            while len(data['results']) > values['result_limit'] or sum(row['bytes'] for row in data['results']) > values['text_limit']:
                data['results'].pop(0)
                data['pruned_results'] += 1
            while sum(row['bytes'] for row in data['sources']) > values['upload_limit']:
                old = next(row for row in data['sources'] if row['id'] not in active)
                data['sources'].remove(old)
                data['pruned_uploads'] += 1
            try:
                for row in data['results']:
                    if not any((self.texts/name).stat().st_size > values['chunk_bytes'] for name in row['chunks']):
                        continue
                    content = b''.join((self.texts/name).read_bytes() for name in row['chunks'])
                    prefix, offset, chunks = uuid.uuid4().hex,0,[]
                    while offset < len(content):
                        end = min(offset+values['chunk_bytes'],len(content))
                        while end<len(content) and end>offset and content[end]&0xc0==0x80:
                            end -= 1
                        name = f'{prefix}.{len(chunks):06d}.txt'
                        fd = os.open(self.texts/name,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                        with os.fdopen(fd,'wb') as stream:
                            stream.write(content[offset:end])
                            stream.flush()
                            os.fsync(stream.fileno())
                        chunks.append(name)
                        offset=end
                    row['chunks']=chunks
                self._save(data)
                fd,name = tempfile.mkstemp(dir=self.root,prefix='.limits-')
                try:
                    with os.fdopen(fd,'w') as stream:
                        json.dump(values,stream)
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.replace(name,self.root/'limits.json')
                finally:
                    if os.path.exists(name):
                        os.unlink(name)
                for key,value in values.items():
                    setattr(self,key,value)
                return values
            except Exception:
                self._cleanup(self._load())
                raise

    def _load(self):
        if not self.index.exists():
            if any(self.sources.glob('*.bin')) or any(self.texts.glob('*.txt')):
                raise ValueError('보관 인덱스가 없지만 파일이 존재합니다. 인덱스와 파일을 함께 복원하세요.')
            return {'sources': [], 'results': [], 'jobs': [], 'pruned_uploads': 0, 'pruned_results': 0}
        data = json.loads(self.index.read_text())
        if not all(isinstance(data.get(k), list) for k in ('sources', 'results', 'jobs')):
            raise ValueError('문서 보관 인덱스 형식이 잘못되었습니다.')
        for job in data['jobs']:
            if job.get('status') in {'queued', 'running'} and job.get('pid'):
                try:
                    os.kill(job['pid'], 0)
                except ProcessLookupError:
                    job.update(status='error', error='서버 재시작으로 중단되었습니다. 파일을 다시 보내세요.', progress='처리 중단')
        return data

    def _save(self, data):
        fd, name = tempfile.mkstemp(dir=self.root, prefix='.index-')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(data, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.index)
        finally:
            if os.path.exists(name):
                os.unlink(name)
        self._cleanup(data)

    def _cleanup(self, data):
        # Only remove owned, unreferenced files after the new index is committed.
        sources = {row['id'] + '.bin' for row in data['sources']}
        chunks = {name for row in data['results'] for name in row['chunks']}
        for directory, keep, pattern in ((self.sources, sources, r'[0-9a-f]{32}\.bin'),
                                          (self.texts, chunks, r'[0-9a-f]{32}\.\d+\.txt')):
            for path in directory.iterdir():
                if re.fullmatch(pattern, path.name) and path.name not in keep:
                    path.unlink(missing_ok=True)

    @staticmethod
    def _id(value):
        if not re.fullmatch(r'[0-9a-f]{32}', str(value)):
            raise ValueError('잘못된 문서 ID입니다.')
        return str(value)

    @staticmethod
    def _public_job(job):
        return {key: value for key, value in job.items() if key not in {'pid'}}

    def resolve(self, prompt, selected=None):
        text = unicodedata.normalize('NFC', str(prompt))
        with self._guard():
            data = self._load()
            names = {}
            for row in [*data['jobs'], *data['results'], *data['sources']]:
                name = unicodedata.normalize('NFC', row['name'])
                if re.search(r'(?<![\w])'+re.escape(name)+r'(?![A-Za-z0-9_.-])', text):
                    names[name] = True
            for match in re.finditer(r'([^\s\"<>]+\.(?:pdf|hwpx|png|jpe?g|gif|webp|txt|md|csv|json|log|yaml|yml))(?![A-Za-z0-9_.-])', text, re.I):
                token = match.group(1).strip("'()[]")
                if not any(name.endswith(token) for name in names):
                    names[token] = True
            groups = []
            for name in sorted(names):
                candidates = [dict(row) for row in data['sources'] if unicodedata.normalize('NFC', row['name'])==name
                              and (self.sources/(row['id']+'.bin')).exists()]
                groups.append({'name':name, 'candidates':candidates})
            return {'ok':True, 'groups':groups}

    def reuse(self, prompt, selected=None):
        groups = self.resolve(prompt)['groups']
        selected = selected or []
        if not isinstance(selected, list) or len(selected)>10:
            raise ValueError('저장 원본 선택은 최대 10개입니다.')
        for identifier in selected: self._id(identifier)
        files, used = [], []
        for group in groups:
            candidates = group['candidates']
            if not candidates:
                raise ValueError(group['name']+': 원본이 삭제되었습니다. 파일을 다시 업로드하세요.')
            matches = [row for row in candidates if row['id'] in selected]
            if len(candidates)>1 and len(matches)!=1:
                raise ValueError(group['name']+': 동명 파일이 여러 개입니다. 사용할 원본을 선택하세요.')
            row = matches[0] if matches else candidates[0]
            try:
                source = self.source(row['id'])
            except (ValueError, OSError) as exc:
                raise ValueError(group['name']+': 원본을 사용할 수 없습니다. 파일을 다시 업로드하세요.') from exc
            files.append({'name':source['name'], 'content_base64':base64.b64encode(source['content']).decode()})
            used.append(row['id'])
        if set(selected)-set(used):
            raise ValueError('프롬프트 파일명과 선택한 원본이 일치하지 않습니다.')
        decode_files(files)
        return files, used

    def submit(self, payload):
        self.limits()
        task = payload.get('task', 'summary')
        if task not in {'summary', 'extract'}:
            raise ValueError('요약 또는 정보 추출을 선택하세요.')
        instruction = str(payload.get('instruction') or '').strip()
        if len(instruction) > 12000:
            raise ValueError('요청 내용은 최대 12,000자입니다.')
        if task == 'extract' and not instruction:
            raise ValueError('추출할 항목을 입력하세요. 예: 날짜, 담당자, 금액을 표로 정리')
        files = payload.get('files')
        reuse_id = None
        if not files:
            files, used = self.reuse(instruction, payload.get('stored_file_ids'))
            reuse_id = used[0] if len(used)==1 else None
        if not isinstance(files, list) or len(files) != 1:
            raise ValueError('한 번에 파일 하나를 선택하세요.')
        _, name, content = decode_files(files)[0]
        if len(content) > self.upload_limit:
            raise ValueError('파일 하나가 전체 업로드 보관 한도를 초과합니다.')
        timeout = int(payload.get('timeout') or 180)
        if not 10 <= timeout <= 1800:
            raise ValueError('요청 제한 시간은 10~1800초입니다.')
        identifier = uuid.uuid4().hex
        with self._guard():
            data = self._load()
            active = [job for job in data['jobs'] if job['status'] in {'queued', 'running'}]
            # Interrupted processes cannot retain quota/queue slots forever.
            for job in active:
                try:
                    os.kill(job.get('pid', 0), 0)
                except ProcessLookupError:
                    job.update(status='error', error='서버 재시작으로 중단되었습니다. 파일을 다시 보내세요.')
            active = [job for job in active if job['status'] in {'queued', 'running'}]
            if len(active) >= 4:
                raise ValueError('처리 중인 문서가 많습니다. 완료 후 다시 시도하세요.')
            pinned = {job['source_id'] for job in active}
            if reuse_id and not any(row['id']==reuse_id for row in data['sources']):
                raise ValueError('원본이 삭제되었습니다. 다시 업로드하세요.')
            while sum(row['bytes'] for row in data['sources']) + (0 if reuse_id else len(content)) > self.upload_limit:
                old = next((row for row in data['sources'] if row['id'] not in pinned), None)
                if old is None:
                    raise ValueError('처리 중인 원본이 보관 한도를 사용하고 있습니다. 잠시 후 다시 시도하세요.')
                data['sources'].remove(old)
                data['pruned_uploads'] += 1
            path = self.sources/(identifier + '.bin')
            if not reuse_id:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
            source = {'id': identifier, 'name': name, 'bytes': len(content), 'created_at': time.time()}
            job = {'id': identifier, 'source_id': reuse_id or identifier, 'name': name, 'task': task,
                   'instruction': instruction, 'status': 'queued', 'progress': '처리 대기', 'error': '',
                   'created_at': source['created_at'], 'pid': os.getpid()}
            if not reuse_id:
                data['sources'].append(source)
            waiting = [row for row in data['jobs'] if row['status'] in {'queued', 'running'}]
            finished = [row for row in data['jobs'] if row['status'] not in {'queued', 'running'}]
            data['jobs'] = [*finished[-(999-len(waiting)):], *waiting, job]
            try:
                self._save(data)
            except Exception:
                committed = self.index.exists() and any(row['id'] == identifier for row in json.loads(self.index.read_text())['sources'])
                if not committed:
                    path.unlink(missing_ok=True)
                raise
        options = {k: payload[k] for k in ('target_id', 'model') if payload.get(k)}
        options['timeout'] = timeout
        try:
            self._launch(identifier, options)
        except Exception as exc:
            self._update_job(identifier, status='error', error=error_detail(exc), progress='작업 시작 실패')
            raise
        return {'ok': True, 'job': self._public_job(job)}

    def _launch(self, identifier, options):
        threading.Thread(target=self._run, args=(identifier, options), daemon=True).start()

    def _update_job(self, identifier, **fields):
        with self._guard():
            data = self._load()
            job = next((row for row in data['jobs'] if row['id'] == identifier), None)
            if job is not None:
                job.update(fields)
                self._save(data)

    def _run(self, identifier, options):
        started_at, started_clock = time.time(), time.monotonic()
        executions = []
        try:
            self._update_job(identifier, status='running', started_at=started_at, progress='파일 내용을 읽고 있습니다.')
            job = self.job(identifier)['job']
            source = self.source(job['source_id'])
            prompt = ('첨부 파일 전체의 핵심 내용과 주요 수치·결론을 한국어로 요약하세요.' if job['task'] == 'summary'
                      else '첨부 파일에서 다음 요청에 해당하는 정보를 추출하세요. 찾을 수 없는 항목은 없다고 표시하고 추측하지 마세요.')
            prompt += '\n사용자 요청: ' + job['instruction']
            # Supply the task on every PDF chunk and final synthesis, including extraction tasks.
            system = ('문서 요약 작업입니다.' if job['task'] == 'summary' else
                      '이 작업의 목적은 정보 추출입니다. 구간 결과와 최종 결과에도 사용자가 요청한 모든 항목과 근거 페이지를 보존하세요. 일반적인 요약으로 대체하지 마세요.')
            body = RoutingRequest({'prompt': prompt, 'system': system, 'use_memory': False,
                'files': [{'name': source['name'], 'content_base64': base64.b64encode(source['content']).decode()}],
                'client_id': 'document-library', **options})
            body = activity_payload(body, feature='document_extract' if job['task']=='extract' else 'document_summary', stage='파일 전처리·모델 호출')
            body.document_task = job['task']
            body.progress = lambda text: self._update_job(identifier, progress=text)
            def observe(entry):
                keys = ('model', 'gpu', 'host', 'port', 'gpu_basis')
                if not any(all(item.get(key)==entry.get(key) for key in keys) for item in executions):
                    executions.append(dict(entry))
                    self._update_job(identifier, model_usage=list(executions))
            body.execution_observer = observe
            result = dict(self.route(body))
            if not executions:
                target = result.get('llm_dispatch_target') or {}
                executions.append({'model': result.get('model') or target.get('model') or '',
                    'gpu': target.get('selected_gpu_device') or result.get('selected_gpu_label') or '',
                    'gpu_basis': 'configured' if target.get('selected_gpu') or target.get('selected_gpu_label') else 'server-auto' if target else 'unknown',
                    'host': result.get('target_host') or target.get('target_host') or '',
                    'port': result.get('target_port') or target.get('target_port') or ''})
            result['execution'] = {'started_at': started_at, 'finished_at': time.time(),
                'duration_seconds': max(0, time.monotonic()-started_clock), 'model_usage': list(executions),
                'output_tokens': result.get('pdf_output_tokens') if 'pdf_output_tokens' in result else output_tokens(result)}
            text = str(result.get('response') or '').strip()
            if result.get('ok') is False or result.get('error') or not text:
                raise RuntimeError(str(result.get('error') or '빈 문서 처리 응답입니다.'))
            partial = result.get('pdf_summary', {}).get('complete') is False
            self._store_result(identifier, text, result, partial)
        except Exception as exc:
            self._update_job(identifier, status='error', error=error_detail(exc), progress='처리에 실패했습니다.',
                finished_at=time.time(), duration_seconds=max(0, time.monotonic()-started_clock), model_usage=list(executions))

    def _store_result(self, identifier, text, result, partial=False):
        content = text.encode('utf-8')
        with self._guard():
            if len(content) > self.text_limit:
                raise ValueError('결과 하나가 전체 TXT 보관 한도를 초과합니다.')
            data = self._load()
            job = next(row for row in data['jobs'] if row['id'] == identifier)
            chunks, offset = [], 0
            try:
                while offset < len(content):
                    end = min(len(content), offset + self.chunk_bytes)
                    while end < len(content) and end > offset and content[end] & 0xc0 == 0x80:
                        end -= 1
                    if end == offset:
                        raise ValueError('TXT 분할 크기가 UTF-8 문자보다 작습니다.')
                    name = f'{identifier}.{len(chunks):06d}.txt'
                    fd = os.open(self.texts/name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(fd, 'wb') as stream:
                        stream.write(content[offset:end])
                        stream.flush()
                        os.fsync(stream.fileno())
                    chunks.append(name)
                    offset = end
                entry = {'id': identifier, 'source_id': job['source_id'], 'name': job['name'], 'task': job['task'],
                    'instruction': job['instruction'], 'created_at': time.time(), 'bytes': len(content), 'chunks': chunks,
                    'model': result.get('model', ''), 'partial': partial, **result.get('execution', {})}
                data['results'].append(entry)
                while len(data['results']) > self.result_limit or sum(row['bytes'] for row in data['results']) > self.text_limit:
                    data['results'].pop(0)
                    data['pruned_results'] += 1
                job.update(**result.get('execution', {}))
                job.update(status='partial' if partial else 'done', progress='일부 완료: 최종 통합 실패' if partial else '처리 완료', result_id=identifier)
                self._save(data)
            except Exception:
                # A successfully replaced index is the source of truth, including after cleanup failures.
                self._cleanup(self._load())
                raise

    def job(self, identifier):
        self._id(identifier)
        with self._guard():
            data = self._load()
            job = next((row for row in data['jobs'] if row['id'] == identifier), None)
            if job is None:
                raise ValueError('작업을 찾을 수 없습니다.')
            return {'ok': True, 'job': self._public_job(job)}

    def source(self, identifier):
        self._id(identifier)
        with self._guard():
            row = next((row for row in self._load()['sources'] if row['id'] == identifier), None)
            if row is None:
                raise ValueError('원본이 용량 정책에 따라 정리되었거나 존재하지 않습니다.')
            return {**row, 'content': (self.sources/(identifier+'.bin')).read_bytes()}

    def result(self, identifier):
        self._id(identifier)
        with self._guard():
            data = self._load()
            row = next((row for row in data['results'] if row['id'] == identifier), None)
            if row is None:
                raise ValueError('결과가 보관 한도에 따라 정리되었거나 존재하지 않습니다.')
            content = b''.join((self.texts/name).read_bytes() for name in row['chunks']).decode('utf-8')
            return {'ok': True, 'result': {**row, 'text': content,
                'source_available': any(source['id'] == row['source_id'] for source in data['sources'])}}

    def delete(self, identifier, *, confirmed=False, mode='all'):
        self._id(identifier)
        if mode not in {'all', 'source'}:
            raise ValueError('삭제 범위가 잘못되었습니다.')
        if confirmed is not True:
            raise ValueError('삭제 범위를 먼저 확인하세요.')
        with self._guard():
            data = self._load()
            result = next((row for row in data['results'] if row['id'] == identifier), None)
            if result is None:
                raise ValueError('삭제할 결과가 존재하지 않습니다.')
            source_id = result['source_id']
            if any(job['source_id'] == source_id and job['status'] in {'queued', 'running'} for job in data['jobs']):
                raise ValueError('처리 중인 파일은 삭제할 수 없습니다.')
            if mode == 'source':
                data['sources'] = [row for row in data['sources'] if row['id'] != source_id]
                self._save(data)
                return {'ok': True, 'message': '원본 파일만 삭제했습니다. 요청 내용과 결과 TXT는 유지됩니다.'}
            data['results'] = [row for row in data['results'] if row['id'] != identifier]
            source_shared = any(row['source_id'] == source_id for row in data['results'])
            if not source_shared:
                data['sources'] = [row for row in data['sources'] if row['id'] != source_id]
            data['jobs'] = [job for job in data['jobs'] if job['id'] != identifier]
            self._save(data)
            return {'ok': True, 'message': '저장된 결과와 원본을 삭제했습니다.' if not source_shared else '저장된 결과를 삭제했습니다. 공유 원본은 유지했습니다.'}

    def page(self, page=1):
        with self._guard():
            data = self._load()
            self._cleanup(data)
            count = len(data['results'])
            pages = max(1, (count+24)//25)
            page = max(1, min(int(page), pages))
            available = {row['id'] for row in data['sources']}
            items = [{**row, 'source_available': row['source_id'] in available}
                     for row in reversed(data['results'])]
            return {'ok': True, 'items': items[(page-1)*25:page*25], 'page': page, 'pages': pages,
                'total_count': count, 'result_limit': self.result_limit, 'chunk_limit': self.chunk_bytes,
                'text_bytes': sum(row['bytes'] for row in data['results']), 'text_limit': self.text_limit,
                'upload_bytes': sum(row['bytes'] for row in data['sources']), 'upload_limit': self.upload_limit,
                'upload_count': len(data['sources']), 'pruned_uploads': data['pruned_uploads'],
                'pruned_results': data['pruned_results'],
                'jobs': [self._public_job(job) for job in reversed(data['jobs']) if job['status'] in {'queued', 'running', 'error'}][:20]}
