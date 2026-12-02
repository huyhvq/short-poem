"""Normalize — chuẩn hoá Bài thơ thành Văn bản đọc + Pause plan (tất định, không LLM).

Quy tắc theo spec §Normalize và ADR-0002/0006/0012:
- NFC, lọc nhãn speaker/`[ghi chú]`, validate `<tag>` hợp lệ, làm sạch dấu gạch ngang/`...`.
- Respell + `spell_numbers()` chạy TRƯỚC khi đếm **Tiếng** và nhận **Thể thơ**.
- Giữ dấu câu gốc; dấu câu mạnh thắng pause tag để tránh khựng kép (ADR-0006).
- **Nhấn** chọn lọc (`ADR-0012`): mặc định không tự động viết HOA; chỉ viết HOA theo
  `EmphasisSpan` (tối đa 1 **Tiếng**/**Dòng**).
- Bài ngắn (`<= 10 Dòng` & `<= 80 Tiếng`): 1 **Phân khúc**; bài dài hơn (`<= 32 Dòng`,
  `<= 280 Tiếng`): chia **Phân khúc** theo ranh giới **Khổ**, nối bằng `\n\n`.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence

from .rhythm import (
    GEMINI_PAUSE_TAGS,
    RhythmPreset,
    load_rhythm_preset,
)
from .spell import clean_text_for_ear, spell_numbers, validate_angle_tags
from .types import EmphasisSpan, LineInfo, NormalizeResult, PauseEvent, TTSCapabilities

# Ước lượng thời lượng: giây/Tiếng (nằm trong khoảng 0.38–0.52 s/Tiếng).
ESTIMATED_SECONDS_PER_SYLLABLE = 0.45

MAX_POEM_LINES = 32
MAX_POEM_SYLLABLES = 280
MAX_SINGLE_CALL_LINES = 10
MAX_SINGLE_CALL_SYLLABLES = 80
TARGET_SEGMENT_SYLLABLES = 60
MIN_SEGMENT_SYLLABLES = 35
MAX_SEGMENT_SYLLABLES = 80
MAX_SEGMENT_LINES = 10

FINAL_PUNCT = ".!?…"
_CLOSING_WRAP = "\"”’')]}»"
_MIDLINE_PAUSE_PUNCT = {",", ";", ":", "—", "–", ".", "…", "?", "!"}
_TERMINAL_PAUSE_PUNCT = {".", "…", "?", "!", ";", ":"}
_STRONG_TERMINAL_PUNCT = {".", "…", "?", "!"}


def _ends_with_punct(token: str, charset: set[str]) -> bool:
    stripped = token.rstrip(_CLOSING_WRAP)
    return bool(stripped) and stripped[-1] in charset


def _has_letter(s: str) -> bool:
    return any(ch.isalpha() for ch in s)


def syllable_tokens(line: str) -> list[str]:
    return [t for t in line.split() if _has_letter(t)]


def count_syllables(line: str) -> int:
    return len(syllable_tokens(line))


_ANGLE_TAG_RE = re.compile(r"<[^>]+>")


def count_speech_syllables(speech_text: str) -> int:
    """Đếm số Tiếng thực đọc trong **Văn bản đọc** (đã bỏ `<tag>` và dấu câu)."""
    stripped = _ANGLE_TAG_RE.sub(" ", speech_text)
    return count_syllables(stripped)


def split_speech_segments(
    speech_text: str, *, max_syllables: int = MAX_SEGMENT_SYLLABLES
) -> list[str]:
    """Tách **Văn bản đọc** thành các **Phân khúc** (ưu tiên `\n\n`, fallback nếu quá dài)."""
    raw_blocks = [b.strip() for b in re.split(r"\n\s*\n", speech_text or "") if b.strip()]
    if not raw_blocks:
        cleaned = " ".join((speech_text or "").split())
        return [cleaned] if cleaned else []

    out: list[str] = []
    for block in raw_blocks:
        flat = " ".join(block.split())
        if count_speech_syllables(flat) <= max_syllables:
            out.append(flat)
            continue
        # Fallback khi người dùng xoá `\n\n`: cắt tại `<long pause>` hoặc dấu kết câu gần ~60 Tiếng.
        parts = re.split(r"(?:\s*<long pause>\s*|(?<=[.!?…])\s+)", flat)
        buf: list[str] = []
        buf_sylls = 0
        for part in parts:
            part = part.strip()
            if not part:
                continue
            part_sylls = count_speech_syllables(part)
            if buf and buf_sylls + part_sylls > TARGET_SEGMENT_SYLLABLES and buf_sylls >= MIN_SEGMENT_SYLLABLES:
                out.append(_add_final_punctuation(" ".join(buf)))
                buf = [part]
                buf_sylls = part_sylls
            else:
                buf.append(part)
                buf_sylls += part_sylls
        if buf:
            out.append(" ".join(buf))
    return out


def apply_speech_text_override(
    baseline: NormalizeResult,
    speech_text_override: str | None,
) -> tuple[str, bool, str | None]:
    """Áp dụng **Văn bản đọc** sửa tay (giữ CAPS người dùng, validate `<tag>`, cảnh báo lệch Tiếng)."""
    if speech_text_override is None or not speech_text_override.strip():
        return baseline.speech_text, False, None

    # Validate `<tag>` trước; từ chối ngay nếu có tag lạ không thuộc Gemini markup.
    validated_blocks: list[str] = []
    warn_notes: list[str] = []
    for raw_block in re.split(r"\n\s*\n", speech_text_override.strip()):
        cleaned_block, block_warns = clean_text_for_ear(raw_block)
        warn_notes.extend(block_warns)
        if cleaned_block:
            validated_blocks.append(cleaned_block)

    custom = "\n\n".join(validated_blocks) if len(validated_blocks) > 1 else (validated_blocks[0] if validated_blocks else "")
    custom = validate_angle_tags(custom)

    # Cảnh báo nếu người dùng tự viết HOA tiếng đầu tiên (dễ gằn phụ âm đầu) hoặc quá dày CAPS.
    spoken_tokens = [t for t in _ANGLE_TAG_RE.sub(" ", custom).split() if _has_letter(t)]
    if spoken_tokens:
        first_letters = "".join(ch for ch in spoken_tokens[0] if ch.isalpha())
        if len(first_letters) >= 2 and first_letters.isupper():
            warn_notes.append(
                f"Từ đầu tiên ({spoken_tokens[0]}) đang viết HOA — dễ bị gằn hoặc biến âm khi bắt đầu đọc."
            )

    baseline_sylls = sum(baseline.syllable_counts)
    edited_sylls = count_speech_syllables(custom)
    if edited_sylls != baseline_sylls:
        warn_notes.append(
            f"Văn bản đọc sửa tay có {edited_sylls} Tiếng (baseline {baseline_sylls} Tiếng) — "
            "nếu lệch khỏi ngưỡng căn từ, Score sẽ fallback sang đếm khoảng lặng."
        )
    deduped = list(dict.fromkeys(warn_notes))
    warning = " ".join(deduped) if deduped else None
    return custom, True, warning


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


def apply_respell(text: str, mapping: Mapping[str, str] | None) -> str:
    """Đổi cách viết một Từ trong Văn bản đọc (không đổi Văn bản gốc)."""
    if not mapping:
        return text
    by_casefold: dict[str, str] = {}
    sources: list[str] = []
    for source, target in mapping.items():
        clean_src = str(source).strip()
        if not clean_src:
            continue
        folded = clean_src.casefold()
        if folded not in by_casefold:
            sources.append(clean_src)
        by_casefold[folded] = str(target)
    if not sources:
        return text
    sources.sort(key=len, reverse=True)
    pattern = re.compile(
        r"(?<!\w)(?:" + "|".join(re.escape(src) for src in sources) + r")(?!\w)",
        flags=re.IGNORECASE,
    )
    return pattern.sub(lambda m: by_casefold[m.group(0).casefold()], text)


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
    """Viết HOA **Nhấn** có chọn lọc (ADR-0012): mặc định không tự viết HOA; tối đa 1 Tiếng/Dòng."""
    if not positions:
        return ()

    syllable_indexes = _syllable_token_indexes(tokens)
    n = len(syllable_indexes)
    valid_positions: list[int] = []
    for pos in positions:
        if 1 <= pos <= n:
            if pos not in valid_positions:
                valid_positions.append(pos)
        else:
            warnings.append(
                f"Nhấn ở Dòng {line_index + 1} vị trí {pos} nằm ngoài {n} Tiếng — bỏ qua"
            )
    if not valid_positions:
        return ()
    if len(valid_positions) > 1:
        warnings.append(
            f"Nhấn ở Dòng {line_index + 1} chỉ giữ tối đa 1 Tiếng (đã chọn vị trí {valid_positions[0]})"
        )
    chosen = valid_positions[0]
    token_index = syllable_indexes[chosen - 1]
    tokens[token_index] = tokens[token_index].upper()
    return (chosen,)


def _plan_segments(
    counts: list[int],
    stanzas: list[int],
    meter: str,
) -> list[tuple[int, int]]:
    """Trả danh sách `(start_line_idx, end_line_idx_exclusive)` cho từng **Phân khúc**."""
    n = len(counts)
    total_syll = sum(counts)
    if n <= MAX_SINGLE_CALL_LINES and total_syll <= MAX_SINGLE_CALL_SYLLABLES:
        return [(0, n)]

    # Gom chỉ số dòng theo Khổ
    stanza_ranges: list[tuple[int, int]] = []
    start = 0
    for i in range(1, n):
        if stanzas[i] != stanzas[i - 1]:
            stanza_ranges.append((start, i))
            start = i
    stanza_ranges.append((start, n))

    # Nếu một Khổ đơn lẻ quá dài, tách nội bộ thành các nhóm con <= MAX_SEGMENT_LINES & <= MAX_SEGMENT_SYLLABLES
    atomic_groups: list[tuple[int, int]] = []
    for s_idx, e_idx in stanza_ranges:
        s_lines = e_idx - s_idx
        s_sylls = sum(counts[s_idx:e_idx])
        if s_lines <= MAX_SEGMENT_LINES and s_sylls <= MAX_SEGMENT_SYLLABLES:
            atomic_groups.append((s_idx, e_idx))
            continue

        cur_start = s_idx
        cur_sylls = 0
        for i in range(s_idx, e_idx):
            cur_sylls += counts[i]
            cur_lines = i - cur_start + 1
            remaining = e_idx - (i + 1)
            if remaining == 0:
                atomic_groups.append((cur_start, e_idx))
                break
            at_limit = cur_lines >= MAX_SEGMENT_LINES or (
                i + 1 < e_idx and cur_sylls + counts[i + 1] > MAX_SEGMENT_SYLLABLES
            )
            at_target = cur_sylls >= TARGET_SEGMENT_SYLLABLES and (
                meter != "luc_bat" or cur_lines % 2 == 0
            )
            if (at_limit or at_target) and (meter != "luc_bat" or cur_lines % 2 == 0 or cur_lines >= MAX_SEGMENT_LINES):
                atomic_groups.append((cur_start, i + 1))
                cur_start = i + 1
                cur_sylls = 0

    # Gộp các Khổ nhỏ liền kề sao cho không vượt ngưỡng segment
    merged: list[tuple[int, int]] = []
    for g_start, g_end in atomic_groups:
        if not merged:
            merged.append((g_start, g_end))
            continue
        prev_start, prev_end = merged[-1]
        combined_lines = g_end - prev_start
        combined_sylls = sum(counts[prev_start:g_end])
        if combined_lines <= MAX_SEGMENT_LINES and combined_sylls <= MAX_SEGMENT_SYLLABLES - 5:
            merged[-1] = (prev_start, g_end)
        else:
            merged.append((g_start, g_end))
    return merged


def _process_line(
    tokens: list[str],
    *,
    meter: str,
    line_index: int,
    is_last_line: bool,
    is_stanza_end: bool,
    is_segment_end: bool,
    next_has_leading_breath: bool,
    rhythm: RhythmPreset,
    pause_durations: dict[str, float],
    emphasis_positions: Sequence[int] | None,
    pause_plan: list[PauseEvent],
    warnings: list[str],
) -> tuple[str, tuple[int, ...]]:
    tokens = list(tokens)
    emphasized = _apply_emphasis(
        tokens,
        positions=emphasis_positions,
        line_index=line_index,
        warnings=warnings,
    )

    n_syll = len(_syllable_token_indexes(tokens))

    breaks = set(rhythm.caesura_positions(meter, n_syll, line_index=line_index))
    line_tag_items = rhythm.line_tag_items(n_syll, line_index=line_index)
    leading_tags = [
        tag for pos, tag in line_tag_items if pos == 0 and tag not in GEMINI_PAUSE_TAGS
    ]
    inline_vocal: dict[int, list[str]] = {}
    inline_pause: dict[int, str] = {}
    end_pause_tag: str | None = None
    end_vocal_tags: list[str] = []
    for pos, tag in line_tag_items:
        if 1 <= pos < n_syll:
            if tag in GEMINI_PAUSE_TAGS:
                if inline_pause.get(pos) != "<long pause>":
                    inline_pause[pos] = tag
            else:
                inline_vocal.setdefault(pos, []).append(tag)
        elif pos == n_syll and n_syll > 0:
            if tag in GEMINI_PAUSE_TAGS:
                if end_pause_tag != "<long pause>":
                    end_pause_tag = tag
            else:
                end_vocal_tags.append(tag)

    if breaks or inline_pause or inline_vocal:
        out: list[str] = []
        seen = 0
        for tok in tokens:
            out.append(tok)
            if _has_letter(tok):
                seen += 1
                if seen < n_syll and (seen in breaks or seen in inline_pause):
                    explicit_pause = inline_pause.get(seen)
                    has_punct = _ends_with_punct(tok, _MIDLINE_PAUSE_PUNCT)
                    if explicit_pause == "<long pause>" or not has_punct:
                        pause_tag = explicit_pause or "<short pause>"
                        out.append(pause_tag)
                        pause_plan.append(
                            PauseEvent("ngat", line_index, seen, pause_durations["ngat"])
                        )
                if seen < n_syll and seen in inline_vocal:
                    out.extend(inline_vocal[seen])
        tokens = out

    if leading_tags:
        tokens = [*leading_tags, *tokens]

    text = " ".join(tokens)
    has_terminal_punct = bool(tokens) and _ends_with_punct(
        tokens[-1], _TERMINAL_PAUSE_PUNCT
    )
    has_strong_punct = bool(tokens) and _ends_with_punct(
        tokens[-1], _STRONG_TERMINAL_PUNCT
    )

    if is_last_line:
        text = _add_final_punctuation(text)
    elif is_segment_end:
        # Cuối Phân khúc: kết thúc gọn bằng dấu câu, không treo `<long pause>` vì ghép DSP tự đệm `nghi_kho`.
        text = _add_final_punctuation(text)
        kind = "nghi_kho" if is_stanza_end else "nghi_dong"
        pause_plan.append(PauseEvent(kind, line_index, n_syll, pause_durations[kind]))
        for tag in end_vocal_tags:
            text += f" {tag}"
    elif is_stanza_end:
        # ADR-0006: dấu câu mạnh cuối Khổ không nối `. <long pause>`; chỉ bù nhẹ nếu chưa có `<breath>`.
        if has_strong_punct:
            if not next_has_leading_breath:
                text += " <short pause>"
        else:
            text += " <long pause>"
        pause_plan.append(
            PauseEvent("nghi_kho", line_index, n_syll, pause_durations["nghi_kho"])
        )
        for tag in end_vocal_tags:
            text += f" {tag}"
    else:
        if end_pause_tag == "<long pause>" and not has_strong_punct:
            text += " <long pause>"
            pause_plan.append(
                PauseEvent("nghi_kho", line_index, n_syll, pause_durations["nghi_kho"])
            )
        else:
            if not has_terminal_punct:
                text += " <short pause>"
            pause_plan.append(
                PauseEvent("nghi_dong", line_index, n_syll, pause_durations["nghi_dong"])
            )
        for tag in end_vocal_tags:
            text += f" {tag}"
    return text, emphasized


def _emphasis_overrides(
    spans: Sequence[EmphasisSpan] | None,
) -> dict[int, tuple[int, ...]]:
    """Gộp nhiều span cùng Dòng; Dòng có mặt trong map nghĩa là có Nhấn tường minh."""
    out: dict[int, list[int]] = {}
    for span in spans or ():
        out.setdefault(span.line_index, []).extend(span.syllable_positions)
    return {line: tuple(positions) for line, positions in out.items()}


def validate_poem_limits(
    poem_text: str,
    *,
    respell_map: dict[str, str] | None = None,
) -> None:
    """Fail-fast nếu Bài thơ rỗng hoặc vượt trần `32 Dòng` / `280 Tiếng`."""
    raw_lines = [
        line.strip()
        for line in unicodedata.normalize("NFC", poem_text or "").splitlines()
        if line.strip()
    ]
    if not raw_lines:
        raise ValueError("Bài thơ rỗng")
    if len(raw_lines) > MAX_POEM_LINES:
        raise ValueError(
            f"Bài thơ có {len(raw_lines)} Dòng, vượt giới hạn tối đa {MAX_POEM_LINES} Dòng."
        )
    total_syll = 0
    for line in raw_lines:
        cleaned, _ = clean_text_for_ear(line)
        spelled, _ = spell_numbers(apply_respell(cleaned, respell_map))
        toks = [t for t in spelled.split() if not _ANGLE_TAG_RE.fullmatch(t)]
        total_syll += len(_syllable_token_indexes(toks))
    if total_syll > MAX_POEM_SYLLABLES:
        raise ValueError(
            f"Bài thơ có {total_syll} Tiếng, vượt giới hạn tối đa {MAX_POEM_SYLLABLES} Tiếng."
        )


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
    if len(lines) > MAX_POEM_LINES:
        raise ValueError(
            f"Bài thơ có {len(lines)} Dòng, vượt giới hạn tối đa {MAX_POEM_LINES} Dòng."
        )

    warnings: list[str] = []
    prepared_tokens: list[list[str]] = []
    counts: list[int] = []
    for orig_line, _stz in lines:
        cleaned, ear_warns = clean_text_for_ear(orig_line)
        warnings.extend(ear_warns)
        respelled = apply_respell(cleaned, respell_map)
        spelled, num_warns = spell_numbers(respelled)
        warnings.extend(num_warns)
        # Bỏ `<tag>` (nếu người dùng có sẵn `<breath>` hợp lệ) khi đếm số Tiếng thực đọc.
        toks = spelled.split()
        n_syll = len(_syllable_token_indexes([t for t in toks if not _ANGLE_TAG_RE.fullmatch(t)]))
        prepared_tokens.append(toks)
        counts.append(n_syll)

    total_syll = sum(counts)
    if total_syll > MAX_POEM_SYLLABLES:
        raise ValueError(
            f"Bài thơ có {total_syll} Tiếng, vượt giới hạn tối đa {MAX_POEM_SYLLABLES} Tiếng."
        )

    meter = detect_meter(counts)
    overrides = _emphasis_overrides(emphasis_spans)

    stanzas = [stz for _, stz in lines]
    seg_ranges = _plan_segments(counts, stanzas, meter)
    segment_end_lines = {end - 1 for _, end in seg_ranges[:-1]}

    pause_plan: list[PauseEvent] = []
    line_infos: list[LineInfo] = []
    emphasis_resolved: list[EmphasisSpan] = []
    n = len(lines)

    segment_texts: list[str] = []
    for seg_start, seg_end in seg_ranges:
        seg_out_lines: list[str] = []
        for i in range(seg_start, seg_end):
            orig_line, stz = lines[i]
            is_last = i == n - 1
            is_stanza_end = (not is_last) and (i + 1 < n and lines[i + 1][1] != stz)
            is_seg_end = i in segment_end_lines
            next_has_breath = False
            if i + 1 < n:
                next_tags = preset.line_tag_items(counts[i + 1], line_index=i + 1)
                next_has_breath = any(
                    pos == 0 and tag == "<breath>" for pos, tag in next_tags
                )
            out, emphasized = _process_line(
                prepared_tokens[i],
                meter=meter,
                line_index=i,
                is_last_line=is_last,
                is_stanza_end=is_stanza_end,
                is_segment_end=is_seg_end,
                next_has_leading_breath=next_has_breath,
                rhythm=preset,
                pause_durations=durations,
                emphasis_positions=overrides.get(i),
                pause_plan=pause_plan,
                warnings=warnings,
            )
            seg_out_lines.append(out)
            line_infos.append(LineInfo(original=orig_line, syllables=counts[i], stanza_index=stz))
            emphasis_resolved.append(EmphasisSpan(i, emphasized))
        segment_texts.append(" ".join(seg_out_lines))

    speech_text = "\n\n".join(segment_texts) if len(segment_texts) > 1 else segment_texts[0]
    est = total_syll * ESTIMATED_SECONDS_PER_SYLLABLE + sum(p.target_seconds for p in pause_plan)
    warnings = list(dict.fromkeys(warnings))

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
        segments=tuple(segment_texts),
    )
