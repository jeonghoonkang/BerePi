"""Read-only model/GPU probes; never load a model or generate a prompt."""
from concurrent.futures import ThreadPoolExecutor


def summarize_candidates(items):
    total = len(items)
    connected = sum(item['model_ok'] for item in items)
    gpu_connected = sum(item['gpu_ok'] is True for item in items)
    gpu_failed = sum(item['gpu_ok'] is False for item in items)
    gpu_unknown = total - gpu_connected - gpu_failed
    model_status = 'all' if total and connected == total else 'partial' if connected else 'failed'
    gpu_status = ('all' if total and gpu_connected == total else 'partial' if gpu_connected
                  else 'failed' if gpu_failed else 'unknown')
    return {'ok': bool(total) and all(item['ok'] for item in items), 'model_ok': bool(total) and connected == total,
            'gpu_ok': True if total and gpu_connected == total else False if gpu_failed else None,
            'model_status': model_status, 'gpu_status': gpu_status,
            'model_connected': connected, 'total': total,
            'gpu_connected': gpu_connected, 'gpu_failed': gpu_failed, 'gpu_unknown': gpu_unknown,
            'message': f'자동 후보 모델 연결 {connected}/{total}',
            'gpu_message': f'GPU 정상 {gpu_connected} · 실패 {gpu_failed} · 미확인 {gpu_unknown}',
            'items': items}


def reported_gpu(health, selected=""):
    gpu = health.get("gpu")
    if isinstance(gpu, dict) and isinstance(gpu.get("available"), bool):
        return gpu["available"], str(gpu.get("message") or gpu.get("name") or "GPU backend")
    gpus = health.get("gpus")
    if isinstance(gpus, list) and gpus:
        selected = str(selected or "").lower()
        matches = [item for item in gpus if isinstance(item, dict) and (
            selected in ("", "auto", "all") or str(item.get("index", item.get("id", ""))).lower() == selected)]
        if not matches:
            return False, "선택한 GPU를 서버에서 찾지 못했습니다."
        healthy = [item for item in matches if item.get("available") is not False and item.get("status") not in ("error", "offline")]
        return bool(healthy), ", ".join(str(item.get("name") or item.get("id") or item.get("index")) for item in (healthy or matches))
    return None, "서버가 GPU 상태를 제공하지 않습니다."


def probe_target(target, requested_model, request_json, headers):
    openai = target.api_type in ("openai", "vllm")
    paths = ["/v1/models" if openai else "/api/tags", "/health"]
    if not openai:
        paths.append("/api/ps")
    def fetch(path):
        try:
            return {"ok": True, "data": request_json(target.base_url + path, timeout=2, headers=headers)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:300], "data": {}}
    with ThreadPoolExecutor(max_workers=3) as pool:
        values = dict(zip(paths, pool.map(fetch, paths)))
    listing = values[paths[0]]
    health = values["/health"]["data"]
    models = []
    source = listing["data"] if listing["ok"] else health
    if openai:
        models = [item.get("id") for item in source.get("data", []) if isinstance(item, dict) and item.get("id")]
    if not models:
        for item in source.get("models", []):
            name = item if isinstance(item, str) else item.get("name") or item.get("model") if isinstance(item, dict) else None
            if name:
                models.append(name)
    model = requested_model or target.model or (models[0] if models else "")
    def same(left, right):
        if openai:
            return left == right
        return (left if ":" in left else left + ":latest") == (right if ":" in right else right + ":latest")
    model_ok = bool(model and any(same(model, item) for item in models))
    gpu_ok, gpu_message = reported_gpu(health, target.selected_gpu)
    if gpu_ok is None and not openai:
        running = values["/api/ps"]["data"].get("models", [])
        loaded = [item for item in running if isinstance(item, dict) and same(model, str(item.get("name") or item.get("model") or ""))]
        if loaded:
            allocated = loaded[0].get("size_vram")
            if isinstance(allocated, (int, float)):
                gpu_ok = allocated > 0
                gpu_message = f"선택 모델 GPU 적재 {allocated / 1024**3:.2f} GiB" if gpu_ok else "선택 모델이 CPU에 적재되어 있습니다."
        else:
            gpu_message = "모델 미적재 또는 GPU 정보 미제공 · GPU 연결 미확인"
    message = f"{target.name} · {model}" if model_ok else listing.get("error") or f"모델을 찾지 못했습니다: {model or '(미설정)'}"
    return {"ok": model_ok and gpu_ok is True, "model_ok": model_ok, "gpu_ok": gpu_ok,
            "model": model, "message": message, "gpu_message": gpu_message,
            "target_id": target.id, "available_targets": len(models)}
