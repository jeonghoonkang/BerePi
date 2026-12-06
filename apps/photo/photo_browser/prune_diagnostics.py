"""Disk-backed reference snapshots and bounded mismatch diagnostics."""
import json
import os
from pathlib import Path
import tempfile


class ReferenceMismatch(ValueError):
    def __init__(self, message, diagnostics):
        super().__init__(message)
        self.reference_diagnostics = diagnostics


class HashPair:
    def __init__(self, *hashes):
        self.hashes = hashes

    def update(self, block):
        for digest in self.hashes:
            digest.update(block)


def create_snapshot(connection, table='reference_snapshot'):
    # Only internal, fixed table names are accepted.
    if table not in {'reference_snapshot', 'observed_references'}:
        raise ValueError('Invalid snapshot table')
    connection.execute(f'CREATE TABLE IF NOT EXISTS {table}('
                       'role TEXT,path TEXT,size INTEGER,sha256 TEXT,PRIMARY KEY(role,path)) WITHOUT ROWID')


def save_snapshot(plan, observed):
    create_snapshot(plan)
    plan.execute('DELETE FROM reference_snapshot')
    plan.executemany('INSERT INTO reference_snapshot VALUES (?,?,?,?)',
                     observed.execute('SELECT role,path,size,sha256 FROM observed_references'))


def mismatch_error(plan, context, plan_path, message):
    """Stream all differences to JSONL; keep only 20 examples in the error/log."""
    exists = plan.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reference_snapshot'").fetchone()
    if not exists:
        return ReferenceMismatch(message + '\n기존 계획에 파일별 검증 정보가 없어 변경 파일을 특정할 수 없습니다. '
                          '기존 계획을 보존하고 다른 파일명으로 새 계획을 생성하세요.', {'available': False})
    old = iter(plan.execute('SELECT role,path,size,sha256 FROM reference_snapshot ORDER BY role,path'))
    new = iter(context.connection.execute('SELECT role,path,size,sha256 FROM observed_references ORDER BY role,path'))
    before, after = next(old, None), next(new, None)
    counts = dict(added=0, removed=0, content_changed=0)
    labels = dict(added='추가', removed='삭제', content_changed='내용 변경')
    examples = []
    descriptor, filename = tempfile.mkstemp(prefix=Path(plan_path).name + '.changes-', suffix='.jsonl',
                                           dir=Path(plan_path).parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
            while before is not None or after is not None:
                key_before = before[:2] if before else None
                key_after = after[:2] if after else None
                if after is None or (before is not None and key_before < key_after):
                    reason, row, previous, current = 'removed', before, before, None
                    before = next(old, None)
                elif before is None or key_after < key_before:
                    reason, row, previous, current = 'added', after, None, after
                    after = next(new, None)
                else:
                    previous, current, row = before, after, after
                    before, after = next(old, None), next(new, None)
                    if previous[2:] == current[2:]:
                        continue
                    reason = 'content_changed'
                counts[reason] += 1
                def details(value):
                    return dict(size=value[2], sha256=value[3]) if value else None
                output.write(json.dumps(dict(path=row[1], role=row[0], reason=reason,
                                             before=details(previous), after=details(current)), ensure_ascii=False) + '\n')
                if len(examples) < 20:
                    examples.append(f'{labels[reason]} [{row[0]}]: {json.dumps(row[1], ensure_ascii=False)}')
            output.flush()
            os.fsync(output.fileno())
    except BaseException:
        Path(filename).unlink(missing_ok=True)
        raise
    summary = ' · '.join(f'{labels[reason]} {count:,}개' for reason, count in counts.items())
    if not any(counts.values()):
        examples.append('파일별 내용 차이를 찾지 못했습니다. 전체 검증 해시가 일치하지 않아 삭제를 중단합니다.')
    return ReferenceMismatch(message + '\n변경 진단: ' + summary +
                             '\n전체 변경 내역(JSONL): ' + filename + '\n' + '\n'.join(examples),
                             dict(available=True, counts=counts, report=filename))
