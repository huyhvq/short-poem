"""Dựng payload Job cho API: manifest + URL file (không mutate manifest đã lưu).

Manifest vẫn là source of truth; URL chỉ là view cho UI nên không ghi ngược vào đĩa.
"""
from __future__ import annotations

from typing import Any


def files_url(job_id: str, filename: str) -> str:
    return f"/api/jobs/{job_id}/files/{filename}"


def enrich_job_payload(job_id: str, manifest: dict[str, Any]) -> dict[str, Any]:
    """Trả bản copy của manifest kèm `urls` và `audio_url` cho từng Take."""
    payload = dict(manifest)
    payload["takes"] = [dict(take) for take in manifest.get("takes") or []]

    urls = {
        "self": f"/api/jobs/{job_id}",
        "events": f"/api/jobs/{job_id}/events",
    }
    final = manifest.get("final") or {}
    if isinstance(final, dict) and final.get("wav"):
        urls["final_wav"] = files_url(job_id, str(final["wav"]))
    if isinstance(final, dict) and final.get("mp3"):
        urls["final_mp3"] = files_url(job_id, str(final["mp3"]))
    intro = manifest.get("intro") or {}
    if isinstance(intro, dict) and intro.get("audio"):
        urls["intro"] = files_url(job_id, str(intro["audio"]))
    payload["urls"] = urls

    for take in payload["takes"]:
        if take.get("audio"):
            take["audio_url"] = files_url(job_id, str(take["audio"]))
    return payload
