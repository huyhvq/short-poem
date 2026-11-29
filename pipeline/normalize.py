"""Normalize — chuẩn hoá Bài thơ thành Văn bản đọc + Pause plan (tất định, không LLM).

Quy tắc theo spec §Normalize và ADR-0002/0006/0007:
- NFC, gộp whitespace, giữ dấu câu người dùng; không tự thêm `.`/`?`/`!` cuối mỗi Dòng.
- `<short pause>` cuối Dòng, `<long pause>` cuối Khổ; chỉ thêm dấu kết bài ở Dòng cuối.
- Nhận Thể thơ từ số Tiếng: lục bát (6–8), thất ngôn (7), tự do.
- Ngắt trong Dòng theo Preset nhịp (caesura).
- Nhấn mặc định là Tiếng cuối mỗi Dòng, viết HOA trong Văn bản đọc.
- spell_numbers() chạy trước khi TTS; số không xử lý được đưa vào warnings.
"""
from __future__ import annotations

import re
import unicodedata

from .spell import spell_numbers
from .types import LineInfo, NormalizeResult, PauseEvent, TTSCapabilities

# Preset nhịp: ngắt sau Tiếng thứ N. TODO(M4): chuyển sang presets/style.yaml.
CAESURA: dict[str, dict[int, tuple[int, ...]]] = {
    "luc_bat": {6: (2, 4), 8: (4,)},
    "that_ngon": {7: (2, 4)},
    "tu_do": {},
}

# Độ dài im lặng mục tiêu (giây) — hiệu chuẩn ở M5, không hardcode ở Score.
DEFAULT_PAUSE_DURATIONS = {"ngat": 0.15, "nghi_dong": 0.35, "nghi_kho": 0.7}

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


def _caesura_positions(meter: str, n_syllables: int) -> tuple[int, ...]:
    return CAESURA.get(meter, {}).get(n_syllables, ())


def _add_final_punctuation(text: str) -> str:
    if text and text[-1] not in FINAL_PUNCT:
        return text + "."
    return text


def apply_respell(text: str, mapping: dict[str, str] | None) -> str:
    """Đổi cách viết một Từ trong Văn bản đọc (không đổi Văn bản gốc). Map rỗng ở Phase 1."""
    if not mapping:
        return text
    for source in sorted(mapping, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(source)}(?!\w)", mapping[source], text)
    return text


def _process_line(
    line: str,
    *,
    meter: str,
    line_index: int,
    is_last_line: bool,
    is_stanza_end: bool,
    pause_durations: dict[str, float],
    pause_plan: list[PauseEvent],
    warnings: list[str],
) -> str:
    spelled, w = spell_numbers(line)
    warnings.extend(w)
    tokens = spelled.split()

    # Nhấn: HOA Tiếng cuối Dòng.
    for i in range(len(tokens) - 1, -1, -1):
        if _has_letter(tokens[i]):
            tokens[i] = tokens[i].upper()
            break

    n_syll = sum(1 for t in tokens if _has_letter(t))

    # Ngắt trong Dòng theo preset nhịp.
    breaks = _caesura_positions(meter, n_syll)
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
    return text


def normalize(
    poem_text: str,
    *,
    title: str = "",
    author: str = "",
    capabilities: TTSCapabilities | None = None,
    pause_durations: dict[str, float] | None = None,
    respell_map: dict[str, str] | None = None,
) -> NormalizeResult:
    if capabilities is not None:
        if not getattr(capabilities, "supports_angle_tags", True):
            raise ValueError("TTS provider không hỗ trợ angle tags — không thể dùng pause tag (ADR-0002)")
        if not getattr(capabilities, "supports_caps_emphasis", True):
            raise ValueError("TTS provider không hỗ trợ caps emphasis (ADR-0007)")

    durations = dict(DEFAULT_PAUSE_DURATIONS)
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

    pause_plan: list[PauseEvent] = []
    warnings: list[str] = []
    out_lines: list[str] = []
    line_infos: list[LineInfo] = []
    n = len(lines)

    for i, (s, stz) in enumerate(lines):
        is_last = i == n - 1
        is_stanza_end = (not is_last) and (i + 1 < n and lines[i + 1][1] != stz)
        out = _process_line(
            s,
            meter=meter,
            line_index=i,
            is_last_line=is_last,
            is_stanza_end=is_stanza_end,
            pause_durations=durations,
            pause_plan=pause_plan,
            warnings=warnings,
        )
        out_lines.append(out)
        line_infos.append(LineInfo(original=s, syllables=counts[i], stanza_index=stz))

    speech_text = apply_respell(" ".join(out_lines), respell_map)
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
    )
