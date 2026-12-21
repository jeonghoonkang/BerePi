"""Find distinct catalogued managed copies of exact cross-source search results."""
from collections import defaultdict
from contextlib import closing
import hashlib
from itertools import combinations
import json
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
    path_keys = {}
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
        if path_keys.setdefault(loc['path'], key) != key:
            blocked.add(loc['path'])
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


def folder_matches(root, duplicate_groups):
    """Group identical copies by the different prefixes of otherwise similar paths."""
    matches = defaultdict(dict)
    for group in duplicate_groups:
        for left, right in combinations(group['copies'], 2):
            a, b = (Path(copy['path']).relative_to(root) for copy in (left, right))
            if a.parent == b.parent:
                continue
            a_parts, b_parts = a.parts[:-1], b.parts[:-1]
            while a_parts and b_parts and a_parts[-1] == b_parts[-1]:
                a_parts, b_parts = a_parts[:-1], b_parts[:-1]
            if not a_parts or not b_parts:
                continue
            if a_parts == a.parts[:-1] and a.name != b.name:
                continue  # Neither the directory suffix nor the filename matches.
            left_root, right_root = root.joinpath(*a_parts), root.joinpath(*b_parts)
            if left_root.is_relative_to(right_root) or right_root.is_relative_to(left_root):
                continue
            for remove_root, keep_root, remove, keep in ((left_root, right_root, left, right),
                                                         (right_root, left_root, right, left)):
                matches[str(remove_root), str(keep_root)].setdefault(
                    remove['path'], dict(remove=remove, keep=keep, sha=group['sha'], size=group['size']))
    return matches


def folder_summary(pair, matches):
    return dict(remove_folder=pair[0], keep_folder=pair[1], files=len(matches),
                groups=len({row['sha'] for row in matches.values()}),
                bytes=sum(row['size'] for row in matches.values()),
                db_items=sum(len(row['remove']['ids']) for row in matches.values()))


def folder_plan(library, items, pair):
    root = library.local(library.config()['managed_root'])
    matches = folder_matches(root, groups(library, items)).get(pair)
    if not matches:
        raise ValueError('이 경로 조합에서 확인된 중복 사본이 없습니다. 다시 검색하세요.')
    rows = [matches[path] for path in sorted(matches)]
    data = dict(folder_summary(pair, matches), matches=rows)
    token = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return dict(data, plan_id=token)


def register_managed_duplicates(app, library, body, launch):
    @app.get('/api/managed-duplicates')
    def managed_duplicate_list():
        root = library.local(library.config()['managed_root'])
        duplicate_groups = groups(library, library.items())
        pairs = folder_matches(root, duplicate_groups)
        folders = sorted((folder_summary(pair, matches) for pair, matches in pairs.items()),
                         key=lambda item: (-item['files'], item['remove_folder'], item['keep_folder']))
        return jsonify(groups=duplicate_groups, folders=folders, managed_root=str(root))

    def requested_pair(data):
        pair = data.get('remove_folder'), data.get('keep_folder')
        if any(not isinstance(value, str) or not value for value in pair):
            raise ValueError('휴지통으로 보낼 경로와 보관할 경로를 선택하세요.')
        return pair

    @app.post('/api/managed-duplicates/folder-preview')
    def managed_folder_preview():
        return jsonify(folder_plan(library, library.items(), requested_pair(body())))

    @app.post('/api/managed-duplicates/folder-trash')
    def managed_folder_trash():
        data = body()
        pair, token = requested_pair(data), data.get('plan_id')
        if not isinstance(token, str) or len(token) != 64:
            raise ValueError('경로별 중복 삭제 미리보기를 먼저 확인하세요.')

        def checked_ids(items):
            plan = folder_plan(library, items, pair)
            if plan['plan_id'] != token:
                raise ValueError('미리보기 이후 파일 또는 DB 항목이 변경되었습니다. 다시 확인하세요.')
            return {mid for row in plan['matches'] for mid in row['remove']['ids']}

        def move(progress, stopped):
            entry = library.trash([], duplicates_only=True, progress=progress, validated_selection=checked_ids)
            return dict(trash_id=entry['trash_id'], moved=len(entry['moves']))

        return launch(move, 'duplicate_trash')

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
