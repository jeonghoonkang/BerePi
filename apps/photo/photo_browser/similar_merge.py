"""Read exact, current similar_find matches as optional hints for a library merge."""
import json
import sqlite3
from contextlib import closing
from itertools import groupby

from similar_photos import SOURCE_SCOPE, SimilarPhotos, signature


# Read only the latest attempt for a scope. A stopped run may have already
# replaced memberships, so an older successful run cannot certify those rows.
LATEST = """SELECT scope,run_id,result_version,settings,counts,status FROM scan_runs
            WHERE run_id IN (SELECT max(run_id) FROM scan_runs GROUP BY scope)
            ORDER BY run_id DESC"""
GROUPS = """WITH exact AS (
              SELECT group_id FROM members JOIN photos USING(id)
              WHERE scope=? AND deleted IS NULL
              GROUP BY group_id HAVING count(*)>1 AND count(sha)=count(*)
                AND min(sha)=max(sha) AND min(photos.size)=max(photos.size)
                AND count(error)=0 AND count(DISTINCT source)>=?)
            SELECT group_id,m.source,p.path,p.signature,p.size,p.sha
            FROM exact JOIN members m USING(group_id) JOIN photos p USING(id)
            WHERE m.scope=? AND p.deleted IS NULL ORDER BY group_id"""


class SimilarMerge:
    def __init__(self):
        self.matches = {}
        self.originals = {}
        self.preferred = {}
        self.summary = dict(status='missing', matched_files=0, groups=0, skipped=0, runs=[])

    def check_original(self, media_id):
        # Source files can be edited externally during a long merge.
        path, expected = self.originals[media_id]
        if path.resolve() != path or signature(path)[0] != expected:
            raise ValueError('유사 사진 대조 후 원본이 변경되었습니다. 다시 스캔하세요.')

    def describe(self):
        info = self.summary
        if self.matches:
            runs = ', '.join(f"#{r['run_id']} v{r['result_version']}" for r in info['runs'][:5])
            if len(info['runs']) > 5:
                runs += f" 외 {len(info['runs']) - 5}건"
            text = f"검색 {runs} · 동일 사진 {info['groups']:,}개 그룹 · 병합 대상 {len(self.matches):,}장 일치"
        else:
            text = {'missing': 'DB 없음', 'unavailable': 'DB 읽기 실패',
                    'no_match': '적용 가능한 동일 사진 없음'}[info['status']] + ' · 일반 병합 기준 적용'
        if info['skipped']:
            text += f" · 원본 또는 DB 정보 불일치 {info['skipped']:,}건 제외"
        info['message'] = '유사 사진 DB · ' + text

    @classmethod
    def load(cls, library, items, wanted, source_id, progress):
        result = cls()
        store = SimilarPhotos(library)
        path = store.db
        try:
            if path.resolve() != path:
                raise ValueError('유사 사진 DB 경로에 링크가 있습니다.')
            if not path.is_file():
                result.describe()
                return result
            progress(dict(phase='similar_lookup', inventory_complete=False, processed=0))
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=1)) as db:
                db.row_factory = sqlite3.Row
                db.execute('PRAGMA query_only=ON')
                db.execute('BEGIN')
                result.read(db, store, items, wanted, source_id, progress)
        except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            # Discard a partially read index. The regular catalog is authoritative.
            result = cls()
            result.summary.update(status='unavailable', warning=str(exc)[:300])
        result.describe()
        return result

    def read(self, db, store, items, wanted, source_id, progress):
        catalog = {}
        selected = set()
        for item in items:
            if item['lifecycle']['status'] != 'active' or item.get('media_type') != 'image':
                continue
            for loc in item['locations']:
                if (loc['role'] != 'source' or loc.get('protocol') != 'file'
                        or loc.get('status') != 'available' or not loc.get('path')):
                    continue
                sid = loc.get('source_id')
                catalog[sid, loc['path']] = item
                if item['media_id'] in wanted and (source_id is None or source_id == sid):
                    selected.add(sid)

        self.summary['status'] = 'no_match'
        root = store.library.local(store.library.config()['managed_root'])
        examined = 0
        for run in db.execute(LATEST):
            scope = run['scope']
            if (not scope.startswith(SOURCE_SCOPE) or run['status'] != 'completed'
                    or not run['result_version'] or json.loads(run['counts']).get('remaining') != 0):
                continue
            ids = [s['source_id'] for s in json.loads(run['settings'])['sources']]
            if not selected.intersection(ids):
                continue
            try:
                sources, current = store.selection(ids)
            except ValueError:
                continue
            if scope != current:
                continue
            config = {s['source_id']: s for s in sources}
            minimum = 2 if len(sources) > 1 else 1
            rows = db.execute(GROUPS, (scope, minimum, scope))
            used = False
            for group_id, group in groupby(rows, key=lambda r: r['group_id']):
                valid = []
                for row in group:
                    sid = row['source']
                    item = catalog.get((sid, row['path']))
                    if not item or sid not in config:
                        continue
                    examined += 1
                    if examined % 500 == 0:
                        progress(dict(phase='similar_lookup', inventory_complete=False, processed=0, examined=examined))
                    try:
                        path = store.source_path(row, sources=config, managed=root)
                        if (item['sha256'] != row['sha'] or item['size_bytes'] != row['size']
                                or signature(path)[0] != row['signature']):
                            self.summary['skipped'] += 1
                            continue
                    except (OSError, ValueError):
                        self.summary['skipped'] += 1
                        continue
                    valid.append((sid, item, path, row['signature']))
                if len(valid) < 2 or len({entry[0] for entry in valid}) < minimum:
                    continue
                targets = [(item['media_id'], path, sig) for sid, item, path, sig in valid
                           if sid in selected and item['media_id'] in wanted and item['media_id'] not in self.matches]
                if not targets:
                    continue
                # Never choose a destination from the search DB. Only the library's
                # own managed paths may be proposed, and merge verifies their bytes.
                first = valid[0][1]
                content = (first['sha256'], first['size_bytes'])
                for _, member, _, _ in valid:
                    if content in self.preferred:
                        break
                    location = store.library.managed_location(member, root)
                    if location:
                        self.preferred[content] = location['path']
                evidence = dict(run_id=run['run_id'], result_version=run['result_version'], group_id=group_id)
                for mid, path, sig in targets:
                    self.matches[mid] = evidence
                    self.originals[mid] = (path, sig)
                self.summary['groups'] += 1
                used = True
            if used:
                self.summary['runs'].append(dict(run_id=run['run_id'], result_version=run['result_version']))
        if self.matches:
            self.summary.update(status='matched', matched_files=len(self.matches))
