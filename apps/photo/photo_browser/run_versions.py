"""Keep two distinct successful results per operation and source scope.

Only retire files explicitly registered by this writer. Never walk media,
backups, manual archives, legacy reports or interrupted work for deletion.
"""
import hashlib
import json
import re
from pathlib import Path

from library import atomic_json, read_json


def fingerprint(rows):
    digest = hashlib.sha256()
    for row in rows:
        digest.update(json.dumps(row, ensure_ascii=False, sort_keys=True,
                                 separators=(',', ':')).encode('utf-8'))
        digest.update(b'\n')
    return digest.hexdigest()


def photo_state(item, source_id=None):
    # Capture dates and classifications matter. Scan, verification and job clocks don't.
    sources = sorted((loc.get('source_id'), loc.get('uri'), loc.get('status'))
                     for loc in item['locations'] if loc['role'] == 'source'
                     and (source_id is None or loc.get('source_id') == source_id))
    return (item['media_id'], item['sha256'], item['size_bytes'], sources,
            item['classification'], item['capture']['date_key'], item['lifecycle']['status'])


def scan_version(items, source):
    def rows():
        yield source
        for item in sorted(items, key=lambda i: i['media_id']):
            if any(loc['role'] == 'source' and loc.get('source_id') == source['source_id']
                   for loc in item['locations']):
                yield photo_state(item, source['source_id'])
    return fingerprint(rows())


def merge_version(operations, by_id, root):
    def rows():
        yield str(root)
        for op in sorted(operations, key=lambda o: o['media_id']):
            yield photo_state(by_id[op['media_id']]), op.get('destination'), op['status'] == 'skipped'
    return fingerprint(rows())


def paths(kind, record):
    if kind == 'scan':
        sid = record['scan_id']
        folder = Path('scans/sessions') / sid
        return {Path('scans') / (sid + '.json'), folder / 'results.jsonl', folder / 'state.json'}
    files = {Path('plans') / (record['plan_id'] + '.json')}
    if kind == 'merge':
        files.add(Path('merges') / (record['merge_id'] + '.json'))
        files.add(Path('merge-progress') / (record['progress_id'] + '.json'))
        files.update(Path('reports/merges') / (record['report_id'] + suffix)
                     for suffix in ('.json', '.summary.json', '.html'))
        # Older reports did not generate TXT. Never retire a user-created sidecar.
        log = Path('reports/merges') / (record['report_id'] + '.txt')
        if 'files' not in record or log.as_posix() in record['files']:
            files.add(log)
    return files


def remember(db, kind, source_id, result, **ids):
    """Called under Library.writing, after all successful result files are durable."""
    key = fingerprint([kind, source_id])
    index = db / 'run-versions' / (key + '.json')
    current = dict(version=result['content_version'], **ids)
    try:
        if index.parent.is_symlink() or index.is_symlink():
            raise ValueError('작업 이력 경로에 링크를 사용할 수 없습니다.')
        current['files'] = {rel.as_posix(): identity(db / rel) for rel in paths(kind, current)}
        old = read_json(index, [])
        if not isinstance(old, list) or len(old) > 2:
            raise ValueError('기존 작업 이력 형식을 확인하세요.')
        for row in old:
            if (not isinstance(row, dict) or row.keys() != current.keys()
                    or not isinstance(row['files'], dict)
                    or any(not isinstance(row[k], str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', row[k])
                           for k in ids)):
                raise ValueError('기존 작업 이력 형식을 확인하세요.')
        keep = [current] + [row for row in old if row['version'] != current['version']][:1]
        if keep != old:
            atomic_json(index, keep)
        retained = set().union(*(paths(kind, row) for row in keep))
        stale = set()
        for row in old:
            files = paths(kind, row) - retained
            if files and kind == 'merge':
                from txt_versions import current_txt
                txt = db / 'reports' / 'merges' / (row['report_id'] + '.txt')
                if current_txt(txt) != txt:
                    # The converted archive and original remain browsable as a pair.
                    files = {rel for rel in files if rel.parent != Path('reports/merges')}
            # An externally edited or restored report is no longer ours to remove.
            if all((db / rel).resolve() == db / rel and (db / rel).is_file()
                   and identity(db / rel) == row['files'].get(rel.as_posix()) for rel in files):
                stale.update(files)
        for relative in stale:
            (db / relative).unlink(missing_ok=True)
        if kind == 'scan':
            for parent in {p.parent for p in stale if p.name == 'state.json'}:
                folder = db / parent
                if folder.resolve() == folder and folder.is_dir() and not any(folder.iterdir()):
                    folder.rmdir()
        result['history_scope'] = key
        result['history_versions'] = [row['version'] for row in keep]
    except (OSError, ValueError) as exc:
        result['warning'] = ((result.get('warning') or '') + ' 작업 기록 정리 보류 · ' + str(exc)).strip()


def job_order(job):
    order = job.get('sequence')
    return (order if type(order) is int else 0, job['created_at'])


def trim_jobs(db, jobs, latest):
    """The caller owns the jobs lock. Explicit TXT archives have independent lives."""
    result = latest.get('result') or {}
    scope = result.get('history_scope')
    version = result.get('content_version')
    if latest['status'] != 'completed' or not scope or not version:
        return
    versions = result.get('history_versions', [version])
    previous = sorted((j for j in jobs.values() if j is not latest and j.get('kind') == latest['kind']
                       and j['status'] == 'completed' and (j.get('result') or {}).get('history_scope') == scope),
                      key=job_order, reverse=True)
    kept = {version}
    for job in previous:
        other = job['result'].get('content_version')
        if not other:
            continue
        if other not in kept and len(kept) < 2 and (other in versions or 'history_versions' not in result):
            kept.add(other)
            continue
        if job.get('archive') or not re.fullmatch('[0-9a-f]{32}', job['job_id']):
            continue
        path = db / 'jobs' / (job['job_id'] + '.json')
        if path.resolve() == path:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                continue
            jobs.pop(job['job_id'], None)


def catalog_files(manifest):
    paths = {entry['path'] for entry in manifest.get('chunks', [])}
    if manifest.get('duplicates'):
        paths.add(manifest['duplicates'])
    return paths


def identity(path):
    st = path.stat()
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def protect_references(db, candidates, earliest):
    """Conservatively exclude references to retired generations, including recovery JSON.

    No file older than a newly generated random ID can name it. Check ctime too
    so moving or restoring a file with its old mtime does not bypass this check.
    """
    from db_prune import strings, walk
    tokens = {Path(name).name.encode() for name in candidates}
    token_re = re.compile(rb'(?:media_[a-f0-9]{32}_[0-9]{6,}|[a-f0-9]{32})\.json', re.I)
    for path, st in walk(db, skip_media=True, with_stat=True):
        if path.suffix.lower() not in ('.json', '.jsonl') or max(st.st_mtime_ns, st.st_ctime_ns) < earliest:
            continue
        if path == db / 'run-versions' / 'catalog.json' or path == db / 'index.json':
            continue
        # An immutable duplicate index carries member IDs and hashes, no page references.
        if path.parent == db / 'duplicates' and re.fullmatch('[a-f0-9]{32}', path.stem):
            continue
        escaped = False
        with path.open('rb') as stream:
            tail = b''
            while block := stream.read(1024 * 1024):
                data = tail + block
                escaped |= b'\\u00' in data
                if b'.json' in data.lower():
                    for token in token_re.findall(data):
                        tokens.discard(token.lower())
                tail = data[-80:]
                if not tokens:
                    return set()
        if escaped:
            for value in strings(path, 64 * 1024 * 1024):
                for token in token_re.findall(value.encode()):
                    tokens.discard(token.lower())
    return {name for name in candidates if Path(name).name.encode() in tokens}


def rotate_catalog(db, before, intermediate=()):
    """Under the writer lock, retain the current and preceding committed views.

    Only files created by this rolling writer can expire. External edits,
    untracked older generations and files still referenced elsewhere survive.
    """
    after = read_json(db / 'index.json')
    old, current = catalog_files(before), catalog_files(after)
    if old == current:
        return
    path = db / 'run-versions' / 'catalog.json'
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError('카탈로그 기록 링크를 사용할 수 없습니다.')
    saved = read_json(path, {})
    if not isinstance(saved, dict) or not isinstance(saved.get('owned', {}), dict):
        raise ValueError('카탈로그 기록이 올바르지 않습니다.')
    owned = saved.get('owned', {})
    for name in (current - old) | set(intermediate):
        owned[name] = identity(db / name)
    keep = old | current
    # A merge only changes locations. It must not consume the previous
    # *distinct* duplicate index when both catalogs use the same one.
    prior_duplicates = before.get('duplicates')
    if prior_duplicates == after.get('duplicates'):
        prior_duplicates = saved.get('prior_duplicates')
        if saved.get('duplicates') != after.get('duplicates'):
            prior_duplicates = saved.get('duplicates')
    if prior_duplicates:
        keep.add(prior_duplicates)
    retired = {name: sig for name, sig in owned.items() if name not in keep}
    # Persist the prior references before considering removal of any older file.
    # The normal offline prune reference check also protects this previous view.
    atomic_json(path, {'previous': sorted(old), 'prior_duplicates': prior_duplicates,
                       'duplicates': after.get('duplicates'),
                       'owned': {k: v for k, v in owned.items() if k in keep}})
    valid = {}
    for name, sig in retired.items():
        if not re.fullmatch(r'(media/(?:[\w-]+/){4}media_[0-9a-f]{32}_[0-9]{6,}|duplicates/[0-9a-f]{32})\.json', name):
            continue
        target = db / name
        if target.resolve() == target and target.is_file() and identity(target) == sig:
            valid[name] = sig
    if not valid:
        return
    safe = protect_references(db, valid, min(sig[-1] for sig in valid.values()))
    for name in safe:
        target = db / name
        if target.resolve() == target and identity(target) == valid[name]:
            target.unlink()
