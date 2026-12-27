"""Admin-only history of model attempts, independent of conversation context."""
import json
import logging
import os
import sqlite3
import time
from contextlib import closing
from service_activity import clean, user_prompt

LIMIT = 10000
PAGE = 25
SOURCES = {'web':'웹 프롬프트', 'telegram':'텔레그램', 'api':'외부 API',
           'proxy':'Ollama 프록시', 'compare':'모델 비교', 'document_summary':'문서 요약',
           'document_extract':'문서 추출', 'image_ocr':'이미지 OCR', 'memory_summary':'기억 요약',
           'gcp':'GCP', 'bedrock':'Bedrock', 'pdf_summary':'PDF 분할·통합'}


def connect(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS calls (
        id INTEGER PRIMARY KEY AUTOINCREMENT, saved REAL, source TEXT, feature TEXT,
        target TEXT, model TEXT, prompt TEXT, response TEXT, error TEXT)""")
    return db


def record(path, target, payload, client, result, error=None, source=None):
    try:
        feature = getattr(payload, 'activity_feature', '')
        if not source:
            if client.startswith('telegram:'):
                source = 'telegram'
            elif feature in ('document_summary','document_extract','compare'):
                source = feature
            elif client in ('web-ui','web-ui-ocr','web-ui-gcp-test','memory-ui'):
                source = {'web-ui':'web','web-ui-ocr':'image_ocr','web-ui-gcp-test':'gcp','memory-ui':'memory_summary'}[client]
            else:
                source = 'api'
        if target.api_type in ('google_ai_studio','bedrock'):
            feature = 'gcp' if target.api_type == 'google_ai_studio' else 'bedrock'
        result = result or {}
        def redact(value):
            text = clean(value, target.password)
            for key in ('password','api_password','api_key'):
                secret = payload.get(key)
                if isinstance(secret, str) and secret:
                    text = text.replace(secret, '[redacted]')
            return text
        values = (time.time(), source, feature, redact(target.name),
                  redact(result.get('model') or payload.get('model') or target.model),
                  redact(user_prompt(payload)), redact(result.get('response')), redact(error))
        with closing(connect(path)) as db, db:
            db.execute('INSERT INTO calls VALUES(NULL,?,?,?,?,?,?,?,?)', values)
            db.execute('DELETE FROM calls WHERE id <= (SELECT MAX(id) FROM calls)-?', (LIMIT,))
    except Exception:
        logging.exception('LLM 호출 기록 저장 실패')


def page(path, source, number):
    if source and source not in SOURCES:
        raise ValueError('알 수 없는 호출 경로입니다.')
    where = ' WHERE source=? OR feature=?' if source else ''
    args = (source,source) if source else ()
    with closing(connect(path)) as db:
        db.execute('BEGIN')
        count = db.execute('SELECT COUNT(*) FROM calls'+where,args).fetchone()[0]
        pages = max(1,(count+PAGE-1)//PAGE)
        number = min(max(1,number),pages)
        rows = db.execute('SELECT * FROM calls'+where+' ORDER BY id DESC LIMIT ? OFFSET ?',
                          (*args,PAGE,(number-1)*PAGE))
        items = [dict(row, route=' · '.join(dict.fromkeys(SOURCES[k] for k in
                 (row['source'],row['feature']) if k in SOURCES))) for row in rows]
    return dict(ok=True, page=number, total_pages=pages, total_count=count, page_size=PAGE, items=items)


def proxy(path, target, endpoint, body, reply, error=None):
    if endpoint.split('?')[0].rstrip('/') not in ('/api/chat','/api/generate','/v1/chat/completions','/v1/completions') or not body:
        return
    try:
        payload = json.loads(body)
        chunks = []
        for line in reply.splitlines():
            line = line.removeprefix(b'data:').strip()
            if not line or line == b'[DONE]':
                continue
            data = json.loads(line)
            choice = (data.get('choices') or [{}])[0]
            error = data.get('error') or error
            chunks.append(data.get('response') or data.get('message',{}).get('content') or
                          (choice.get('delta') or choice.get('message') or {}).get('content') or choice.get('text') or '')
        record(path,target,payload,'',{'response':''.join(chunks)},error,'proxy')
    except Exception:
        logging.warning('프록시 호출 기록 해석 실패')
