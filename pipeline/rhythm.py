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

GEMINI_PAUSE_TAGS: tuple[str, ...] = ("<short pause>", "<long pause>")
GEMINI_VOCAL_TAGS: tuple[str, ...] = (
    "<breath>",
    "<sigh>",
    "<gasp>",
    "<laugh>",
    "<cough>",
    "<throat-clearing>",
    "<yawn>",
    "<snort>",
)
GEMINI_MARKUP_TAGS: tuple[str, ...] = GEMINI_PAUSE_TAGS + GEMINI_VOCAL_TAGS
_MARKUP_TAG_MAP: dict[str, str] = {
    tag[1:-1].lower(): tag for tag in GEMINI_MARKUP_TAGS
}


def normalize_markup_tag(raw: Any) -> str:
    """Chuẩn hoá một Gemini TTS inline markup tag sang `<...>` hoặc raise ValueError."""
    text = " ".join(str(raw or "").strip().split()).lower()
    if text.startswith("<") and text.endswith(">"):
        text = text[1:-1].strip()
    if text in _MARKUP_TAG_MAP:
        return _MARKUP_TAG_MAP[text]
    raise ValueError(f"Markup tag không được Gemini TTS hỗ trợ: {raw!r}")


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


def _normalize_line_caesura(raw: Mapping[Any, Any] | None) -> dict[int, tuple[int, ...]]:
    """Chuẩn hoá ngắt theo từng Dòng (0-based line_index -> tuple vị trí 1-based)."""
    out: dict[int, tuple[int, ...]] = {}
    for line_key, positions in (raw or {}).items():
        idx = int(line_key)
        if idx < 0:
            continue
        out[idx] = tuple(sorted({int(p) for p in (positions or ()) if int(p) > 0}))
    return out


def _normalize_line_tags(
    raw: Mapping[Any, Any] | None,
) -> dict[int, tuple[tuple[int, str], ...]]:
    """Chuẩn hoá inline Gemini markup tags theo Dòng: line_index -> ((position, '<tag>'), ...)."""
    out: dict[int, tuple[tuple[int, str], ...]] = {}
    for line_key, items in (raw or {}).items():
        idx = int(line_key)
        if idx < 0:
            continue
        parsed: list[tuple[int, str]] = []
        for item in items or ():
            if isinstance(item, Mapping):
                pos = int(item.get("position", 0))
                tag = normalize_markup_tag(item.get("tag"))
            elif isinstance(item, (tuple, list)) and len(item) == 2:
                pos = int(item[0])
                tag = normalize_markup_tag(item[1])
            else:
                raise ValueError(f"line_tags item không hợp lệ ở dòng {idx}: {item!r}")
            if pos < 0:
                continue
            pair = (pos, tag)
            if pair not in parsed:
                parsed.append(pair)
        if parsed:
            parsed.sort(key=lambda pair: (pair[0], 0 if pair[1] in GEMINI_PAUSE_TAGS else 1, pair[1]))
            out[idx] = tuple(parsed)
    return out


@dataclass(frozen=True)
class RhythmPreset:
    """Một **Preset nhịp** đã load, dùng được trực tiếp trong `normalize()`."""

    name: str
    label: str
    caesura: dict[str, dict[str, tuple[int, ...]]] = field(default_factory=dict)
    pause_seconds: dict[str, float] = field(default_factory=dict)
    line_caesura: dict[int, tuple[int, ...]] = field(default_factory=dict)
    line_tags: dict[int, tuple[tuple[int, str], ...]] = field(default_factory=dict)

    def caesura_positions(
        self, meter: str, n_syllables: int, *, line_index: int | None = None
    ) -> tuple[int, ...]:
        """Vị trí **Ngắt** (1-based, sau Tiếng thứ N) cho một Dòng."""
        if line_index is not None and line_index in self.line_caesura:
            return tuple(p for p in self.line_caesura[line_index] if 0 < p < n_syllables)
        table = self.caesura.get(meter, {})
        positions = table.get(str(n_syllables))
        if positions is None:
            positions = table.get("*")
        if not positions:
            return ()
        return tuple(p for p in positions if 0 < p < n_syllables)

    def line_tag_items(
        self, n_syllables: int, *, line_index: int
    ) -> tuple[tuple[int, str], ...]:
        """Các inline markup tag `(position, tag)` hợp lệ trên Dòng (0 <= pos <= n_syllables)."""
        return tuple(
            (pos, tag)
            for pos, tag in self.line_tags.get(line_index, ())
            if 0 <= pos <= n_syllables
        )

    def to_dict(self) -> dict[str, Any]:
        """Xuất dạng JSON-friendly để lưu manifest hoặc gửi qua API/UI."""
        payload: dict[str, Any] = {
            "name": self.name,
            "label": self.label,
            "caesura": {
                meter: {key: list(values) for key, values in table.items()}
                for meter, table in self.caesura.items()
            },
            "pause_seconds": dict(self.pause_seconds),
        }
        if self.line_caesura:
            payload["line_caesura"] = {
                str(idx): list(pos) for idx, pos in sorted(self.line_caesura.items())
            }
        if self.line_tags:
            payload["line_tags"] = {
                str(idx): [{"position": pos, "tag": tag} for pos, tag in tags]
                for idx, tags in sorted(self.line_tags.items())
            }
        return payload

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
            line_caesura=_normalize_line_caesura(data.get("line_caesura")),
            line_tags=_normalize_line_tags(data.get("line_tags")),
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
