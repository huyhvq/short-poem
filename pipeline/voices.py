"""Quản lý danh mục **Giọng** (`presets/voices.yaml`) và file WAV audition mẫu (ADR-0011).

Cho phép thêm/cập nhật giọng kèm `f0_band` với atomic write và kiểm tra file mẫu
`audition/<voice_id>.wav` để UI phát nghe thử ở mức giá 0đ.
"""
from __future__ import annotations

import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import quote

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_VOICES_PATH = REPO_ROOT / "presets" / "voices.yaml"
DEFAULT_AUDITION_DIR = REPO_ROOT / "audition"
_VOICES_LOCK = threading.Lock()
_SAFE_VOICE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


def validate_voice_id(voice_id: str) -> str:
    cleaned = str(voice_id or "").strip()
    if not cleaned or ".." in cleaned or not _SAFE_VOICE_ID_RE.match(cleaned):
        raise ValueError(f"voice_id không hợp lệ: {voice_id!r}")
    return cleaned


def validate_f0_band(band: Any) -> list[int]:
    if not isinstance(band, (list, tuple)) or len(band) != 2:
        raise ValueError("f0_band phải là cặp [min_hz, max_hz]")
    try:
        lo = int(round(float(band[0])))
        hi = int(round(float(band[1])))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"f0_band phải là số: {band!r}") from exc
    if lo < 50 or hi > 600 or lo >= hi:
        raise ValueError(f"f0_band không hợp lệ (cần 50 <= min < max <= 600): [{lo}, {hi}]")
    return [lo, hi]


def load_voices_data(path: Path | str | None = None) -> dict[str, Any]:
    p = Path(path) if path is not None else DEFAULT_VOICES_PATH
    if not p.exists():
        return {"selected": "", "voices": []}
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, Mapping):
        raise ValueError(f"file voices không hợp lệ: {p}")
    voices = [dict(v) for v in (raw.get("voices") or []) if isinstance(v, Mapping)]
    selected = str(raw.get("selected") or (voices[0].get("voice_id") if voices else "") or "")
    return {"selected": selected, "voices": voices}


def upsert_voice_entry(
    entry: Mapping[str, Any],
    *,
    path: Path | str | None = None,
    default_model: str = "gemini-3.8-flash-tts",
    select: bool = False,
) -> dict[str, Any]:
    """Thêm mới hoặc cập nhật 1 **Giọng** trong `presets/voices.yaml` (atomic write)."""
    p = Path(path) if path is not None else DEFAULT_VOICES_PATH
    voice_id = validate_voice_id(str(entry.get("voice_id") or ""))
    label = " ".join(str(entry.get("label") or "").strip().split())
    if not label:
        raise ValueError("label không được rỗng")
    f0_band = validate_f0_band(entry.get("f0_band"))

    clean_entry: dict[str, Any] = {
        "provider": str(entry.get("provider") or "gemini").strip() or "gemini",
        "model": str(entry.get("model") or default_model).strip() or default_model,
        "voice_id": voice_id,
        "label": label,
        "f0_band": f0_band,
    }
    gender = str(entry.get("gender") or "").strip()
    pitch = str(entry.get("pitch") or "").strip()
    notes = str(entry.get("notes") or "").strip()
    if gender:
        clean_entry["gender"] = gender
    if pitch:
        clean_entry["pitch"] = pitch
    if notes:
        clean_entry["notes"] = notes

    with _VOICES_LOCK:
        current = load_voices_data(p)
        voices: list[dict[str, Any]] = list(current.get("voices") or [])
        replaced = False
        for idx, existing in enumerate(voices):
            if existing.get("voice_id") == voice_id:
                merged = dict(existing)
                merged.update(clean_entry)
                voices[idx] = merged
                replaced = True
                break
        if not replaced:
            voices.append(clean_entry)

        selected = voice_id if (select or not current.get("selected")) else current["selected"]
        data = {"selected": selected, "voices": voices}
        dumped = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
        header = "# Phase 2 — danh mục Giọng cho Bài thơ & Dẫn thơ kèm f0_band (ADR-0011).\n"

        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(p.parent), prefix=f".{p.stem}-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(header + dumped)
            os.replace(tmp_name, p)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    return data


def decorate_voices_payload(
    voices_data: Mapping[str, Any],
    *,
    selected_voice: str,
    audition_dir: Path | str,
) -> dict[str, Any]:
    """Trả payload `voices` kèm cờ `sample_available` và `sample_url` cho UI."""
    aud_dir = Path(audition_dir)
    out: list[dict[str, Any]] = []
    for raw in voices_data.get("voices") or []:
        entry = dict(raw)
        vid = str(entry.get("voice_id") or "")
        sample_exists = bool(vid) and (aud_dir / f"{vid}.wav").is_file()
        entry["sample_available"] = sample_exists
        if sample_exists:
            entry["sample_url"] = f"/api/voices/samples/{quote(vid)}.wav"
        else:
            entry.pop("sample_url", None)
        out.append(entry)
    return {
        "selected": selected_voice or str(voices_data.get("selected") or ""),
        "voices": out,
    }


def resolve_voice_sample_file(audition_dir: Path | str, filename: str) -> Path:
    """Resolve file WAV mẫu an toàn trong `audition_dir` (chặn path traversal)."""
    if (
        not filename
        or "\x00" in filename
        or "/" in filename
        or "\\" in filename
        or ".." in filename
        or not filename.lower().endswith(".wav")
    ):
        raise ValueError("tên file mẫu giọng không hợp lệ")
    voice_id = validate_voice_id(filename[:-4])
    aud_dir = Path(audition_dir).resolve()
    target = (aud_dir / f"{voice_id}.wav").resolve()
    if target.parent != aud_dir:
        raise ValueError("tên file mẫu giọng không hợp lệ")
    if not target.is_file():
        raise FileNotFoundError(f"chưa có mẫu giọng {voice_id!r}")
    return target
