"""Cache content-addressed theo take_id (ADR-0001).

Lưu PCM canonical (raw, 24 kHz mono 16-bit) + metadata JSON. WAV/MP3 chỉ là export.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .types import AudioResult, Cost


def take_id(
    provider: str,
    model: str,
    voice: str,
    style: str | None,
    text: str,
    options: dict[str, Any],
    index: int,
    nonce: str,
) -> str:
    payload = {
        "provider": provider,
        "model": model,
        "voice": voice,
        "style": style,
        "text": text,
        "options": options,
        "index": index,
        "nonce": nonce,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class TTSCache:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _pcm_path(self, tid: str) -> Path:
        return self.root / f"{tid}.pcm"

    def _meta_path(self, tid: str) -> Path:
        return self.root / f"{tid}.json"

    def get(self, tid: str) -> AudioResult | None:
        pcm_path = self._pcm_path(tid)
        meta_path = self._meta_path(tid)
        if not pcm_path.exists() or not meta_path.exists():
            return None
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        cost = Cost(**meta["cost"])
        return AudioResult(
            audio=pcm_path.read_bytes(),
            format="pcm",
            sample_rate=meta["sample_rate"],
            channels=meta["channels"],
            sampwidth=meta["sampwidth"],
            duration_s=meta["duration_s"],
            cost=cost,
            request_id=meta.get("request_id", ""),
            raw=meta.get("raw", {}),
        )

    def put(self, tid: str, result: AudioResult) -> None:
        self._pcm_path(tid).write_bytes(result.audio)
        meta = {
            "sample_rate": result.sample_rate,
            "channels": result.channels,
            "sampwidth": result.sampwidth,
            "duration_s": result.duration_s,
            "cost": {
                "usd": result.cost.usd,
                "source": result.cost.source,
                "input_tokens": result.cost.input_tokens,
                "output_tokens": result.cost.output_tokens,
                "detail": result.cost.detail,
            },
            "request_id": result.request_id,
            "raw": result.raw,
        }
        self._meta_path(tid).write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8"
        )
