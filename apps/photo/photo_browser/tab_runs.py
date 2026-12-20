"""Small, persistent execution summaries independent of full job retention."""
from threading import Lock

from flask import g, jsonify, request

from library import atomic_json, now, read_json, uid


JOBS = {
    'scan': ('sources', '소스 스캔'), 'merge': ('sources', '병합'),
    'merge_preview': ('sources', '병합 미리보기'), 'source_folder_sync': ('sources', '폴더 동기화'),
    'source_rename': ('sources', '소스 ID 변경'), 'source_update': ('sources', '소스 분류 변경'),
    'source_path_check': ('source-health', '경로 점검'), 'source_path_find': ('source-health', '경로 검색'),
    'source_path_repair': ('source-health', '경로 복구'), 'source_cleanup': ('duplicate-sources', '소스 정리'),
    'source_compare': ('source-comparison', '소스 비교'),
    'duplicate_db_preview': ('source-comparison', 'DB 정리 미리보기'),
    'duplicate_db_cleanup': ('source-comparison', 'DB 정리'), 'duplicate_db_undo': ('source-comparison', 'DB 정리 취소'),
    'category_merge_preview': ('category-merge', '통합 미리보기'), 'category_merge': ('category-merge', '분류 통합'),
    'category_merge_undo': ('category-merge', '통합 취소'), 'location_scan': ('nominatim', '위치 태그 검사'),
    'similar_scan': ('similar', '유사 사진 검사'), 'similar_remove': ('similar', '원본 선택 삭제'),
    'similar_restore': ('similar', '원본 복원'), 'duplicate_trash': ('duplicates', '중복 항목 삭제'),
    'duplicate_restore': ('duplicates', '중복 항목 복원'),
    'download': ('library', '다운로드 준비'), 'verify': ('library', '파일 검증'),
}
# Record user operations, never recurring status/thumbnail requests.
REQUESTS = {
    'GET /api/library': ('library', '검색'), 'PATCH /api/library': ('library', '분류 편집'),
    'GET /api/duplicates': ('duplicates', '중복 파일 조회'),
    'GET /api/duplicate-sources': ('duplicate-sources', '중복 소스 검색'),
    'POST /api/similar/remove': ('similar', '원본 삭제'),
    'GET /api/directory-tree': ('directory-tree', '폴더 조회'),
    'GET /api/browse': ('folder', '폴더 탐색'), 'POST /api/uploads': ('upload', '파일 업로드'),
    'POST /api/uploads/directory': ('upload', '폴더 만들기'),
    'POST /api/trash': ('library', '휴지통 이동'),
    'POST /api/trash/<trash_id>/restore': ('trash', '복원'),
    'POST /api/trash/<trash_id>/purge': ('trash', '영구 삭제'),
    'GET /guide/<path:document>': ('readme', '문서 열기'),
    'PUT /api/config': ('sources', '설정 저장'),
    'POST /api/sources/register-directory': ('sources', '소스 등록'),
    'GET /api/trash': ('trash', '휴지통 조회'),
}


def panel_for(panel):
    if panel == 'library' and (request.args.get('managed_only') == '1' or
                               request.headers.get('X-Photo-Tab') == 'managed'):
        return 'managed'
    return panel


def register_tab_runs(app, db, jobs):
    path = db / 'tab-runs.json'
    lock = Lock()
    try:
        history = read_json(path, {})
        if not isinstance(history, dict) or any(
                not isinstance(rows, list) or len(rows) > 5 or
                any(not isinstance(r, dict) or not all(isinstance(r.get(k), str)
                    for k in ('id', 'label', 'started_at', 'status')) for r in rows)
                for rows in history.values()):
            raise ValueError('잘못된 실행 기록')
    except (ValueError, OSError):
        app.logger.warning('탭 실행 기록을 읽지 못했습니다.')
        history = {}

    def persist():
        try:
            atomic_json(path, history)
        except OSError:
            app.logger.warning('탭 실행 기록 저장 실패', exc_info=True)

    def record(panel, label, run, save=True):
        with lock:
            item = dict(id=run['job_id'], label=label, status=run['status'],
                        started_at=run.get('started_at') or run['created_at'],
                        finished_at=run.get('finished_at'))
            rows = [r for r in history.get(panel, []) if r['id'] != item['id']]
            rows.append(item)
            history[panel] = sorted(rows, key=lambda r: r['started_at'], reverse=True)[:5]
            if save:
                persist()

    def job_record(job, save=True):
        panel, label = JOBS.get(job.get('kind'), JOBS['verify'])
        if job.get('source_id'):
            label += ' · ' + job['source_id']
        record(job.get('tab') or panel, label, job, save)

    for rows in history.values():
        for item in rows:
            if item['status'] in ('queued', 'running', 'stopping'):
                item['status'] = 'interrupted'
    for job in jobs.values():
        if job.get('kind') in JOBS:
            job_record(job, False)

    @app.before_request
    def start_tab_run():
        if request.url_rule is None or request.headers.get('X-Photo-Tab') == 'background':
            return
        info = REQUESTS.get(request.method + ' ' + request.url_rule.rule)
        if request.path == '/api/library-summary' and request.headers.get('X-Photo-Tab') == 'library-summary':
            info = ('library-summary', 'DB 현황 조회')
        if request.path == '/api/nominatim/statistics' and request.args.get('refresh') == '1':
            info = ('nominatim', '태그 통계 다시 집계')
        if not info:
            return
        panel, label = info
        run = dict(job_id=uid(), created_at=now(), status='running')
        g.tab_run = panel_for(panel), label, run
        record(*g.tab_run, save=False)

    @app.after_request
    def end_tab_run(response):
        if hasattr(g, 'tab_run'):
            run = g.tab_run[2]
            run.update(finished_at=now(), status='failed' if response.status_code >= 400 else 'completed')
            record(*g.tab_run)
        return response

    @app.get('/api/tab-runs')
    def tab_runs():
        with lock:
            return jsonify(history)

    return job_record
