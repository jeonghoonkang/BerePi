"""Find distinct catalogued managed copies of exact cross-source search results."""
from collections import defaultdict
from contextlib import closing
from pathlib import Path
import sqlite3

from flask import jsonify
from library import digest
from similar_photos import SimilarPhotos, SOURCE_SCOPE


def exact_keys(library):
    db = SimilarPhotos(library).db
    if db.resolve() != db:
        raise ValueError('유사 사진 DB 경로에 링크가 있습니다.')
    if not db.is_file():
        return set()
    try:
        with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as connection:
            return set(connection.execute("""
                SELECT p.sha, p.size FROM members m JOIN photos p USING(id)
                WHERE m.scope GLOB ? AND p.deleted IS NULL AND p.error IS NULL
                  AND p.sha IS NOT NULL AND m.source <> '@managed'
                GROUP BY m.scope, m.group_id, p.sha, p.size
                HAVING count(DISTINCT m.source) > 1
            """, (SOURCE_SCOPE + '*',)))
    except sqlite3.Error as exc:
        raise ValueError('유사 사진 검색 DB를 읽을 수 없습니다.') from exc


def groups(library, items, only_sha=None):
    keys = exact_keys(library)
    if only_sha is not None:
        keys = {key for key in keys if key[0] == only_sha}
    if not keys:
        return []
    root = library.local(library.config()['managed_root'])
    copies = defaultdict(lambda: defaultdict(list))
    blocked = set()
    for item in items:
        key = item.get('sha256'), item.get('size_bytes')
        locations = item['locations']
        paths = {loc['path'] for loc in locations if loc['role'] == 'managed'}
        for loc in locations:
            if loc['role'] == 'source' and loc.get('protocol') == 'file' and loc.get('path'):
                blocked.add(loc['path'])
        if not paths:
            continue
        # The trash transaction acts on whole records. Only offer a path if
        # every reference can be moved together without affecting other copies.
        if (len(paths) != 1 or key not in keys or item['media_type'] != 'image'
                or item['lifecycle']['status'] != 'active'):
            blocked.update(paths)
            continue
        loc = library.managed_location(item, root)
        if loc is None:
            blocked.update(paths)
            continue
        copies[key][loc['path']].append(item['media_id'])
    result = []
    for (sha, size), paths in sorted(copies.items()):
        available = sorted(paths.keys() - blocked)
        if len(available) < 2:
            continue
        matches = []
        for value in available:
            path = Path(value)
            try:
                if (path.resolve() != path or not path.is_file() or path.stat().st_size != size
                        or digest(path) != sha):
                    continue
            except FileNotFoundError:
                continue
            matches.append(dict(path=value, ids=sorted(paths[value])))
        if len(matches) > 1:
            result.append(dict(sha=sha, size=size, copies=matches))
    return result


def register_managed_duplicates(app, library, body):
    @app.get('/api/managed-duplicates')
    def managed_duplicate_list():
        return jsonify(groups=groups(library, library.items()))

    @app.post('/api/managed-duplicates/trash')
    def managed_duplicate_trash():
        data = body()
        selected = data.get('copies')
        sha = data.get('sha')
        if (not isinstance(sha, str) or len(sha) != 64 or not isinstance(selected, list)
                or not selected or any(not isinstance(copy, dict) for copy in selected)):
            raise ValueError('삭제할 managed 사본을 선택하세요.')

        def checked_ids(items):
            current = groups(library, items, only_sha=sha)
            if len(current) != 1 or any(copy not in current[0]['copies'] for copy in selected):
                raise ValueError('파일 또는 검색 결과가 변경되었습니다. 다시 검색하세요.')
            if all(copy in selected for copy in current[0]['copies']):
                raise ValueError('같은 내용의 managed 사본을 한 장 이상 남겨주세요.')
            return {mid for copy in selected for mid in copy['ids']}

        entry = library.trash([], duplicates_only=True, validated_selection=checked_ids)
        return jsonify(trash_id=entry['trash_id'], moved=len(entry['moves']))
