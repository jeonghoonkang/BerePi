"""Bounded, in-memory request activity, exposed only through the admin endpoint."""
import copy
import re
import threading
import time
from collections import deque

FEATURES = {
    'prompt': ('일반 프롬프트', '프롬프트 테스트·일반 API 요청'),
    'compare': ('모델 비교', '활성 모델별 동일 요청 비교'),
    'telegram': ('텔레그램 질문', '텔레그램에서 받은 질문·파일 요청'),
    'memory_summary': ('기억 요약', '서버에 저장된 기억의 LLM 요약'),
    'document_summary': ('파일 요약', '업로드 문서의 전체 요약'),
    'document_extract': ('정보 추출', '업로드 문서의 항목별 추출'),
    'pdf_summary': ('PDF 분할·통합', '긴 PDF 구간 처리 및 최종 통합'),
    'image_ocr': ('이미지 OCR·사진 기억', '이미지 글자 추출 및 사진 기억'),
    'gcp': ('GCP 요청', 'Google AI Studio 전용 요청'),
    'bedrock': ('Bedrock 요청', 'AWS Bedrock 전용 요청'),
}


class ActivityPayload(dict):
    pass


def activity_payload(payload, feature=None, stage=None):
    prepared = ActivityPayload(payload) if type(payload) is dict else copy.copy(payload)
    if feature:
        prepared.activity_feature = feature
    if stage:
        prepared.activity_stage = stage
    return prepared


def user_prompt(payload):
    if isinstance(payload.get('prompt'), str) and payload['prompt'].strip():
        return payload['prompt']
    for row in reversed(payload.get('messages') or []):
        if not isinstance(row, dict) or row.get('role') != 'user':
            continue
        content = row.get('content', '')
        return content if isinstance(content, str) else '\n'.join(
            str(part.get('text') or '') for part in content if isinstance(part, dict) and part.get('type') == 'text')
    return ''


def clean(text, secret=''):
    text = str(text or '')
    if secret:
        text = text.replace(secret, '[redacted]')
    text = re.sub(r'(https?://)[^/\s@]+@', r'\1[redacted]@', text)
    text = re.sub(r'\b\d+:[A-Za-z0-9_-]{20,}', '[redacted]', text)
    text = re.sub(r'(?i)(Bearer\s+)[A-Za-z0-9._~+/-]+', r'\1[redacted]', text)
    text = re.sub(r'(?i)((?:password|api[_-]?key|token)\s*[:=]\s*)[^\s,;]+', r'\1[redacted]', text)
    return text


class ServiceActivity:
    def __init__(self):
        self.lock = threading.RLock()
        self.current = {}
        self.recent = deque(maxlen=50)
        self.local = threading.local()

    def queue(self, identifier, target, payload, client, gpu):
        prompt = clean(user_prompt(payload), getattr(target, 'password', ''))
        feature = getattr(payload, 'activity_feature', '')
        if feature not in FEATURES:
            feature = ('compare' if 'compare' in client else 'image_ocr' if 'ocr' in client else
                       'telegram' if client.startswith('telegram:') else
                       'gcp' if target.api_type == 'google_ai_studio' else
                       'bedrock' if target.api_type == 'bedrock' else 'prompt')
        with self.lock:
            self.current[identifier] = {
                'id': identifier, 'target_id': target.id, 'target_name': clean(target.name),
                'host': target.host, 'port': target.port, 'api_type': target.api_type,
                'gpu': clean(gpu), 'gpu_selection': target.selected_gpu,
                'gpu_basis': 'configured' if target.selected_gpu or target.selected_gpu_label else 'server-auto',
                'model': clean(payload.get('model') or target.model or '서버 기본 모델'),
                'feature': feature, 'stage': clean(getattr(payload, 'activity_stage', '')),
                'client': clean(client)[:200], 'prompt': prompt[:8000], 'prompt_truncated': len(prompt)>8000,
                'enqueued_at': time.time(), 'started_at': None, 'model_started_at': None,
                'status': 'queued', 'error': '', '_secret': getattr(target, 'password', ''), '_queued_clock': time.monotonic(),
            }

    def start(self, identifier):
        self.local.identifier = identifier
        with self.lock:
            row = self.current.get(identifier)
            if row:
                row.update(started_at=time.time(), status='preparing', _started_clock=time.monotonic())

    def backend(self, model):
        with self.lock:
            row = self.current.get(getattr(self.local, 'identifier', ''))
            if row:
                row.update(model=clean(model or row['model']), model_started_at=time.time(),
                           status='running', _model_clock=time.monotonic())

    def finish(self, identifier, error=None):
        with self.lock:
            row = self.current.pop(identifier, None)
            if row:
                now = time.monotonic()
                row.update(status='error' if error else 'done', finished_at=time.time(), error=clean(error, row.get('_secret', ''))[:2000],
                    duration_seconds=max(0, now-row.get('_model_clock', row.get('_started_clock', now))),
                    queue_wait_seconds=max(0, row.get('_started_clock', now)-row['_queued_clock']))
                self.recent.append(row)
        self.local.identifier = None

    def cancel(self, identifier):
        with self.lock:
            self.current.pop(identifier, None)

    def _priorities(self):
        fields = ('model', 'host', 'port', 'gpu', 'gpu_selection', 'gpu_basis')
        groups = {}
        for row in self.recent:
            if row['status'] != 'done' or row['model_started_at'] is None:
                continue
            key = tuple(row[field] for field in fields)
            group = groups.setdefault(key, dict(zip(fields, key), count=0, total_seconds=0))
            group['count'] += 1
            group['total_seconds'] += row['duration_seconds']
        for group in groups.values():
            group['average_seconds'] = group['total_seconds'] / group['count']
        ranked = sorted(groups.values(), key=lambda g: g['average_seconds'])
        previous = None
        for index, group in enumerate(ranked, 1):
            # Use millisecond resolution to avoid division by zero on very fast calls.
            elapsed = max(0.001, round(group['average_seconds'], 3))
            if elapsed != previous:
                rank = index
                previous = elapsed
            if index == 1:
                fastest = elapsed
            group.update(rank=rank, score=round(100 * fastest / elapsed, 2))
        return ranked

    def snapshot(self):
        now = time.monotonic()
        def public(row):
            item = {key: value for key, value in row.items() if not key.startswith('_')}
            if row['status'] in {'queued', 'preparing', 'running'}:
                item['elapsed_seconds'] = max(0, now-row.get('_model_clock', row.get('_started_clock', row['_queued_clock'])))
                item['queue_wait_seconds'] = max(0, row.get('_started_clock', now)-row['_queued_clock'])
            else:
                item['elapsed_seconds'] = row['duration_seconds']
            return item
        with self.lock:
            rows = [public(row) for row in self.current.values()]
            return {'ok': True, 'requests': rows, 'priorities': self._priorities(), 'recent': [public(row) for row in reversed(self.recent)],
                'features': [{'id': key, 'name': name, 'description': description,
                    'active': sum(row['feature']==key and row['status']!='queued' for row in rows),
                    'queued': sum(row['feature']==key and row['status']=='queued' for row in rows)}
                    for key, (name, description) in FEATURES.items()]}
