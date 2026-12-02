"""Cache content-addressed theo slot & chất lượng (ADR-0001).

Lưu PCM canonical (raw, 24 kHz mono 16-bit) + metadata JSON (kèm transcript ASR nếu có).
Chỉ các **Take** đạt chuẩn (`not hard_fail` và `not unscored`) mới được commit sau Score;
**Dẫn thơ** và mẫu audition được cache ngay theo nội dung.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from .types import AudioResult, Cost

CACHE_SCHEMA_VERSION = 2


def _hash_payload(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def take_id(
    provider: str,
    model: str,
    voice: str,
    style: str | None,
    text: str,
    options: dict[str, Any],
    index: int,
    nonce: str = "",  # giữ signature tương thích; không băm vào khóa cache (ADR-0001)
) -> str:
    del nonce
    return _hash_payload(
        {
            "kind": "take",
            "schema": CACHE_SCHEMA_VERSION,
            "provider": provider,
            "model": model,
            "voice": voice,
            "style": style,
            "text": text,
            "options": options,
            "slot_index": index,
        }
    )


def intro_cache_id(
    provider: str,
    model: str,
    voice: str,
    style: str | None,
    text: str,
) -> str:
    return "intro-" + _hash_payload(
        {
            "kind": "intro",
            "schema": CACHE_SCHEMA_VERSION,
            "provider": provider,
            "model": model,
            "voice": voice,
            "style": style,
            "text": text,
        }
    )


def audition_cache_id(
    provider: str,
    model: str,
    voice: str,
    style: str | None,
    sample: str,
) -> str:
    return "audition-" + _hash_payload(
        {
            "kind": "audition",
            "schema": CACHE_SCHEMA_VERSION,
            "provider": provider,
            "model": model,
            "voice": voice,
            "style": style,
            "sample": sample,
        }
    )


class TTSCache:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _pcm_path(self, tid: str) -> Path:
        return self.root / f"{tid}.pcm"

    def _meta_path(self, tid: str) -> Path:
        return self.root / f"{tid}.json"

    def get_entry(self, tid: str) -> tuple[AudioResult, dict[str, Any] | None] | None:
        pcm_path = self._pcm_path(tid)
        meta_path = self._meta_path(tid)
        if not pcm_path.exists() or not meta_path.exists():
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        cost = Cost(**meta["cost"])
        audio = AudioResult(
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
        transcript = meta.get("transcript")
        return audio, (transcript if isinstance(transcript, dict) else None)

    def get(self, tid: str) -> AudioResult | None:
        entry = self.get_entry(tid)
        return entry[0] if entry is not None else None

    def put(
        self,
        tid: str,
        result: AudioResult,
        *,
        transcript: dict[str, Any] | None = None,
    ) -> None:
        self._pcm_path(tid).write_bytes(result.audio)
        meta: dict[str, Any] = {
            "schema": CACHE_SCHEMA_VERSION,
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
        if transcript is not None:
            meta["transcript"] = transcript
        self._meta_path(tid).write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8"
        )


def clean_legacy_cache(root: Path | str) -> tuple[int, int]:
    """Xoá entry cache cũ (thiếu `schema >= 2`) hoặc file `.pcm`/`.json` mồ côi. Trả (số file xoá, bytes giải phóng)."""
    root_path = Path(root)
    if not root_path.exists():
        return 0, 0

    removed_files = 0
    freed_bytes = 0
    pcm_stems = {p.stem for p in root_path.glob("*.pcm")}
    json_stems = {p.stem for p in root_path.glob("*.json")}

    def _unlink(p: Path) -> None:
        nonlocal removed_files, freed_bytes
        try:
            size = p.stat().st_size
            p.unlink()
            removed_files += 1
            freed_bytes += size
        except OSError:
            pass

    for stem in pcm_stems ^ json_stems:
        for ext in (".pcm", ".json"):
            target = root_path / f"{stem}{ext}"
            if target.exists():
                _unlink(target)

    for meta_path in list(root_path.glob("*.json")):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            meta = {}
        if int(meta.get("schema") or 0) < CACHE_SCHEMA_VERSION:
            pcm_path = root_path / f"{meta_path.stem}.pcm"
            _unlink(meta_path)
            if pcm_path.exists():
                _unlink(pcm_path)

    return removed_files, freed_bytes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="short-poem-cache", description="Quản lý cache TTS (ADR-0001)."
    )
    parser.add_argument("--root", default="cache", help="thư mục cache")
    parser.add_argument(
        "--clean",
        action="store_true",
        help="xoá cache cũ (trước schema v2) và file mồ côi",
    )
    args = parser.parse_args(argv)
    if args.clean:
        count, freed = clean_legacy_cache(args.root)
        print(f"Đã xoá {count} file cache cũ/mồ côi ({freed} bytes).")
        return 0
    root = Path(args.root)
    entries = len(list(root.glob("*.json"))) if root.exists() else 0
    print(f"cache_dir={root} entries={entries}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
