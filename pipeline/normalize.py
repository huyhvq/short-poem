"""Normalize — chuẩn hoá Bài thơ thành Văn bản đọc + Pause plan (tất định, không LLM).

Quy tắc theo spec §Normalize và ADR-0002/0006/0007:
- NFC, gộp whitespace, giữ dấu câu người dùng; không tự thêm `.`/`?`/`!` cuối mỗi Dòng.
- `<short pause>` cuối Dòng, `<long pause>` cuối Khổ; chỉ thêm dấu kết bài ở Dòng cuối.
- Nhận Thể thơ từ số Tiếng: lục bát (6–8), thất ngôn (7), tự do.
- Ngắt trong Dòng theo **Preset nhịp** (`presets/rhythm.yaml`, xem `pipeline.rhythm`).
- **Nhấn** mặc định là Tiếng cuối mỗi Dòng, viết HOA trong Văn bản đọc; span tường minh
  (`EmphasisSpan`) thay thế mặc định trên đúng Dòng đó.
- **Respell** chỉ áp lên Văn bản đọc; Văn bản gốc (`original_text`) giữ nguyên.
- spell_numbers() chạy trước khi TTS; số không xử lý được đưa vào warnings.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence

from .rhythm import RhythmPreset, load_rhythm_preset
from .spell import spell_numbers
from .types import EmphasisSpan, LineInfo, NormalizeResult, PauseEvent, TTSCapabilities

# Ước lượng thời lượng: giây/Tiếng (nằm trong khoảng 0.38–0.52 s/Tiếng).
ESTIMATED_SECONDS_PER_SYLLABLE = 0.45

FINAL_PUNCT = ".!?…"


def _has_letter(s: str) -> bool:
    return any(ch.isalpha() for ch in s)


def syllable_tokens(line: str) -> list[str]:
    return [t for t in line.split() if _has_letter(t)]


def count_syllables(line: str) -> int:
    return len(syllable_tokens(line))


def detect_meter(counts: list[int]) -> str:
    if not counts:
        return "tu_do"
    if all(c == 7 for c in counts):
        return "that_ngon"
    if len(counts) >= 2 and all(c == (6 if i % 2 == 0 else 8) for i, c in enumerate(counts)):
        return "luc_bat"
    return "tu_do"


def _coerce_rhythm(rhythm: RhythmPreset | Mapping | str | None) -> RhythmPreset:
    """Nhận preset đã load, tên preset, hoặc dict; mặc định là preset `selected`."""
    if rhythm is None:
        return load_rhythm_preset()
    if isinstance(rhythm, RhythmPreset):
        return rhythm
    if isinstance(rhythm, str):
        return load_rhythm_preset(rhythm)
    if isinstance(rhythm, Mapping):
        name = str(rhythm.get("name") or "custom")
        return RhythmPreset.from_dict(name, rhythm)
    raise TypeError(f"rhythm phải là RhythmPreset/dict/tên preset, nhận {type(rhythm)!r}")


def _add_final_punctuation(text: str) -> str:
    if text and text[-1] not in FINAL_PUNCT:
        return text + "."
    return text


def apply_respell(text: str, mapping: dict[str, str] | None) -> str:
    """Đổi cách viết một Từ trong Văn bản đọc (không đổi Văn bản gốc). Map rỗng ở Phase 1.

    Không phân biệt hoa/thường để **Respell** vẫn khớp Từ ở cuối **Dòng** — chỗ đã
    được viết HOA làm **Nhấn**. Chạy trước bước Nhấn để không làm mất Nhấn.
    """
    if not mapping:
        return text
    for source in sorted(mapping, key=len, reverse=True):
        text = re.sub(
            rf"(?<!\w){re.escape(source)}(?!\w)",
            lambda _m, target=mapping[source]: target,
            text,
            flags=re.IGNORECASE,
        )
    return text


def _syllable_token_indexes(tokens: list[str]) -> list[int]:
    """Index của các token là **Tiếng** (có chữ cái); bỏ token chỉ có dấu câu."""
    return [i for i, tok in enumerate(tokens) if _has_letter(tok)]


def _apply_emphasis(
    tokens: list[str],
    *,
    positions: Sequence[int] | None,
    line_index: int,
    warnings: list[str],
) -> tuple[int, ...]:
    """Viết HOA **Nhấn** và trả vị trí Tiếng (1-based) đã nhấn.

    `positions is None` -> mặc định Tiếng cuối Dòng. `positions` tường minh thay thế
    mặc định. Dấu câu dính vào Tiếng được giữ nguyên (`token.upper()`).
    """
    syllable_indexes = _syllable_token_indexes(tokens)
    target_indexes: list[int] = []

    if positions is None:
        if syllable_indexes:
            target_indexes.append(syllable_indexes[-1])
            resolved = (len(syllable_indexes),)
        else:
            resolved = ()
    else:
        resolved_positions: list[int] = []
        n = len(syllable_indexes)
        for pos in positions:
            if 1 <= pos <= n:
                target_indexes.append(syllable_indexes[pos - 1])
                resolved_positions.append(pos)
            else:
                warnings.append(
                    f"Nhấn ở Dòng {line_index + 1} vị trí {pos} nằm ngoài "
                    f"{n} Tiếng — bỏ qua"
                )
        resolved = tuple(sorted(set(resolved_positions)))

    for token_index in set(target_indexes):
        tokens[token_index] = tokens[token_index].upper()
    return resolved


def _process_line(
    line: str,
    *,
    meter: str,
    line_index: int,
    is_last_line: bool,
    is_stanza_end: bool,
    rhythm: RhythmPreset,
    pause_durations: dict[str, float],
    emphasis_positions: Sequence[int] | None,
    pause_plan: list[PauseEvent],
    warnings: list[str],
) -> tuple[str, tuple[int, ...]]:
    spelled, w = spell_numbers(line)
    warnings.extend(w)
    tokens = spelled.split()

    # Nhấn trước khi chèn tag để vị trí Tiếng không bị lệch.
    emphasized = _apply_emphasis(
        tokens,
        positions=emphasis_positions,
        line_index=line_index,
        warnings=warnings,
    )

    n_syll = len(_syllable_token_indexes(tokens))

    # Ngắt trong Dòng theo Preset nhịp.
    breaks = rhythm.caesura_positions(meter, n_syll)
    if breaks:
        out: list[str] = []
        seen = 0
        for tok in tokens:
            out.append(tok)
            if _has_letter(tok):
                seen += 1
                if seen in breaks:
                    out.append("<short pause>")
                    pause_plan.append(PauseEvent("ngat", line_index, seen, pause_durations["ngat"]))
        tokens = out

    text = " ".join(tokens)
    if is_last_line:
        text = _add_final_punctuation(text)
    elif is_stanza_end:
        text += " <long pause>"
        pause_plan.append(PauseEvent("nghi_kho", line_index, n_syll, pause_durations["nghi_kho"]))
    else:
        text += " <short pause>"
        pause_plan.append(PauseEvent("nghi_dong", line_index, n_syll, pause_durations["nghi_dong"]))
    return text, emphasized


def _emphasis_overrides(
    spans: Sequence[EmphasisSpan] | None,
) -> dict[int, tuple[int, ...]]:
    """Gộp nhiều span cùng Dòng; Dòng có mặt trong map nghĩa là thay thế mặc định."""
    out: dict[int, list[int]] = {}
    for span in spans or ():
        out.setdefault(span.line_index, []).extend(span.syllable_positions)
    return {line: tuple(positions) for line, positions in out.items()}


def normalize(
    poem_text: str,
    *,
    title: str = "",
    author: str = "",
    capabilities: TTSCapabilities | None = None,
    rhythm: RhythmPreset | Mapping | str | None = None,
    pause_durations: dict[str, float] | None = None,
    respell_map: dict[str, str] | None = None,
    emphasis_spans: Sequence[EmphasisSpan] | None = None,
) -> NormalizeResult:
    if capabilities is not None:
        if not getattr(capabilities, "supports_angle_tags", True):
            raise ValueError("TTS provider không hỗ trợ angle tags — không thể dùng pause tag (ADR-0002)")
        if not getattr(capabilities, "supports_caps_emphasis", True):
            raise ValueError("TTS provider không hỗ trợ caps emphasis (ADR-0007)")

    preset = _coerce_rhythm(rhythm)
    durations = dict(preset.pause_seconds)
    if pause_durations:
        durations.update(pause_durations)

    text = unicodedata.normalize("NFC", poem_text)
    raw_lines = text.splitlines()

    lines: list[tuple[str, int]] = []
    stanza = 0
    for raw in raw_lines:
        s = raw.strip()
        if not s:
            stanza += 1
            continue
        lines.append((s, stanza))
    if not lines:
        raise ValueError("Bài thơ rỗng")

    counts = [count_syllables(s) for s, _ in lines]
    meter = detect_meter(counts)
    overrides = _emphasis_overrides(emphasis_spans)

    pause_plan: list[PauseEvent] = []
    warnings: list[str] = []
    out_lines: list[str] = []
    line_infos: list[LineInfo] = []
    emphasis_resolved: list[EmphasisSpan] = []
    n = len(lines)

    for i, (s, stz) in enumerate(lines):
        is_last = i == n - 1
        is_stanza_end = (not is_last) and (i + 1 < n and lines[i + 1][1] != stz)
        out, emphasized = _process_line(
            apply_respell(s, respell_map),
            meter=meter,
            line_index=i,
            is_last_line=is_last,
            is_stanza_end=is_stanza_end,
            rhythm=preset,
            pause_durations=durations,
            emphasis_positions=overrides.get(i),
            pause_plan=pause_plan,
            warnings=warnings,
        )
        out_lines.append(out)
        line_infos.append(LineInfo(original=s, syllables=counts[i], stanza_index=stz))
        emphasis_resolved.append(EmphasisSpan(i, emphasized))

    speech_text = " ".join(out_lines)
    total_syll = sum(counts)
    est = total_syll * ESTIMATED_SECONDS_PER_SYLLABLE + sum(p.target_seconds for p in pause_plan)

    return NormalizeResult(
        speech_text=speech_text,
        pause_plan=pause_plan,
        lines=line_infos,
        meter=meter,
        syllable_counts=counts,
        estimated_duration_s=round(est, 2),
        warnings=warnings,
        original_text=poem_text,
        emphasis_spans=tuple(emphasis_resolved),
    )
