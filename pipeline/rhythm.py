"""Preset nhịp — dữ liệu Nhịp/Ngắt/Nghỉ dòng/Nghỉ khổ cho từng Thể thơ.

Nguồn dữ liệu là `presets/rhythm.yaml` (GLOSSARY: **Preset nhịp**). Module này chỉ đọc
YAML, không đọc `pipeline/config.py` và không cần provider/API key.

Quy ước vị trí:
- `caesura` lưu vị trí **Ngắt** 1-based: Ngắt nằm *sau* Tiếng thứ N của Dòng.
- Khóa số là số Tiếng của Dòng; khóa `"*"` áp cho mọi độ dài (dùng cho tự do).
- `caesura_positions()` trả tuple đã lọc: bỏ vị trí <= 0 hoặc >= số Tiếng của Dòng.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RHYTHM_PATH = REPO_ROOT / "presets" / "rhythm.yaml"
PAUSE_KINDS = ("ngat", "nghi_dong", "nghi_kho")


def _normalize_caesura(raw: Mapping[str, Any] | None) -> dict[str, dict[str, tuple[int, ...]]]:
    """Chuẩn hoá key YAML (int hoặc str) về str và value về tuple int."""
    out: dict[str, dict[str, tuple[int, ...]]] = {}
    for meter, table in (raw or {}).items():
        if not table:
            out[str(meter)] = {}
            continue
        positions: dict[str, tuple[int, ...]] = {}
        for key, value in table.items():
            positions[str(key)] = tuple(int(p) for p in (value or ()))
        out[str(meter)] = positions
    return out


def _normalize_pause_seconds(raw: Mapping[str, Any] | None) -> dict[str, float]:
    out = {kind: float((raw or {}).get(kind, 0.0)) for kind in PAUSE_KINDS}
    return out


@dataclass(frozen=True)
class RhythmPreset:
    """Một **Preset nhịp** đã load, dùng được trực tiếp trong `normalize()`."""

    name: str
    label: str
    caesura: dict[str, dict[str, tuple[int, ...]]] = field(default_factory=dict)
    pause_seconds: dict[str, float] = field(default_factory=dict)

    def caesura_positions(self, meter: str, n_syllables: int) -> tuple[int, ...]:
        """Vị trí **Ngắt** (1-based, sau Tiếng thứ N) cho một Dòng."""
        table = self.caesura.get(meter, {})
        positions = table.get(str(n_syllables))
        if positions is None:
            positions = table.get("*")
        if not positions:
            return ()
        return tuple(p for p in positions if 0 < p < n_syllables)

    @classmethod
    def from_dict(
        cls,
        name: str,
        data: Mapping[str, Any],
        *,
        label: str | None = None,
    ) -> "RhythmPreset":
        """Dựng preset từ dict (dùng khi gọi `normalize(rhythm={...})`)."""
        return cls(
            name=name,
            label=label or str(data.get("label") or name),
            caesura=_normalize_caesura(data.get("caesura")),
            pause_seconds=_normalize_pause_seconds(data.get("pause_seconds")),
        )


@dataclass(frozen=True)
class RhythmBook:
    """Toàn bộ file preset nhịp: preset đang chọn + các preset có tên."""

    selected: str
    presets: dict[str, RhythmPreset] = field(default_factory=dict)

    def get(self, name: str | None = None) -> RhythmPreset:
        key = name or self.selected
        try:
            return self.presets[key]
        except KeyError:
            raise KeyError(
                f"không có Preset nhịp {key!r} (đã có: {sorted(self.presets)})"
            ) from None


def load_rhythm_book(path: Path | str | None = None) -> RhythmBook:
    """Đọc `presets/rhythm.yaml` (hoặc file chỉ định) thành `RhythmBook`."""
    p = Path(path) if path is not None else DEFAULT_RHYTHM_PATH
    if not p.exists():
        raise FileNotFoundError(f"thiếu Preset nhịp: {p}")
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    presets = {
        str(name): RhythmPreset.from_dict(str(name), data or {})
        for name, data in (raw.get("presets") or {}).items()
    }
    if not presets:
        raise ValueError(f"Preset nhịp rỗng: {p}")
    selected = str(raw.get("selected") or next(iter(presets)))
    return RhythmBook(selected=selected, presets=presets)


def load_rhythm_preset(name: str | None = None, path: Path | str | None = None) -> RhythmPreset:
    """Load một preset theo tên; `None` dùng preset `selected` trong YAML."""
    return load_rhythm_book(path).get(name)
