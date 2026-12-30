"""Library HTTP API and single-worker background jobs."""
import json
import os
import shutil
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

from flask import abort, has_request_context, jsonify, request, send_file

from library import Library, atomic_json, component, item_location_tags, now, read_json, uid


def register_library(app, boundary, db):
    library = Library(db, boundary)
    from downloads import DownloadStore, download_name
    downloads = DownloadStore(library)
    app.extensions['photo_downloads'] = downloads
    app.extensions['photo_library'] = library
    from storage_usage import StorageUsage
    storage_usage = StorageUsage(library.db, library.boundary)
    app.extensions['storage_usage'] = storage_usage
    from source_health import SourceHealth
    import sys
    source_health = SourceHealth(library, stream=sys.stderr)
    app.extensions['source_health'] = source_health
    from directory_tree import register_tree
    register_tree(app, library)
    from source_folders import SourceFolders
    source_folders = SourceFolders(library)
    from merge_review import MergeReview
    review = MergeReview(library)
    from access_control import register_access
    register_access(app, library.db)
    from retention import register_retention
    register_retention(app, library)
    from server_restart import ServerRestart
    restart = ServerRestart()
    app.extensions['server_restart'] = restart

    @app.before_request
    def restart_write_guard():
        if (restart.pending or restart.stopping) and request.method not in {'GET', 'HEAD', 'OPTIONS'} and request.path != '/api/server-restart':
            abort(503, description='서버 재시작 또는 종료 중에는 새 변경 작업을 시작할 수 없습니다.')
    from category_merge import CategoryMerger
    categories = CategoryMerger(library)
    app.extensions['category_merger'] = categories
    from analysis_skills import register_analysis
    register_analysis(app, library)
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='photo-library')
    jobs, guard = {}, threading.Lock()
    controls = {}
    def maintenance_jobs():
        # Called repeatedly by the local shutdown monitor. Cooperative jobs save
        # their checkpoints; jobs without a stop hook are allowed to finish.
        with guard:
            active = [job for job in jobs.values() if job['status'] in {'queued', 'running', 'stopping'}]
            for job in active:
                event = controls.get(job['job_id'])
                if event:
                    event.set()
            return len(active)
    app.extensions['photo_jobs_maintenance'] = maintenance_jobs
    from workflow import WorkflowStatus
    workflow = WorkflowStatus(library)
    app.extensions['photo_workflow'] = workflow
    from library_summary import LibrarySummary
    summary = LibrarySummary(library)
    app.extensions['photo_library_summary'] = summary
    from source_comparison import SourceComparison
    source_comparisons = SourceComparison(library)
    from duplicate_cleanup import DuplicateCleanup
    duplicate_cleanups = DuplicateCleanup(library)
    legacy_similar_jobs = set()
    for path in (library.db / 'jobs').glob('*.json'):
        try:
            previous = read_json(path)
            if (not isinstance(previous, dict) or not isinstance(previous.get('job_id'), str)
                    or not isinstance(previous.get('status'), str)
                    or not isinstance(previous.get('created_at'), str)):
                raise ValueError('작업 기록의 필수 필드가 올바르지 않습니다.')
        except (json.JSONDecodeError, UnicodeError, ValueError) as exc:
            # Preserve corrupt history verbatim; never infer a successful result
            # or change the media database from an incomplete job report.
            backup = path.parent / 'corrupt' / (path.name + '.' + uid() + '.bak')
            backup.parent.mkdir(parents=True, exist_ok=True)
            os.replace(path, backup)
            previous = {'job_id': path.stem, 'status': 'failed', 'kind': 'recovery',
                        'created_at': now(), 'finished_at': now(),
                        'error': f'손상된 작업 기록을 보존하고 건너뛰었습니다: {backup}. 오류: {exc}',
                        'warning': '이 기록만으로 이전 작업의 완료 여부를 판단할 수 없습니다. 사진·스캔·병합 상태를 확인하세요.'}
            atomic_json(path, previous)
            app.logger.warning(previous['error'])
        if previous['status'] in {'queued', 'running', 'stopping'}:
            if previous.get('kind') == 'similar_scan' and previous['status'] in {'queued', 'running'}:
                legacy_similar_jobs.add(previous['job_id'])
            previous['status'] = 'interrupted'
            previous['warning'] = '서버가 재시작되었습니다. 이어하기 버튼으로 재개하세요.'
            # The owned server claims resumable jobs after acquiring its lock.
            if not previous.get('similar_resume'):
                atomic_json(path, previous)
        jobs[previous['job_id']] = previous
    from itertools import count
    from tab_runs import JOBS, panel_for, register_tab_runs, scan_timing
    # Keep new jobs ordered across restarts, even after a server-clock rollback.
    sequence = count(max((j['sequence'] for j in jobs.values() if type(j.get('sequence')) is int), default=0) + 1)
    scan_starts = {}
    record_tab_job = register_tab_runs(app, library.db, jobs, guard, scan_starts)
    tickets = {}

    @app.after_request
    def no_api_cache(response):
        if request.path.startswith('/api/') and not request.path.endswith('/file'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    def body():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            abort(400, description='JSON 객체를 보내세요.')
        return data

    def ids(data):
        values = data.get('ids', [])
        if not isinstance(values, list) or len(values) > 10000 or any(not isinstance(v, str) for v in values):
            raise ValueError('올바른 미디어 ID 목록을 지정하세요.')
        return values

    tracked_jobs = {'source_folder_sync', 'scan', 'merge', 'merge_preview', 'category_merge',
                    'category_merge_preview', 'category_merge_undo', 'location_scan', 'source_compare',
                    'similar_scan', 'similar_remove', 'similar_restore', 'similar_cleanup', 'managed_duplicate_scan', 'merge_review'}
    progress_jobs = tracked_jobs | {'download', 'duplicate_trash', 'duplicate_restore'}

    def launch(function, kind='verify', source_id=None, job_id=None, *, similar_resume=None, archive_scope=None):
        job_id = job_id or uid()
        stop = threading.Event()
        with guard:
            if restart.pending or restart.stopping:
                raise ValueError('서버 재시작 또는 종료 중입니다. 새 작업을 시작할 수 없습니다.')
            active = [j for j in jobs.values() if j['status'] in {'queued', 'running', 'stopping'}]
            exclusive = {'source_path_repair', 'source_folder_sync', 'source_rename', 'source_update', 'source_cleanup', 'category_merge', 'category_merge_preview', 'category_merge_undo', 'location_scan', 'duplicate_db_preview', 'duplicate_db_cleanup', 'duplicate_db_undo', 'similar_scan'}
            exclusive.update({'merge_review', 'duplicate_trash', 'duplicate_restore', 'similar_remove', 'similar_restore',
                              'similar_cleanup', 'managed_duplicate_scan'})
            if (kind in exclusive and active) or any(j.get('kind') in exclusive for j in active):
                raise ValueError('실행 중인 작업이 있습니다. 작업이 완료되거나 중지된 뒤 다시 시도하세요.')
            if kind == 'merge' and any(j.get('kind') == 'merge' and j['status'] in {'queued', 'running', 'stopping'} for j in jobs.values()):
                raise ValueError('이미 병합 작업이 실행 중입니다.')
            if kind == 'scan' and any(j.get('source_id') == source_id and j['status'] in {'queued', 'running', 'stopping'} for j in jobs.values()):
                raise ValueError('이 소스는 이미 스캔 중입니다.')
            jobs[job_id] = {'job_id': job_id, 'sequence': next(sequence), 'status': 'queued', 'kind': kind, 'source_id': source_id, 'created_at': now()}
            jobs[job_id]['tab'] = ('folder' if has_request_context() and request.path == '/api/folder-downloads'
                                   else panel_for(JOBS[kind][0]))
            if archive_scope is not None:
                jobs[job_id]['archive_scope'] = archive_scope
            if similar_resume is not None:
                jobs[job_id]['similar_resume'] = similar_resume
            controls[job_id] = stop
            atomic_json(library.db / 'jobs' / (job_id + '.json'), jobs[job_id])
        def run():
            last_saved = 0
            def progress(state):
                nonlocal last_saved
                summary = {key: value for key, value in state.items() if key not in {'source', 'errors'}}
                summary['error_count'] = len(state.get('errors', []))
                with guard:
                    jobs[job_id]['progress'] = summary
                    if time.monotonic() - last_saved > 1:
                        atomic_json(library.db / 'jobs' / (job_id + '.json'), jobs[job_id])
                        last_saved = time.monotonic()
            with guard:
                jobs[job_id]['status'] = 'stopping' if stop.is_set() else 'running'
                jobs[job_id]['started_at'] = now()
                if kind == 'similar_scan':
                    scan_starts[job_id] = time.monotonic_ns()
                record_tab_job(jobs[job_id])
                atomic_json(library.db / 'jobs' / (job_id + '.json'), jobs[job_id])
                from job_archive import latest_archived_job
                prior = latest_archived_job(jobs.values(), kind, source_id, archive_scope)
            if prior:
                # Streaming a large archive must not block status requests.
                from job_archive import prepare_job
                try:
                    active = prepare_job(library.db, prior)
                    if active:
                        with guard:
                            jobs[job_id]['previous_archive'] = str(active)
                            if str(active) != prior['archive']['path'] and jobs.get(prior['job_id']) is prior:
                                updated = {**prior, 'archive': {**prior['archive'], 'path': str(active)}}
                                atomic_json(library.db / 'jobs' / (component(prior['job_id']) + '.json'), updated)
                                jobs[prior['job_id']] = updated
                except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
                    with guard:
                        jobs[job_id]['archive_warning'] = f'이전 작업 TXT 변환 보류 · {exc}'
            from runtime_log import Activity
            activity = Activity(library.db, 'job', kind, job_id)
            try:
                result = function(progress, stop.is_set) if kind in progress_jobs else function()
                if kind == 'merge' and result.get('unchanged_merge'):
                    result = {**result, 'operations': []}
                status = result.get('status', 'completed') if kind in tracked_jobs else 'completed'
                update = {'status': status, 'result': result}
            except Exception as exc:
                update = {'status': 'failed', 'error': str(exc)}
            activity.code = 0 if update['status'] == 'completed' else 1
            activity.finish(update['status'])
            with guard:
                if update['status'] in {'completed', 'failed'}:
                    jobs[job_id].pop('similar_resume', None)
                jobs[job_id].update(update, finished_at=now())
                if kind == 'similar_scan':
                    jobs[job_id].update(scan_timing(jobs[job_id], scan_starts))
                    scan_starts.pop(job_id, None)
                record_tab_job(jobs[job_id])
                job_path = library.db / 'jobs' / (job_id + '.json')
                atomic_json(job_path, jobs[job_id])
                controls.pop(job_id, None)
                if kind in {'scan', 'merge', 'merge_preview', 'source_folder_sync', 'similar_scan'}:
                    from run_versions import trim_jobs
                    trim_jobs(library.db, jobs, jobs[job_id])
        executor.submit(run)
        return jsonify(job_id=job_id), 202

    from managed_duplicates import register_managed_duplicates
    register_managed_duplicates(app, library, body, launch)
    from similar_photos import register_similar
    recover_similar = register_similar(app, library, launch, body)

    def resume_similar_after_restart():
        job = max((job for job in jobs.values() if job.get('kind') == 'similar_scan'),
                  key=lambda job: (job.get('sequence') if type(job.get('sequence')) is int else 0,
                                   job['created_at']), default=None)
        if not job or job['status'] not in {'interrupted', 'stopped'}:
            return
        legacy_running = job['job_id'] in legacy_similar_jobs
        if not job.get('similar_resume') and not legacy_running:
            return
        try:
            recover_similar(job, legacy_running)
        except (ValueError, OSError, KeyError, TypeError, sqlite3.Error) as exc:
            job['warning'] = f'유사 사진 자동 이어서 검사 보류 · {exc}'
            atomic_json(library.db / 'jobs' / (job['job_id'] + '.json'), job)
            app.logger.warning(job['warning'])

    def finish_similar_for_restart():
        with guard:
            active = [controls[job['job_id']] for job in jobs.values()
                      if job.get('similar_resume') and job['job_id'] in controls]
            for stop in active:
                stop.set()
        if active:
            executor.shutdown(wait=True)

    app.extensions['resume_similar_after_restart'] = resume_similar_after_restart
    app.extensions['finish_similar_for_restart'] = finish_similar_for_restart

    @app.post('/api/nominatim/scan-missing')
    def scan_missing_location_tags():
        from location_rescan import scan_missing_places
        from nominatim_docker import _healthy
        from place_lookup import PlaceLookup
        endpoint = PlaceLookup(library.db, os.environ.get('PHOTO_BROWSER_REVERSE_GEOCODER_URL', '')).endpoint
        if not endpoint or not _healthy(endpoint.replace('/reverse', '/status?format=json')):
            return jsonify(error='Nominatim이 준비되지 않았습니다. 준비 완료 후 다시 시도하세요.'), 409
        return launch(lambda progress, stopped: scan_missing_places(library, progress, stopped), 'location_scan')

    @app.get('/api/category-merges/categories')
    def category_choices():
        from collections import Counter
        counts = Counter(item['classification']['category_id'] for item in library.items() if item['lifecycle']['status'] == 'active')
        return jsonify(items=[{'category': key, 'count': value} for key, value in sorted(counts.items())], groups=categories.choices())

    @app.get('/api/category-merges')
    def category_records():
        return jsonify(items=[{**{k: v for k, v in record.items() if k not in {'rows', 'moves', 'created_files'}},
                               'file_count': len(record['rows']), 'archived_files': sum(m.get('moved', False) for m in record['moves'])}
                              for record in categories.records()])

    @app.get('/api/category-merges/<operation_id>')
    def category_record(operation_id):
        return jsonify(categories.load(operation_id))

    @app.post('/api/category-merges/preview')
    def category_preview():
        data = body()
        return launch(lambda progress, stopped: categories.preview(data.get('categories'), data.get('target_category'), progress,
                                                                  selections=data.get('selections')), 'category_merge_preview')

    @app.post('/api/category-merges/<operation_id>/run')
    def category_run(operation_id):
        categories.load(operation_id)
        return launch(lambda progress, stopped: categories.execute(operation_id, progress, stopped), 'category_merge')

    @app.post('/api/category-merges/<operation_id>/undo')
    def category_undo(operation_id):
        categories.load(operation_id)
        return launch(lambda progress, stopped: categories.undo(operation_id, progress), 'category_merge_undo')

    @app.errorhandler(ValueError)
    @app.errorhandler(KeyError)
    @app.errorhandler(TypeError)
    def invalid(exc):
        return jsonify(error=str(exc)), 400

    @app.errorhandler(OSError)
    def storage_error(exc):
        return jsonify(error='파일 작업 실패: ' + str(exc)), 409

    @app.get('/api/pair-history')
    def pair_history():
        return jsonify(library.pair_history())

    @app.get('/api/config')
    def get_config():
        return jsonify(library.config())

    @app.get('/api/source-path-health')
    def source_path_summary():
        return jsonify(source_health.summary())

    @app.get('/api/storage-usage')
    def storage_overview():
        return jsonify(**storage_usage.snapshot(force=request.args.get('refresh') == '1'),
                       photo_capacity=storage_usage.capacity())

    @app.get('/api/photo-profile')
    def download_photo_profile():
        from photo_capacity import load_profile
        profile = load_profile(library.db)
        if not profile:
            abort(404, description='저장된 사진 크기 통계가 없습니다.')
        response = jsonify(profile)
        response.headers['Content-Disposition'] = 'attachment; filename="photo-profile.json"'
        return response

    @app.post('/api/photo-profile')
    def upload_photo_profile():
        from photo_capacity import normalize, profile_path
        from source_health import audit_lock
        if request.content_length is None or request.content_length > 16384:
            abort(413)
        profile = normalize(body())
        # Serialize imports with the storage worker's read/compare/write of this profile.
        with audit_lock(library.db, blocking=True):
            atomic_json(profile_path(library.db), profile)
        return jsonify(photo_capacity=storage_usage.capacity())

    @app.get('/api/source-path-health/issues')
    def source_path_issues():
        return jsonify(source_health.page(request.args.get('view', 'open'), int(request.args.get('offset', 0))))

    @app.post('/api/source-path-health/check')
    def check_source_paths():
        return launch(lambda: source_health.check(), 'source_path_check')

    @app.post('/api/source-path-health/find')
    def find_original_path():
        issue_id = body().get('issue_id')
        source_health.issue(issue_id)
        return launch(lambda: source_health.find(issue_id), 'source_path_find')

    @app.post('/api/source-path-health/repair')
    def repair_original_path():
        data = body()
        source_health.issue(data.get('issue_id'))
        return launch(lambda: source_health.repair(data.get('issue_id'), data.get('path')), 'source_path_repair')

    @app.get('/api/library/<media_id>/sources')
    def original_locations(media_id):
        return jsonify(source_health.origins(media_id))

    @app.put('/api/config')
    def set_config():
        data = body()
        with guard:
            if any(job['status'] in {'queued', 'running', 'stopping'} for job in jobs.values()):
                raise ValueError('실행 중인 작업을 완료하거나 중지한 뒤 소스·관리 설정을 저장하세요.')
            library.save_config(data)
        return jsonify(library.config())

    @app.post('/api/sources/check')
    def check_source():
        data = body()
        key = library.source_key(data)
        existing = next((s for s in library.config()['sources'] if library.source_key(s) == key), None)
        return jsonify(existing=existing)

    @app.post('/api/sources/register-directory')
    def register_directory():
        path = body().get('path')
        if not isinstance(path, str) or not path.strip():
            raise ValueError('소스로 추가할 디렉토리 경로를 입력하세요.')
        from startup_sources import register_directories
        with guard:
            if any(job['status'] in {'queued', 'running', 'stopping'} for job in jobs.values()):
                raise ValueError('실행 중인 작업을 완료하거나 중지한 뒤 새 소스 디렉토리를 적용하세요.')
            report = register_directories(library, [path.strip()])[0]
        return jsonify(source=report['source'], added=report['added']), 201 if report['added'] else 200

    @app.post('/api/sources/apply-classification')
    def apply_source_classification():
        source_id = component(body()['source_id'])
        return launch(lambda: library.apply_source_classification(source_id), 'source_update', source_id)

    @app.get('/api/source-folders')
    def source_folder_settings():
        config = library.config()
        return jsonify(items=[{**entry, 'sources': [source for source in config['sources']
                         if source.get('protocol', 'file') == 'file' and
                         Path(source['root']).parent == Path(entry['root'])]}
                              for entry in config.get('source_folder_roots', [])])

    @app.post('/api/source-folders')
    def register_source_folders():
        data = body()
        with guard:
            if any(job['status'] in {'queued', 'running', 'stopping'} for job in jobs.values()):
                raise ValueError('실행 중인 작업을 완료하거나 중지한 뒤 기준 디렉토리를 저장하세요.')
            result = source_folders.register(data.get('root'), data.get('category', 'family'), data.get('owner_id', 'default'))
        return jsonify(result)

    @app.post('/api/source-folders/sync')
    def sync_source_folders():
        path = str(source_folders.directory(body().get('root')))
        def sync(progress, stopped):
            result = source_folders.sync(path, progress, stopped)
            return review.after_merge(result, progress, stopped, folders=True)
        return launch(sync, 'source_folder_sync')

    @app.post('/api/sources/rename')
    def rename_source():
        data = body()
        if data.get('background'):
            old, new = component(data['old_id']), component(data['new_id'])
            return launch(lambda: library.rename_source(old, new), 'source_rename', old)
        with guard:
            if any(j['status'] in {'queued', 'running', 'stopping'} for j in jobs.values()):
                raise ValueError('실행 중인 작업을 중지한 뒤 소스 ID를 변경하세요.')
            result = library.rename_source(data['old_id'], data['new_id'])
        return jsonify(result)

    def job_with_clock(job):
        value = {**job, 'server_time': now()}
        if job.get('kind') == 'similar_scan':
            value.update(scan_timing(job, scan_starts))
        if job.get('kind') == 'merge':
            detail = job.get('result') or job.get('progress') or {}
            if detail.get('merge_started_at'):
                value['merge_started_at'] = detail['merge_started_at']
            else:
                merge_id = detail.get('merge_id')
                stamps = [j.get('started_at') or j['created_at'] for j in jobs.values()
                          if merge_id and ((j.get('result') or j.get('progress') or {}).get('merge_id') == merge_id)]
                value['merge_started_at'] = min(stamps) if stamps else job.get('started_at') or job['created_at']
        return value

    @app.get('/api/scans/<scan_id>/duplicates')
    def scan_duplicate_matches(scan_id):
        from scan_duplicates import duplicate_page
        try:
            offset = int(request.args.get('offset', '0'))
            if offset < 0:
                raise ValueError
        except ValueError:
            return jsonify(error='페이지 위치가 올바르지 않습니다.'), 400
        try:
            return jsonify(duplicate_page(library, scan_id, offset))
        except FileNotFoundError:
            abort(404, description='스캔 결과가 없습니다.')

    @app.get('/api/jobs/<job_id>')
    def job_status(job_id):
        with guard:
            job = jobs.get(job_id)
            if not job:
                abort(404, description='작업이 없습니다.')
            return jsonify(job_with_clock(job))

    @app.post('/api/jobs/<job_id>/archive')
    def save_job_archive(job_id):
        from job_archive import archive_job
        with guard:
            job = jobs.get(job_id)
            if not job:
                abort(404, description='작업이 없습니다.')
            archive = archive_job(library.db, job_with_clock(job))
            updated = {**job, 'archive': archive}
            atomic_json(library.db / 'jobs' / (component(job_id) + '.json'), updated)
            jobs[job_id] = updated
        return jsonify(archive)

    @app.get('/api/jobs')
    def job_list():
        with guard:
            from run_versions import job_order
            ordered = sorted(jobs.values(), key=job_order, reverse=True)
            limit = min(100, max(1, int(request.args.get('limit', 30))))
            offset = max(0, int(request.args.get('offset', 0)))
            return jsonify(items=[job_with_clock(j) for j in ordered[offset:offset + limit]], total=len(ordered), offset=offset, limit=limit)

    @app.post('/api/jobs/<job_id>/stop')
    def stop_scan(job_id):
        with guard:
            job = jobs.get(job_id)
            if not job or job.get('kind') not in {'source_folder_sync', 'scan', 'merge', 'merge_review', 'category_merge', 'location_scan', 'similar_scan', 'similar_remove', 'similar_restore', 'similar_cleanup'}:
                raise ValueError('중지할 스캔 또는 병합 작업이 없습니다.')
            if job['status'] in {'queued', 'running', 'stopping'}:
                job['status'] = 'stopping'
                if job['kind'] == 'similar_scan':
                    job.pop('similar_resume', None)
                    atomic_json(library.db / 'jobs' / (job_id + '.json'), job)
                controls[job_id].set()
            return jsonify(job_with_clock(job))

    @app.get('/api/library-summary')
    def library_summary():
        return jsonify(summary.snapshot(refresh=request.args.get('refresh') == '1'))

    @app.get('/api/server-lifecycle')
    def server_lifecycle():
        return jsonify(restart.state())

    @app.post('/api/server-restart')
    def restart_server():
        with guard:
            if any(job['status'] in {'queued', 'running', 'stopping'}
                   and not (job['kind'] == 'similar_scan' and job.get('similar_resume'))
                   for job in jobs.values()):
                abort(409, description='실행 중이거나 대기 중인 작업이 있습니다. 중지하고 저장한 뒤 중지 완료를 확인하거나, 작업 완료 후 재시작하세요.')
            try:
                result = restart.request()
            except ValueError as exc:
                abort(409, description=str(exc))
        return jsonify(result), 202

    @app.post('/api/source-comparisons')
    def compare_sources():
        data = body()
        left, right = source_comparisons.scope(data.get('left')), source_comparisons.scope(data.get('right'))
        if left == right:
            raise ValueError('서로 다른 소스 또는 카테고리를 선택하세요.')
        return launch(lambda progress, stopped: source_comparisons.compare(left, right, progress), 'source_compare')

    @app.get('/api/source-comparisons/options')
    def source_comparison_options():
        return jsonify(source_comparisons.options())

    @app.get('/api/duplicate-db-cleanups')
    def duplicate_db_records():
        return jsonify(items=duplicate_cleanups.records())

    @app.post('/api/duplicate-db-cleanups/preview')
    def duplicate_db_preview():
        data = body()
        remove, keep = duplicate_cleanups.scope(data.get('remove')), duplicate_cleanups.scope(data.get('keep'))
        return launch(lambda: duplicate_cleanups.preview(remove, keep), 'duplicate_db_preview')

    @app.get('/api/duplicate-db-cleanups/<operation_id>')
    def duplicate_db_record(operation_id):
        offset = max(0, int(request.args.get('offset', 0)))
        return jsonify(duplicate_cleanups.page(operation_id, offset, 100))

    @app.post('/api/duplicate-db-cleanups/<operation_id>/run')
    def duplicate_db_run(operation_id):
        duplicate_cleanups.load(operation_id)
        return launch(lambda: duplicate_cleanups.execute(operation_id), 'duplicate_db_cleanup')

    @app.post('/api/duplicate-db-cleanups/<operation_id>/undo')
    def duplicate_db_undo(operation_id):
        duplicate_cleanups.load(operation_id)
        return launch(lambda: duplicate_cleanups.undo(operation_id), 'duplicate_db_undo')

    @app.get('/api/source-comparisons/<comparison_id>')
    def source_comparison_page(comparison_id):
        offset = max(0, int(request.args.get('offset', 0)))
        limit = max(1, min(100, int(request.args.get('limit', 100))))
        return jsonify(source_comparisons.page(comparison_id, request.args.get('status', 'all'), offset, limit))

    @app.get('/api/source-comparisons/<comparison_id>/download')
    def source_comparison_download(comparison_id):
        path = source_comparisons.path(comparison_id)
        if not path.is_file():
            abort(404)
        return send_file(path, as_attachment=True, download_name=f'source-comparison-{comparison_id}.json')

    @app.get('/api/workflow')
    def workflow_status():
        with guard:
            latest = {}
            for job in jobs.values():
                if job.get('kind') not in {'scan', 'merge'}:
                    continue
                key = (job['kind'], job.get('source_id') if job['kind'] == 'scan' else None)
                if key not in latest or latest[key]['created_at'] < job['created_at']:
                    latest[key] = job
            snapshot = [dict(job) for job in latest.values()]
        return jsonify(workflow.snapshot(snapshot, refresh_usage=request.args.get('refresh_usage') == '1'))

    @app.get('/api/scans')
    def scan_states():
        from scan_engine import scan_sessions
        with guard:
            active = {j.get('source_id') for j in jobs.values() if j['status'] in {'queued', 'running', 'stopping'}}
            active.update(j.get('progress', {}).get('folder_source_id') for j in jobs.values()
                          if j.get('kind') == 'source_folder_sync' and j['status'] in {'queued', 'running', 'stopping'})
        sessions = scan_sessions(library)
        for state in sessions:
            if state['status'] == 'running' and state['source_id'] not in active:
                state['status'] = 'interrupted'
        return jsonify(items=sessions)

    @app.post('/api/scan')
    def scan():
        data = body()
        source_id, full = component(data['source_id']), data.get('full') is True
        mode = data.get('mode', 'incremental')
        if mode not in {'incremental', 'resume', 'restart'}:
            raise ValueError('올바른 스캔 모드를 지정하세요.')
        return launch(lambda progress, stopped: library.scan(source_id, full, mode, progress, stopped), 'scan', source_id)

    @app.get('/api/library')
    def list_media():
        items = library.items(request.args)
        state = request.args.get('state', 'active')
        items = [i for i in items if i['lifecycle']['status'] == state]
        if request.args.get('managed_only') == '1':
            root = library.local(library.config()['managed_root'])
            items = [item for item in items if library.managed_location(item, root) is not None]
        if request.args.get('location'):
            items = [i for i in items if request.args['location'] in item_location_tags(i)]
        for argument, key in [('event', 'events'), ('tag', 'tags'), ('person', 'person_ids')]:
            value = request.args.get(argument)
            if value:
                items = [i for i in items if value in i['classification'][key]]
        for argument, key in [('category', 'category_id'), ('owner', 'owner_id')]:
            value = request.args.get(argument)
            if value:
                items = [i for i in items if value == i['classification'][key]]
        if request.args.get('from'):
            items = [i for i in items if i['capture']['date_key'] >= request.args['from']]
        if request.args.get('to'):
            items = [i for i in items if i['capture']['date_key'] <= request.args['to']]
        if request.args.get('type'):
            items = [i for i in items if i['media_type'] == request.args['type']]
        query = request.args.get('q', '').casefold()
        if query:
            items = [i for i in items if query in (i['name'] + ' ' + ' '.join(
                i['classification']['events'] + i['classification']['tags'] +
                i['classification']['person_ids'] + item_location_tags(i))).casefold()]
        def chronology(item):
            capture = item['capture']
            value = capture.get('captured_at') or capture.get('filesystem_modified_at')
            try:
                stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=timezone.utc)
                timestamp = stamp.timestamp()
            except (ValueError, TypeError, AttributeError):
                timestamp = 0
            return capture['date_key'], timestamp, item['media_id']
        items.sort(key=chronology, reverse=True)
        window = None
        anchor = request.args.get('date')
        default_offset = 0
        if anchor:
            try:
                if date.fromisoformat(anchor).isoformat() != anchor:
                    raise ValueError
            except ValueError:
                abort(400, description='기준 날짜는 YYYY-MM-DD 형식이어야 합니다.')
            half = app.config['PHOTO_BROWSER_LIMIT'] // 2
            dated = [i for i in items if i['capture']['date_key'] != 'unknown']
            after = [i for i in dated if i['capture']['date_key'] > anchor]
            same = [i for i in dated if i['capture']['date_key'] == anchor]
            before = [i for i in dated if i['capture']['date_key'] < anchor]
            selected_after = after[-half:] if half else []
            selected_before = before[:half]
            items = selected_after + same + selected_before
            default_offset = len(selected_after) if same or selected_before else max(0, len(items) - 100)
            window = dict(date=anchor, per_side=half, before=len(selected_before),
                          on_date=len(same), after=len(selected_after),
                          before_total=len(before), after_total=len(after))
        offset = max(0, int(request.args.get('offset', default_offset)))
        limit = min(100, max(1, int(request.args.get('limit', 100))))
        return jsonify(total=len(items), items=items[offset:offset + limit], offset=offset, window=window)

    @app.get('/api/facets')
    def facets():
        return jsonify(library.facets())

    @app.get('/api/library/<media_id>')
    def get_media(media_id):
        item = library.item(media_id)
        if not item:
            abort(404, description='미디어가 없습니다.')
        return jsonify(item)

    @app.patch('/api/library')
    def edit():
        data = body()
        library.edit(ids(data), data['changes'])
        return jsonify(ok=True)

    @app.post('/api/merge')
    def merge():
        data = body()
        values = ids(data) if 'ids' in data else None
        preview = data.get('preview', True)
        if not isinstance(preview, bool):
            raise ValueError('preview는 boolean이어야 합니다.')
        source_id = data.get('source_id')
        if source_id is not None:
            source_id = component(source_id)
        if preview:
            return launch(lambda progress, stopped: library.merge(values, True, progress=progress, source_id=source_id), 'merge_preview', source_id)
        resume = data.get('resume')
        if resume is not None:
            component(resume)
            previous = read_json(library.db / 'merges' / (resume + '.json'))
            if not previous:
                raise ValueError('이어갈 병합 작업이 없습니다.')
            saved_source = previous.get('scope_source_id')
            if source_id is not None and source_id != saved_source:
                raise ValueError('이어하기는 기존 병합의 소스 범위를 변경할 수 없습니다.')
            source_id = saved_source
        def run_merge(progress, stopped):
            result = library.merge(values, False, progress, stopped, resume, source_id=source_id)
            return review.after_merge(result, progress, stopped)
        return launch(run_merge, 'merge', source_id)

    @app.get('/api/merge-review')
    def merge_review():
        return jsonify(review.page(request.args.get('view', 'groups'), int(request.args.get('offset', 0))))

    @app.post('/api/merge-review/<token>')
    def decide_merge_review(token):
        data = body()
        action, paths = data.get('action'), data.get('paths', [])
        if (action not in ('exclude', 'trash') or not isinstance(paths, list)
                or any(not isinstance(p, str) or not p for p in paths)
                or len(set(paths)) != len(paths)
                or (action == 'trash' and (not paths or data.get('confirm_trash') is not True))
                or (action == 'exclude' and paths)):
            raise ValueError('삭제할 관리 경로와 명시적 확인 또는 전체 삭제 제외를 선택하세요.')
        return launch(lambda progress, stopped: review.decide(token, action, paths, progress, stopped), 'merge_review')

    @app.get('/api/merge-reports')
    def merge_reports():
        from merge_history import list_reports
        values = list_reports(library)
        offset = max(0, int(request.args.get('offset', 0)))
        limit = max(1, min(100, int(request.args.get('limit', 20))))
        return jsonify(items=values[offset:offset + limit], total=len(values))

    @app.get('/api/merge-reports/<report_id>/<format>')
    def merge_report_file(report_id, format):
        types = {'json': 'application/json', 'html': 'text/html', 'txt': 'text/plain'}
        if format not in types:
            abort(404, description='지원하지 않는 보고서 형식입니다.')
        directory = library.db / 'reports' / 'merges'
        path = directory / (component(report_id) + '.' + format)
        if path.is_symlink() or not path.resolve().is_relative_to(directory.resolve()) or not path.is_file():
            abort(404, description='보고서가 없습니다.')
        if format == 'txt':
            from txt_versions import current_txt
            path = current_txt(path)
        response = send_file(path, as_attachment=request.args.get('download') == '1', download_name=path.name,
                             mimetype=types[format])
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.post('/api/verify')
    def verify():
        data = body()
        values, full = ids(data), data.get('full') is True
        return launch(lambda: library.verify(values, full))

    @app.get('/api/duplicates')
    def duplicates():
        result = library.duplicates()
        if request.args.get('paths') == '1':
            needed = {mid for group in result['exact'] for mid in group['members']}
            paths = {}
            for chunk in read_json(library.db / 'index.json', {}).get('chunks', []):
                if not needed or ('media_ids' in chunk and needed.isdisjoint(chunk['media_ids'])):
                    continue
                for item in read_json(library.db / chunk['path'])['items']:
                    if item['media_id'] in needed:
                        origin = next((loc for loc in item['locations'] if loc['role'] == 'source'), {})
                        paths[item['media_id']] = origin.get('path') or origin.get('uri') or item['name']
            result['paths'] = paths
        return jsonify(result)

    @app.post('/api/duplicates/trash')
    def trash_duplicates():
        values = ids(body())
        if not 1 <= len(values) <= 3000 or len(set(values)) != len(values):
            raise ValueError('중복 파일을 1~3,000개 선택하세요.')

        def move(progress, stopped):
            entry = library.trash(values, duplicates_only=True, progress=progress)
            return dict(trash_id=entry['trash_id'], count=len(entry['media_ids']))
        return launch(move, 'duplicate_trash')

    @app.post('/api/duplicates/trash/<trash_id>/restore')
    def restore_duplicates(trash_id):
        def recover(progress, stopped):
            entry = library.restore(trash_id, duplicates_only=True, progress=progress)
            return dict(trash_id=entry['trash_id'], count=len(entry['media_ids']))
        return launch(recover, 'duplicate_restore')

    @app.get('/api/duplicate-sources')
    def duplicate_sources():
        return jsonify(library.duplicate_sources())

    @app.post('/api/duplicate-sources/unregister')
    def unregister_duplicate_source():
        data = body()
        if data.get('background'):
            return launch(lambda: library.unregister_duplicate_source(component(data['source_id']), component(data['keep_id']), data['fingerprint']), 'source_cleanup', data['source_id'])
        with guard:
            if any(j['status'] in {'queued', 'running', 'stopping'} for j in jobs.values()):
                raise ValueError('실행 중인 작업이 끝난 뒤 등록을 해제하세요.')
            result = library.unregister_duplicate_source(component(data['source_id']), component(data['keep_id']), data['fingerprint'])
        return jsonify(result)

    @app.get('/api/trash')
    def trash_list():
        return jsonify(items=library.trash_entries())

    @app.post('/api/trash')
    def trash():
        return jsonify(library.trash(ids(body())))

    @app.post('/api/trash/<trash_id>/restore')
    def restore(trash_id):
        return jsonify(library.restore(trash_id))

    @app.post('/api/trash/<trash_id>/prepare')
    def prepare(trash_id):
        entry = next((e for e in library.trash_entries() if e['trash_id'] == trash_id), None)
        if not entry or entry['status'] not in {'trashed', 'purge_failed'}:
            raise ValueError('삭제 가능한 휴지통 항목이 없습니다.')
        import time
        token = uid()
        tickets[token] = (trash_id, time.monotonic() + 300)
        return jsonify(token=token, phrase='영구 삭제 ' + trash_id[-6:], entry=entry)

    @app.post('/api/trash/<trash_id>/purge')
    def purge(trash_id):
        import time
        data = body()
        ticket = tickets.pop(data.get('token'), None)
        if not ticket or ticket[0] != trash_id or ticket[1] < time.monotonic() or data.get('phrase') != '영구 삭제 ' + trash_id[-6:]:
            raise ValueError('영구 삭제 확인이 만료되었거나 확인 문구가 다릅니다.')
        return jsonify(library.purge(trash_id))

    @app.get('/api/library/<media_id>/file')
    def library_file(media_id):
        item = library.item(media_id)
        if not item or item['lifecycle']['status'] != 'active':
            abort(404, description='미디어가 없습니다.')
        if request.args.get('managed_only') == '1':
            location = library.managed_location(item)
            if location is None:
                abort(404, description='현재 관리 디렉토리에 등록된 관리 복사본이 없습니다.')
        else:
            location = next((l for l in reversed(item['locations']) if l['role'] == 'managed' and l['status'] == 'available'), item['locations'][0])
        if location['protocol'] == 'file':
            path = library.local(location['path'])
        else:
            path = library.db / 'cache' / (item['sha256'] + Path(item['name']).suffix.lower())
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                temporary = path.with_name(uid() + '.tmp')
                try:
                    with library.materialize(location) as source:
                        from library import digest
                        if digest(source) != item['sha256']:
                            raise ValueError('원격 파일이 변경되었습니다. 재스캔하세요.')
                        shutil.copyfile(source, temporary)
                    os.replace(temporary, path)
                finally:
                    temporary.unlink(missing_ok=True)
        if not path.is_file():
            abort(404, description='파일이 없습니다.')
        return send_file(path, conditional=True, as_attachment=request.args.get('download') == '1', download_name=download_name(item['name']))

    @app.post('/api/downloads')
    def prepare_download():
        data = body()
        values = ids(data)
        managed_only = data.get('managed_only') is True
        downloads.selected_items(values, managed_only=managed_only)
        return launch(lambda progress, stopped: downloads.prepare(values, progress, managed_only=managed_only), 'download')

    @app.post('/api/folder-downloads')
    def prepare_folder_download():
        items = downloads.folder_items(body().get('paths'))
        return launch(lambda progress, stopped: downloads.prepare_folder(items, progress), 'download')

    @app.get('/api/downloads/<token>')
    def download_archive(token):
        value = downloads.get(token)
        if not value:
            abort(404, description='다운로드가 없거나 만료되었습니다. 파일을 다시 선택하세요.')
        path, metadata = value
        response = send_file(path, conditional=True, as_attachment=True, download_name=metadata['filename'])
        response.headers['Cache-Control'] = 'no-store'
        return response
