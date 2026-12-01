"""SSE events cho tiến trình từng stage của một **Job**.

Mỗi event là JSON một dòng `data: <json>\\n\\n`. Event được phát khi payload thay
đổi; stream kết thúc khi worker ghi `worker_finished` (event cuối `stage="job"`).
"""
from __future__ import annotations

import asyncio
import json
from typing import AsyncIterator

from ..jobstore import STAGES, JobStore

STAGE_ORDER = (*STAGES, "job")
TERMINAL_STAGE_STATUSES = ("done", "failed", "skipped")


def _cost_usd(manifest: dict) -> float:
    return float((manifest.get("cost") or {}).get("total") or 0.0)


def _stage_event(manifest: dict, name: str) -> dict:
    stages = manifest.get("stages") or {}
    stage = stages.get(name) or {}
    status = stage.get("status") or "pending"
    if name == "takes":
        takes = manifest.get("takes") or []
        total = manifest.get("takes_requested") or max(1, len(takes))
        done = len(takes)
    else:
        total = 1
        done = 1 if status in TERMINAL_STAGE_STATUSES else 0
    error = stage.get("error")
    return {
        "stage": name,
        "status": status,
        "done": done,
        "total": total,
        "msg": error or "",
        "cost_usd": _cost_usd(manifest),
        "error": error,
        "state": manifest.get("state"),
        "job_id": manifest.get("job_id"),
    }


def _job_event(manifest: dict) -> dict:
    errors = manifest.get("errors") or []
    last_error = errors[-1].get("message") if errors else None
    finished = bool(manifest.get("worker_finished"))
    raw_state = manifest.get("state")
    status = (
        raw_state
        if finished
        else ("queued" if raw_state == "queued" else "running")
    )
    return {
        "stage": "job",
        "status": status,
        "done": 1 if finished else 0,
        "total": 1,
        "msg": "",
        "cost_usd": _cost_usd(manifest),
        "error": last_error,
        "state": status,
        "job_id": manifest.get("job_id"),
    }


def events_for(manifest: dict) -> list[dict]:
    """Toàn bộ event hiện tại theo thứ tự stage, kết thúc bằng `job`."""
    return [_stage_event(manifest, name) for name in STAGES] + [_job_event(manifest)]


def _serialize(event: dict) -> str:
    return json.dumps(event, ensure_ascii=False, sort_keys=True)


async def event_stream(
    store: JobStore,
    *,
    poll_interval_s: float = 0.2,
    max_idle_s: float = 600.0,
) -> AsyncIterator[str]:
    """Yield SSE frames cho tới khi Job render xong hoặc idle quá lâu."""
    last_seen: dict[str, str] = {}
    last_emitted_stage: str | None = None
    idle_s = 0.0
    while True:
        manifest = store.read()
        for event in events_for(manifest):
            stage = event["stage"]
            serialized = _serialize(event)
            if last_seen.get(stage) == serialized:
                continue
            last_seen[stage] = serialized
            last_emitted_stage = stage
            idle_s = 0.0
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

        if manifest.get("worker_finished"):
            # Event cuối của stream luôn là `job`, kể cả khi state không đổi ở
            # lần poll cuối (các stage khác vừa xong).
            if last_emitted_stage != "job":
                job_event = _job_event(manifest)
                yield f"data: {json.dumps(job_event, ensure_ascii=False)}\n\n"
            return
        if idle_s >= max_idle_s:
            error_event = {
                "stage": "job",
                "status": manifest.get("state"),
                "done": 0,
                "total": 1,
                "msg": f"stream idle quá {max_idle_s:g}s",
                "cost_usd": _cost_usd(manifest),
                "error": f"stream idle quá {max_idle_s:g}s",
                "state": manifest.get("state"),
                "job_id": manifest.get("job_id"),
            }
            yield f"data: {json.dumps(error_event, ensure_ascii=False)}\n\n"
            return

        await asyncio.sleep(poll_interval_s)
        idle_s += poll_interval_s
