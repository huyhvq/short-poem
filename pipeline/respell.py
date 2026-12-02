"""Quản lý từ điển Respell 2 tầng (Global + theo Job) và hợp nhất quy tắc.

Global mặc định lưu ở `presets/respell.yaml` để Web UI và CLI dùng chung.
Tầng theo **Job** ghi đè cùng từ khoá (không phân biệt hoa/thường); nếu đặt
`target` trùng với `source`, quy tắc Global tương ứng sẽ bị tắt riêng cho Job đó.
"""
from __future__ import annotations

import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Mapping

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RESPELL_PATH = REPO_ROOT / "presets" / "respell.yaml"
_RESPELL_LOCK = threading.Lock()


def validate_respell_entries(entries: Mapping[str, Any] | None) -> dict[str, str]:
    """Chuẩn hoá và kiểm tra hợp lệ map `source -> target`."""
    if entries is None:
        return {}
    if not isinstance(entries, Mapping):
        raise ValueError("respell phải là object dạng {từ_gốc: đọc_thành}")

    clean: dict[str, str] = {}
    seen_casefold: dict[str, str] = {}
    for raw_key, raw_val in entries.items():
        if not isinstance(raw_key, str) or not isinstance(raw_val, str):
            raise ValueError("mọi cặp respell phải là chuỗi")
        source = " ".join(raw_key.strip().split())
        target = " ".join(raw_val.strip().split())
        if not source or not target:
            raise ValueError(f"cặp respell không được rỗng: {raw_key!r} -> {raw_val!r}")
        folded = source.casefold()
        if folded in seen_casefold:
            prev = seen_casefold[folded]
            del clean[prev]
        seen_casefold[folded] = source
        clean[source] = target
    return clean


def load_global_respell(path: Path | str | None = None) -> dict[str, str]:
    """Đọc map Respell Global từ YAML; thiếu file trả dict rỗng."""
    p = Path(path) if path is not None else DEFAULT_RESPELL_PATH
    if not p.exists():
        return {}
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, Mapping):
        raise ValueError(f"file respell không hợp lệ: {p}")
    entries = raw.get("entries") if "entries" in raw else raw
    if entries is None:
        return {}
    return validate_respell_entries(entries)


def save_global_respell(
    entries: Mapping[str, Any], path: Path | str | None = None
) -> dict[str, str]:
    """Ghi atomic cấu hình Respell Global ra YAML và trả map đã chuẩn hoá."""
    p = Path(path) if path is not None else DEFAULT_RESPELL_PATH
    clean = validate_respell_entries(entries)
    payload = yaml.safe_dump({"entries": clean}, allow_unicode=True, sort_keys=False)
    header = (
        "# Respell dùng chung (Global) cho Console UI và CLI (ADR-0011).\n"
        "# Cặp source -> target; tầng theo Job có thể ghi đè hoặc đặt target = source để tắt riêng.\n"
    )
    with _RESPELL_LOCK:
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(p.parent), prefix=f".{p.stem}-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(header + payload)
            os.replace(tmp_name, p)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    return clean


def merge_respell_maps(
    global_map: Mapping[str, str] | None,
    job_map: Mapping[str, str] | None,
    *,
    apply_global: bool = True,
) -> dict[str, str]:
    """Hợp nhất Global + Job; `target == source` ở tầng Job sẽ tắt rule Global tương ứng."""
    merged: dict[str, str] = {}
    folded_key: dict[str, str] = {}

    if apply_global and global_map:
        for source, target in validate_respell_entries(global_map).items():
            folded = source.casefold()
            merged[source] = target
            folded_key[folded] = source

    if job_map:
        for source, target in validate_respell_entries(job_map).items():
            folded = source.casefold()
            existing = folded_key.pop(folded, None)
            if existing is not None:
                merged.pop(existing, None)
            if target.casefold() == folded:
                # Ngoại lệ theo bài: giữ nguyên từ gốc, không áp quy tắc Global.
                continue
            merged[source] = target
            folded_key[folded] = source

    return merged
