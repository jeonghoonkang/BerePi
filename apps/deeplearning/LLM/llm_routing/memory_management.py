"""Authenticated UI helpers for the same store used by Korean memory commands."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from memory_commands import handle_memory_command, memory_owner
from reliable_layer.memory import ExplicitMemoryStore

MEMORY_PAGE_SIZE = 25


def memory_page(path: Path, owner: str, page: int = 1, *, browse=False) -> dict[str, Any]:
    if not browse and not owner.strip():
        raise ValueError("기억 ID가 필요합니다.")
    store = ExplicitMemoryStore(path)
    snapshot = store.admin_snapshot(owner.strip() or None) if browse else store.snapshot_for_user(owner)
    items = snapshot.pop("items")
    pages = max(1, (len(items) + MEMORY_PAGE_SIZE - 1) // MEMORY_PAGE_SIZE)
    page = max(1, min(page, pages))
    offset = (page - 1) * MEMORY_PAGE_SIZE
    return {"ok": True, **snapshot, "user_id": owner, "page": page, "total_pages": pages,
            "page_size": MEMORY_PAGE_SIZE, "total_count": len(items),
            "total_bytes": sum(file["bytes"] for file in snapshot["files"]),
            "items": [{**item, "number": len(items) - offset - i}
                      for i, item in enumerate(items[offset:offset + MEMORY_PAGE_SIZE])]}


def memory_action(path: Path, payload: dict[str, Any]) -> dict[str, Any]:
    owner = memory_owner(payload)
    if not owner:
        raise ValueError("기억 ID가 필요합니다.")
    action = str(payload.get("action") or "")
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
        return {"ok": True, "response": response, "memory": {
            "action": "delete_preview", "count": len(blocks), "items": preview["items"],
            "confirmation_required": bool(blocks), "confirmation_token": preview["token"]}}
    raise ValueError("지원하지 않는 기억 작업입니다.")
