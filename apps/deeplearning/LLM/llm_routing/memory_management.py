"""Authenticated UI helpers for the same store used by Korean memory commands."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from photo_memory import PhotoMemory
from memory_commands import handle_memory_command, memory_owner, category_label, category_matches, parse_categorized_memory
from reliable_layer.memory import ExplicitMemoryStore

MEMORY_PAGE_SIZE = 25


def memory_page(path: Path, owner: str, page: int = 1, *, browse=False, kind='all', category='') -> dict[str, Any]:
    if not browse and not owner.strip():
        raise ValueError("기억 ID가 필요합니다.")
    store = ExplicitMemoryStore(path)
    snapshot = store.admin_snapshot(owner.strip() or None) if browse else store.snapshot_for_user(owner)
    items = snapshot.pop("items")
    if kind not in ('all','photo','text','pending'):
        raise ValueError('잘못된 기억 필터입니다.')
    if kind == 'pending':
        items = [item for item in items if item['metadata'].get('pending_content_delete') and not item['metadata'].get('ocr_deleted')]
    elif kind != 'all':
        items = [item for item in items if (item['metadata'].get('kind') == 'photo_ocr') == (kind == 'photo')]
    categories: dict[str, int] = {}
    for item in items:
        label = category_label(item['metadata'])
        categories[label] = categories.get(label, 0) + 1
        if '/' in label and label.split('/', 1)[0] != '미분류':
            parent = label.split('/', 1)[0]
            categories[parent] = categories.get(parent, 0) + 1
    if category:
        items = [item for item in items if category_matches(item['metadata'], category)]
    # Stable partition before pagination: pending deletions belong at the end
    # of the entire result, retaining the existing order within each group.
    items.sort(key=lambda item: bool(item['metadata'].get('pending_content_delete')))
    pages = max(1, (len(items) + MEMORY_PAGE_SIZE - 1) // MEMORY_PAGE_SIZE)
    page = max(1, min(page, pages))
    offset = (page - 1) * MEMORY_PAGE_SIZE
    photos = PhotoMemory(path)
    for item in items[offset:offset + MEMORY_PAGE_SIZE]:
        meta = item["metadata"]
        if meta.get("kind") == "photo_ocr":
            try:
                image = photos.path(item.get("user_id", owner.strip()), str(meta.get("image_id", "")))
                item["original_bytes"] = image.stat().st_size if image.is_file() else None
            except (ValueError, FileNotFoundError):
                item["original_bytes"] = None
    return {"ok": True, **snapshot, "user_id": owner, "page": page, "total_pages": pages,
            "category": category, "categories": [{"name": name, "count": count} for name, count in sorted(categories.items())],
            "page_size": MEMORY_PAGE_SIZE, "total_count": len(items),
            "total_bytes": sum(file["bytes"] for file in snapshot["files"]),
            "items": [{**item, "category_label": category_label(item['metadata']), "number": len(items) - offset - i}
                      for i, item in enumerate(items[offset:offset + MEMORY_PAGE_SIZE])]}


def memory_photo(path: Path, owner: str, memory_id: str) -> Path:
    if not owner.strip() or not memory_id:
        raise ValueError("기억 ID와 항목 번호가 필요합니다.")
    items = ExplicitMemoryStore(path).list_for_user(owner, None)
    item = next((row for row in items if row["id"] == memory_id), None)
    if not item or item["metadata"].get("kind") != "photo_ocr":
        raise ValueError("해당 기억 ID에서 사진을 찾을 수 없습니다.")
    return PhotoMemory(path).path(owner, item["metadata"]["image_id"])


def memory_action(path: Path, payload: dict[str, Any]) -> dict[str, Any]:
    owner = memory_owner(payload)
    action = str(payload.get('action') or '')
    if action in {'rename_category_preview', 'rename_category'}:
        paths = []
        for field in ('source_category', 'target_category'):
            value = payload.get(field)
            if not isinstance(value, str) or not value or value == '미분류':
                raise ValueError('이름을 변경할 기존 분류와 새 분류를 입력하세요. 미분류는 이름 변경 대상이 아닙니다.')
            _, path_parts = parse_categorized_memory(f'분류 {value} 내용')
            if not path_parts or '/'.join(path_parts) != value:
                raise ValueError('분류는 공백 없는 한 단계 또는 두 단계로 입력하세요.')
            paths.append(path_parts)
        signature = None
        if action == 'rename_category':
            signature = payload.get('signature')
            if payload.get('confirmed') is not True or not isinstance(signature, str) or not signature:
                raise ValueError('변경 대상을 먼저 조회하고 이름 변경을 확인하세요.')
        result = ExplicitMemoryStore(path).rename_category(owner or None, *paths, expected_signature=signature)
        return {'ok': True, **result}
    if action == 'delete_pending_content':
        if payload.get('confirmed') is not True:
            raise ValueError('삭제 예정 내용 삭제를 확인하세요.')
        kind = payload.get('kind', 'all')
        category = str(payload.get('category') or '')
        if kind not in ('all', 'photo', 'text', 'pending'):
            raise ValueError('잘못된 기억 필터입니다.')
        items = ExplicitMemoryStore(path).admin_snapshot(owner or None)['items']
        count = 0
        for item in items:
            meta = item['metadata']
            if not meta.get('pending_content_delete') or meta.get('ocr_deleted'):
                continue
            if category and not category_matches(meta, category):
                continue
            if kind in ('photo', 'text') and (meta.get('kind') == 'photo_ocr') != (kind == 'photo'):
                continue
            memory_action(path, {'action': 'delete_selected_content', 'user_id': item['user_id'],
                                 'memory_id': item['id'], 'confirmed': True})
            count += 1
        return {'ok': True, 'deleted_count': count}
    if not owner:
        raise ValueError("기억 ID가 필요합니다.")
    action = str(payload.get("action") or "")
    if action == 'search':
        query = str(payload.get('query') or '').strip()
        return handle_memory_command({'user_id': owner, 'prompt': '기억검색 ' + query}, path)
    if action == 'raw':
        return handle_memory_command({'user_id': owner, 'prompt': '기억내용 원본'}, path)
    if action == 'edit_text':
        category = payload.get('category', '')
        if not isinstance(category, str):
            raise ValueError('분류는 문자열로 입력하세요.')
        category_path = None
        if category:
            _, category_path = parse_categorized_memory(f'분류 {category} 내용')
            if category_path is None or '/'.join(category_path) != category:
                raise ValueError('분류는 공백 없는 한 단계 또는 상위/하위 두 단계로 입력하세요.')
        ExplicitMemoryStore(path).edit_text(owner, str(payload.get('memory_id') or ''),
                                           payload.get('content'), payload.get('expected_content'),
                                           change_category='category' in payload, category_path=category_path,
                                           expected_updated_at=payload.get('expected_updated_at'))
        return {'ok': True}
    if action == 'mark_content_deletion':
        ExplicitMemoryStore(path).mark_content_deletion(owner, str(payload.get('memory_id') or ''))
        return {'ok': True}
    if action == "delete_selected_content":
        if payload.get("confirmed") is not True:
            raise ValueError("선택 삭제를 확인하세요.")
        store = ExplicitMemoryStore(path)
        mid = payload.get("memory_id")
        item = next((row for row in store.list_for_user(owner, None) if row["id"] == mid), None)
        if not item or item["metadata"].get("ocr_deleted"):
            raise ValueError("삭제할 내용이 없습니다.")
        if item["metadata"].get("kind") == "photo_ocr":
            PhotoMemory(path).delete_ocr(owner, mid)
        else:
            store.delete(owner, mid)
        return {"ok": True}
    if action == "delete_photo_original":
        if payload.get("confirmed") is not True:
            raise ValueError("사진 원본 삭제를 먼저 확인하세요.")
        image = memory_photo(path, owner, payload.get("memory_id"))
        PhotoMemory(path).discard(owner, image.name)
        return {"ok": True, "response": "사진 원본만 삭제했습니다. OCR TXT와 기억은 유지됩니다."}
    if action == "remember":
        return handle_memory_command({"user_id": owner, "prompt": "기억해 " + str(payload.get("content") or "")}, path)
    if action in {"delete_confirm", "delete_cancel"}:
        verb = "확인" if action == "delete_confirm" else "취소"
        return handle_memory_command({"user_id": owner,
            "prompt": f"기억킬 {verb} {str(payload.get('token') or '')}"}, path)
    if action == "delete_preview":
        memory_id = str(payload.get("memory_id") or "").strip()
        query = "전체" if memory_id else str(payload.get("query") or "").strip()
        preview = ExplicitMemoryStore(path).preview_deletion(
            owner, query, memory_ids=[memory_id] if memory_id else None)
        blocks = [f"{i}. {item['content']}" for i, item in enumerate(preview["items"], 1)]
        response = ("다음 기억을 삭제할까요? 아직 삭제하지 않았습니다.\n\n" + "\n\n".join(blocks)
                    if blocks else "해당하는 기억이 없습니다.")
        if blocks:
            response += "\n사진 기억이 포함되면 해당 원본 파일과 OCR TXT도 함께 삭제됩니다."
        return {"ok": True, "response": response, "memory": {
            "action": "delete_preview", "count": len(blocks), "items": preview["items"],
            "confirmation_required": bool(blocks), "confirmation_token": preview["token"]}}
    raise ValueError("지원하지 않는 기억 작업입니다.")
