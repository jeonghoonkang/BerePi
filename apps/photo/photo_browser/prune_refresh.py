"""Refresh an existing prune plan without rescanning preserved history."""
from pathlib import Path
import hashlib
import os
import sqlite3
import tempfile


def refresh_prune(db, source_plan, plan, stopped=False, resume=False, max_files=None, progress=None,
                  stop_timeout=120, memory_budget_mib=None, full_preflight=False):
    from db_prune import (validate_plan_path, connect_plan, metadata, offline, working_context,
                          VerificationCache, reference_key, signature, set_meta, summary, uid)
    from prune_diagnostics import save_snapshot, mismatch_error
    db = Path(db).expanduser().resolve()
    source_plan, plan = validate_plan_path(db, source_plan), validate_plan_path(db, plan)
    if source_plan == plan:
        raise ValueError('--from-plan과 --plan은 서로 다른 파일이어야 합니다. 기존 계획은 보존합니다.')
    if not resume and plan.exists():
        raise ValueError('출력 계획 파일이 이미 있습니다. 새 경로를 지정하거나 갱신 재개에 --resume을 사용하세요.')
    if plan.exists() and source_plan.exists() and os.path.samefile(source_plan, plan):
        raise ValueError('기존 계획과 출력 계획이 같은 실제 파일입니다.')
    source = connect_plan(source_plan, readonly=True)
    connection = None
    try:
        original = metadata(source)
        if original['db'] != str(db):
            raise ValueError('기존 계획의 DB 경로와 --db가 다릅니다.')
        if original['status'] in {'refreshing', 'partial_refresh'}:
            raise ValueError('갱신 중인 계획은 --from-plan으로 사용할 수 없습니다. 원래 계획과 --resume을 사용하세요.')
        fingerprint_version = 2
        if resume:
            from db_prune import contextmanager_plan
            with contextmanager_plan(plan) as existing:
                fingerprint_version = metadata(existing).get('fingerprint_version', 1)
        if progress: progress('waiting-server', 0, str(db))
        with offline(db, stopped, stop_timeout), working_context(db, original['maximum'], progress, memory_budget_mib, full_preflight=full_preflight, fingerprint_version=fingerprint_version) as context:
            progress = context.progress
            # Both files must stay outside all actual media roots.
            for target in (source_plan, plan):
                if target.is_relative_to(context.managed):
                    raise ValueError('계획 파일은 managed 밖에 저장하세요.')
                for item in context.config.get('sources', []):
                    if item.get('protocol', 'file') == 'file' and target.is_relative_to(Path(item['root']).expanduser().resolve()):
                        raise ValueError('계획 파일은 원본 폴더 밖에 저장하세요.')
            if resume:
                connection = connect_plan(plan)
                meta = metadata(connection)
                if (meta.get('refresh_source_plan') != str(source_plan) or
                        meta.get('refresh_source_plan_id') != original['plan_id'] or meta['db'] != str(db)):
                    raise ValueError('재개 대상의 원래 계획·계획 ID·DB가 다릅니다.')
                if meta['status'] not in {'refreshing', 'partial_refresh'}:
                    raise ValueError('갱신 중인 계획만 --resume할 수 있습니다.')
                if meta['fingerprint'] != context.fingerprint:
                    raise mismatch_error(connection, context, plan, '갱신 시작 이후 DB·참조가 변경되었습니다. 원래 계획에서 다른 파일명으로 다시 갱신하세요.')
            else:
                # SQLite backup includes verification caches, committed states and
                # candidate rows, without materializing the plan in Python RAM.
                descriptor, scratch = tempfile.mkstemp(prefix=plan.name + '.refresh-', suffix='.tmp', dir=plan.parent)
                os.close(descriptor)
                staged = sqlite3.connect(scratch)
                try:
                    from db_prune import tune_sqlite
                    tune_sqlite(staged)
                    copy_total = None
                    def copying(status, remaining, total):
                        nonlocal copy_total
                        if copy_total != total:
                            progress('refresh-copy-total', total, str(plan))
                            copy_total = total
                        progress('refresh-copy', total - remaining, str(plan))
                    source.backup(staged, pages=1024, progress=copying)
                    staged.execute('DROP TABLE IF EXISTS refresh_queue')
                    staged.execute('CREATE TABLE refresh_queue(path TEXT PRIMARY KEY) WITHOUT ROWID')
                    staged.execute("INSERT INTO refresh_queue SELECT path FROM files WHERE verdict='eligible' AND state IN ('pending','deleting')")
                    total = staged.execute('SELECT COUNT(*) FROM refresh_queue').fetchone()[0]
                    for key in ('last_apply_run', 'last_apply_verification'):
                        staged.execute('DELETE FROM meta WHERE key=?', (key,))
                    for key, value in dict(plan_id=uid(), fingerprint=context.fingerprint, fingerprint_version=2, status='refreshing',
                                           refresh_source_plan=str(source_plan), refresh_source_plan_id=original['plan_id'],
                                           refresh_total_files=total, refresh_processed_files=0).items():
                        set_meta(staged, key, value)
                    save_snapshot(staged, context.connection)
                    staged.commit()
                    staged.close()
                    # Publish only a fully initialized, non-applicable plan.
                    # link is exclusive: an existing output can never be replaced.
                    os.link(scratch, plan)
                finally:
                    staged.close()
                    Path(scratch).unlink(missing_ok=True)
                connection = connect_plan(plan)
            cache = context.verification_cache = VerificationCache(connection, context.memory)
            meta = metadata(connection)
            total = connection.execute('SELECT COUNT(*) FROM refresh_queue').fetchone()[0]
            progress('refresh-previous', meta['refresh_processed_files'], str(plan))
            progress('plan-total', min(total, max_files) if max_files else total, str(plan))
            count = 0
            def checkpoint(status):
                set_meta(connection, 'status', status)
                set_meta(connection, 'refresh_processed_files', meta['refresh_processed_files'] + count)
                set_meta(connection, 'refresh_remaining_files', total - count)
                set_meta(connection, 'last_refresh_verification', dict(cache.stats))
                connection.commit()
            try:
                while not max_files or count < max_files:
                    limit = min(100, max_files - count) if max_files else 100
                    batch = connection.execute('SELECT q.path,f.sha,f.state FROM refresh_queue q JOIN files f ON f.path=q.path ORDER BY q.path LIMIT ?', (limit,)).fetchall()
                    if not batch: break
                    for relative, expected, previous_state in batch:
                        progress('plan-check', count, relative)
                        if not relative.startswith('media/') or not relative.lower().endswith('.json'):
                            raise ValueError('계획에 media 밖의 삭제 후보가 있습니다.')
                        planned_signature = group = None
                        if reference_key(relative) in context.protected:
                            state, reason = 'kept_after_change', 'protected_reference'
                        else:
                            try:
                                path = context.audit.safe_file(relative)
                                before = path.stat()
                                data = context.audit.read_bytes(relative)
                                cache.stats['json_revalidated'] += 1
                                reason = ('json_changed_after_plan' if hashlib.sha256(data).hexdigest() != expected
                                          else context.covered(data))
                                del data
                                if signature(path.stat()) != signature(before): reason = 'json_changed_after_plan'
                                if reason == 'verified':
                                    planned_signature = cache.encoded_signature(before)
                                    group = cache.group_for(context.last_ids)
                                state = 'pending' if reason == 'verified' else 'kept_after_change'
                            except FileNotFoundError:
                                state = 'recovered_deleted' if previous_state == 'deleting' else 'already_missing'
                                reason = 'missing_during_refresh'
                            except (OSError, ValueError, KeyError, TypeError):
                                state, reason = 'kept_after_change', 'unreadable_or_invalid_json'
                        connection.execute('UPDATE files SET state=?,reason=?,file_signature=?,dependency_group=? WHERE path=?',
                                           (state, reason, planned_signature, group, relative))
                        connection.execute('DELETE FROM refresh_queue WHERE path=?', (relative,))
                        count += 1
                        progress('plan', count, relative)
                    checkpoint('refreshing')
                checkpoint('partial_refresh' if count < total else 'ready')
            except BaseException:
                checkpoint('partial_refresh')
                raise
            progress('summary', count, str(plan))
            return summary(connection, plan)
    finally:
        if connection is not None: connection.close()
        source.close()
