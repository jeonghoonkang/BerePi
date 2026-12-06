"""Logical JSON sizes from plan states; never promises filesystem free space."""
from db_audit import human_bytes


def allocated_size(info):
    """du-style allocated bytes; report a logical fallback when unsupported."""
    blocks = getattr(info, 'st_blocks', None)
    return (info.st_size, True) if blocks is None or blocks < 0 else (blocks * 512, False)


def deletion_summary(counts):
    def amount(states, field): return sum(counts.get(state, {}).get(field, 0) or 0 for state in states)
    pending_bytes = amount(('pending', 'deleting'), 'bytes')
    deleted_bytes = amount(('deleted', 'recovered_deleted'), 'bytes')
    return {'pending_files': amount(('pending', 'deleting'), 'files'), 'pending_bytes': pending_bytes,
            'pending_human': human_bytes(pending_bytes),
            'deleted_files': amount(('deleted', 'recovered_deleted'), 'files'), 'deleted_bytes': deleted_bytes,
            'deleted_human': human_bytes(deleted_bytes),
            'note': '계획에 기록된 JSON의 논리 용량입니다. 재검증 시 보존·이미 없는 파일·파일시스템 조건에 따라 실제 확보 공간은 달라집니다.'}


def capacity_lines(result):
    value = result.get('deletion')
    if value is None: return []
    return [f"삭제 대기 JSON: {value['pending_files']:,}개 · 예상 삭제 용량 {value['pending_human']} ({value['pending_bytes']:,} bytes)",
            f"누적 삭제 JSON: {value['deleted_files']:,}개 · 논리 용량 {value['deleted_human']}"]
