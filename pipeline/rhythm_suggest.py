"""Gợi ý Preset nhịp + ngắt dòng theo ngữ nghĩa qua TextProvider.

Mục tiêu: chọn nhịp đọc tự nhiên, tôn trọng cụm từ tiếng Việt và tiết chế
nhấn/nghỉ để tránh giọng đọc bị ngâm "sến" hoặc chặt vụn câu thơ.

CLI:
    python -m pipeline.rhythm_suggest <poem.txt> [--title T] [--author A] [--fake] [--json]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import fakes, text as _text  # noqa: F401  (đăng ký provider "fake", "gemini")
from .config import Config
from .constants import sanitize_style_prompt
from .normalize import (
    _MIDLINE_PAUSE_PUNCT,
    _TERMINAL_PAUSE_PUNCT,
    _ends_with_punct,
    normalize,
    syllable_tokens,
)
from .spell import spell_numbers
from .provider import TextProvider
from .retry import ProviderHTTPError
from .rhythm import (
    GEMINI_PAUSE_TAGS,
    RhythmBook,
    RhythmPreset,
    load_rhythm_book,
    normalize_markup_tag,
)
from .text import TextConfigError, build_text_provider
from .types import EmphasisSpan, TextResult

PAUSE_BOUNDS: dict[str, tuple[float, float]] = {
    "ngat": (0.12, 0.25),
    "nghi_dong": (0.25, 0.55),
    "nghi_kho": (0.50, 0.95),
}
POETRY_MARKUP_TAGS: tuple[str, ...] = (
    "<short pause>",
    "<long pause>",
    "<breath>",
    "<sigh>",
)
VOCAL_MARKUP_TAGS: tuple[str, ...] = ("<breath>", "<sigh>")
MARKUP_TAG_GUIDE: dict[str, Any] = {
    "provider": "gemini-3.8-tts",
    "syntax": (
        "Tiếng Anh trong ngoặc nhọn `<...>`, giữ tiết chế; không đặt chồng `<short pause>` "
        "ngay sau dấu `,` hoặc `<long pause>` sau `.` giữa khổ; cảm xúc tổng thể đặt ở Style."
    ),
    "poetry_ai_tags": [
        {"tag": "<short pause>", "role": "Ngắt nhịp nhẹ nơi chưa có dấu `,` trong dòng hoặc cuối dòng không dấu"},
        {"tag": "<long pause>", "role": "Nghỉ sâu hơn ở cuối khổ hoặc chỗ chuyển ý rõ (không đặt ngay sau dấu `.`/`…` giữa khổ)"},
        {"tag": "<breath>", "role": "Lấy hơi nhẹ đầu câu chuyển mạch hoặc sau chỗ ngừng sâu (tối đa 1–2 lần/bài)"},
        {"tag": "<sigh>", "role": "Thở khẽ trầm buồn/hoài niệm (chỉ 0–1 lần/bài khi thật sự hợp)"},
    ],
    "emphasis_rule": "VIẾT HOA chọn lọc tối đa 1 từ khoá ở vài câu điểm tựa kết hợp dấu câu.",
    "avoid_for_poetry": ["<laugh>", "<cough>", "<gasp>", "<yawn>", "<snort>", "<throat-clearing>"],
}
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


class RhythmSuggestionError(RuntimeError):
    """Text model trả JSON gợi ý nhịp không hợp lệ.

    `result` giữ kết quả text đã bill để caller vẫn ghi nhận cost.
    """

    def __init__(self, message: str, *, result: TextResult | None = None):
        super().__init__(message)
        self.result = result


@dataclass(frozen=True)
class RhythmSuggestion:
    """Kết quả gợi ý nhịp đã chuẩn hoá và kiểm soát độ tự nhiên."""

    preset_name: str
    rhythm: RhythmPreset
    emphasis_spans: tuple[EmphasisSpan, ...] | None
    style_hint: str
    reason: str


def _clamp(value: float, lo: float, hi: float) -> float:
    return round(max(lo, min(hi, float(value))), 2)


def format_markup_tags_payload(rhythm: RhythmPreset) -> list[dict[str, Any]]:
    """Chuyển `rhythm.line_tags` sang danh sách gọn cho API/CLI/UI."""
    items: list[dict[str, Any]] = []
    for line_idx, tags in sorted(rhythm.line_tags.items()):
        for pos, tag in tags:
            items.append({"line": line_idx + 1, "position": pos, "tag": tag})
    return items


def parse_emphasis_payload(items: list[dict] | None) -> list[EmphasisSpan] | None:
    """Chuyển list dict `{line_index, syllable_positions}` từ API/manifest sang `EmphasisSpan`."""
    if items is None:
        return None
    spans: list[EmphasisSpan] = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("emphasis item phải là object")
        line_index = int(item["line_index"])
        if line_index < 0:
            raise ValueError("emphasis.line_index phải >= 0")
        positions = tuple(int(p) for p in (item.get("syllable_positions") or ()))
        spans.append(EmphasisSpan(line_index=line_index, syllable_positions=positions))
    return spans


def _max_breaks_for_line(n_syllables: int) -> int:
    if n_syllables <= 3:
        return 0
    if n_syllables <= 7:
        return 1
    return 2


def _line_syllables(line_text: str) -> list[str]:
    spelled, _ = spell_numbers(line_text)
    return syllable_tokens(spelled)


def _token_has_punct(syllables: list[str], pos_1based: int, charset: set[str]) -> bool:
    if not (1 <= pos_1based <= len(syllables)):
        return False
    return _ends_with_punct(syllables[pos_1based - 1], charset)


def build_rhythm_prompt(
    poem: str,
    *,
    title: str = "",
    author: str = "",
    rhythm_book: RhythmBook | None = None,
) -> str:
    """Dựng prompt tiếng Việt yêu cầu ngắt nhịp theo nghĩa và tránh đọc sến."""
    book = rhythm_book or load_rhythm_book()
    norm = normalize(poem, title=title, author=author, rhythm=book.get())
    preset_lines = [
        f"- {p.name}: {p.label} (ngat={p.pause_seconds['ngat']}s, "
        f"nghi_dong={p.pause_seconds['nghi_dong']}s, nghi_kho={p.pause_seconds['nghi_kho']}s)"
        for p in book.presets.values()
    ]
    numbered_lines = [
        f"{idx + 1}. [{info.syllables} tiếng] {info.original}"
        for idx, info in enumerate(norm.lines)
    ]

    return "\n".join(
        [
            "Bạn là đạo diễn âm thanh đọc thơ tiếng Việt. Hãy đề xuất nhịp đọc tự nhiên cho Bài thơ dưới đây.",
            "Nguyên tắc QUAN TRỌNG để câu thơ đọc tự nhiên, tránh bị 'sến' hoặc rời rạc quá đà:",
            "1. Chỉ ngắt theo cụm nghĩa hoàn chỉnh; TUYỆT ĐỐI KHÔNG tách giữa từ ghép, danh từ ghép hay cụm từ cố định (ví dụ không tách 'mái | nhà tranh', 'cô | thôn nữ', 'xuân | xanh', 'thiên | lý').",
            "2. Tiết chế ngắt: dòng 5–7 tiếng tối đa 0 hoặc 1 chỗ; dòng <= 4 tiếng không ngắt; chỉ ngắt tối đa 2 chỗ khi dòng >= 8 tiếng. Tận dụng dấu `,` / `;` / `—` có sẵn: KHÔNG đặt thêm ngắt ở tiếng đã có dấu câu.",
            "3. Khoảng nghỉ vừa phải, không lê thê (ngat: 0.12–0.22s, nghi_dong: 0.25–0.45s, nghi_kho: 0.50–0.85s).",
            "",
            "Gemini TTS Markup tag guide (áp dụng tiết chế cho tiếng Việt):",
            "- Mọi inline tag PHẢI dùng tiếng Anh trong ngoặc nhọn `<...>`; TUYỆT ĐỐI không dùng ngoặc vuông `[...]`, không viết ghi chú diễn xuất dạng văn xuôi vào lời đọc.",
            "- Phân tách phạm vi: cảm xúc/tốc độ/âm sắc xuyên suốt đặt ở `style_hint` (`speech_metadata.style`); inline tag chỉ dùng cho khoảnh khắc ngắt/hơi thở tức thời.",
            "- Không chồng pause lên dấu câu: Gemini đã tự dừng ở `,`, `.`, `…`, `?`, `!` — KHÔNG thêm `<short pause>` ngay sau dấu `,` và KHÔNG thêm `<long pause>` ngay sau dấu `.` / `…` ở giữa khổ.",
            "- Các tag được phép dùng cho thơ trong `markup_tags` (`line` 1-based, `position` 0..số tiếng — 0 là đầu dòng, 1..N là sau tiếng thứ N):",
            "  * `<short pause>`: ngắt nhẹ theo cụm nghĩa (ưu tiên ghi ở `line_breaks`) hoặc cuối dòng.",
            "  * `<long pause>`: nghỉ sâu hơn ở cuối khổ thơ hoặc 1 chỗ chuyển ý/lắng đọng rõ (`position = số tiếng` của dòng đó).",
            "  * `<breath>`: lấy hơi nhẹ tự nhiên đầu dòng chuyển mạch (`position: 0`) hoặc sau điểm ngừng sâu; chỉ dùng 0–2 lần cả bài.",
            "  * `<sigh>`: thở khẽ trầm buồn — CHỈ dùng 0 hoặc tối đa 1 lần cả bài khi bài thơ thật sự hoài niệm/trầm lắng.",
            "  * KHÔNG dùng tag kịch tính hoặc hiệu ứng ngoài giọng nói (`<laugh>`, `<cough>`, `<gasp>`, `<yawn>`, `<snort>`, `<throat-clearing>`, `<music>`, `<applause>`).",
            "- Nhấn từ (`emphasis`): theo Markup tag guide của Gemini TTS, viết HOA có chọn lọc tối đa 1 từ khoá đắt giá ở một vài dòng quan trọng (`[{\"line\": 2, \"positions\": [7]}]`, vẫn chấp nhận `emphasis_lines`), kết hợp tự nhiên với dấu câu thay vì nhấn mọi dòng.",
            "- `style_hint`: mô tả ngắn bằng tiếng Anh giữ giọng đọc mộc mạc, chậm rãi, tiết chế, tránh ngân nga sến.",
            "",
            f"Thể thơ nhận diện: {norm.meter}",
            f"Tiêu đề: {title or '(không có)'}",
            f"Tác giả: {author or '(không có)'}",
            "Các Preset nhịp hiện có:",
            *preset_lines,
            "",
            "Các Dòng thơ (đánh số 1-based):",
            *numbered_lines,
            "",
            "Chỉ trả về DUY NHẤT một JSON object đúng schema sau (không giải thích thêm):",
            "{",
            '  "preset": "tu_nhien",',
            '  "line_breaks": [[4], [4]],',
            '  "pause_seconds": {"ngat": 0.15, "nghi_dong": 0.30, "nghi_kho": 0.65},',
            '  "markup_tags": [{"line": 3, "position": 0, "tag": "<breath>"}],',
            '  "emphasis": [{"line": 2, "positions": [7]}, {"line": 4, "positions": [6]}],',
            '  "style_hint": "calm, natural Vietnamese poetry recitation, restrained emotion, avoid overly theatrical or melodramatic pacing",',
            '  "reason": "Giải thích ngắn gọn 1 câu tiếng Việt."',
            "}",
            "- `line_breaks` có đúng số phần tử bằng số Dòng; mỗi phần tử là mảng vị trí ngắt 1-based (sau tiếng thứ N, có thể là [] nếu đọc liền).",
            "- `markup_tags` có thể là `[]` nếu không cần thêm tag hơi thở/nghỉ sâu.",
        ]
    )


def _extract_json(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    fence = _JSON_FENCE_RE.search(text)
    if fence:
        text = fence.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise RhythmSuggestionError("Text model không trả về JSON hợp lệ cho nhịp thơ.")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise RhythmSuggestionError(f"JSON gợi ý nhịp bị lỗi cú pháp: {exc}") from None
    if not isinstance(data, dict):
        raise RhythmSuggestionError("JSON gợi ý nhịp phải là object.")
    return data


def _sanitize_line_breaks(
    raw_breaks: Any,
    norm_lines: list[Any],
    base_preset: RhythmPreset,
    meter: str,
) -> dict[int, tuple[int, ...]]:
    if not isinstance(raw_breaks, list):
        raise RhythmSuggestionError("JSON gợi ý nhịp thiếu mảng `line_breaks`.")

    line_caesura: dict[int, tuple[int, ...]] = {}
    for idx, info in enumerate(norm_lines):
        sylls = _line_syllables(info.original)
        if idx < len(raw_breaks) and isinstance(raw_breaks[idx], list):
            candidates: list[int] = []
            for val in raw_breaks[idx]:
                try:
                    pos = int(val)
                except (TypeError, ValueError):
                    continue
                if (
                    0 < pos < info.syllables
                    and pos not in candidates
                    and not _token_has_punct(sylls, pos, _MIDLINE_PAUSE_PUNCT)
                ):
                    candidates.append(pos)
            candidates.sort()
        else:
            candidates = [
                pos
                for pos in base_preset.caesura_positions(meter, info.syllables)
                if not _token_has_punct(sylls, pos, _MIDLINE_PAUSE_PUNCT)
            ]

        cap = _max_breaks_for_line(info.syllables)
        if len(candidates) > cap:
            # Khi vượt quá ngưỡng tự nhiên, ưu tiên giữ điểm giữa câu (tránh chặt vụn đầu/cuối).
            if cap == 0:
                candidates = []
            elif cap == 1:
                mid = info.syllables / 2.0
                candidates = [min(candidates, key=lambda p: abs(p - mid))]
            else:
                candidates = candidates[:cap]
        line_caesura[idx] = tuple(candidates)
    return line_caesura


def _sanitize_pause_seconds(raw_pauses: Any, base: RhythmPreset) -> dict[str, float]:
    source = raw_pauses if isinstance(raw_pauses, dict) else {}
    out: dict[str, float] = {}
    for kind, (lo, hi) in PAUSE_BOUNDS.items():
        default_val = base.pause_seconds.get(kind, lo)
        raw_val = source.get(kind, default_val)
        try:
            num = float(raw_val)
        except (TypeError, ValueError):
            num = float(default_val)
        out[kind] = _clamp(num, lo, hi)
    return out


def _sanitize_emphasis(
    raw_emphasis: Any,
    raw_emphasis_lines: Any,
    n_lines: int,
    norm_lines: list[Any],
) -> tuple[EmphasisSpan, ...] | None:
    if n_lines <= 0:
        return None
    if raw_emphasis is None and raw_emphasis_lines is None:
        return None

    selected_positions: dict[int, tuple[int, ...]] = {}
    if isinstance(raw_emphasis, list):
        for item in raw_emphasis:
            if not isinstance(item, dict):
                continue
            try:
                line_val = item.get("line")
                if line_val is not None:
                    line_idx = int(line_val) - 1
                else:
                    line_idx = int(item["line_index"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (0 <= line_idx < n_lines):
                continue
            n_syll = norm_lines[line_idx].syllables
            raw_pos_list = item.get("positions")
            if raw_pos_list is None:
                raw_pos_list = item.get("syllable_positions")
            chosen: tuple[int, ...] = ()
            for raw_pos in raw_pos_list or ():
                try:
                    pos = int(raw_pos)
                except (TypeError, ValueError):
                    continue
                if 1 <= pos <= n_syll:
                    # Tránh nhấn tiếng mở đầu bài thơ (dễ gằn/biến âm) và tối đa 1 tiếng/dòng.
                    if line_idx == 0 and pos == 1:
                        continue
                    chosen = (pos,)
                    break
            if chosen:
                selected_positions[line_idx] = chosen
    elif isinstance(raw_emphasis_lines, list):
        for item in raw_emphasis_lines:
            try:
                line_no = int(item)
            except (TypeError, ValueError):
                continue
            line_idx = line_no - 1
            if 0 <= line_idx < n_lines and norm_lines[line_idx].syllables > 0:
                end_pos = norm_lines[line_idx].syllables
                if line_idx == 0 and end_pos == 1:
                    continue
                selected_positions[line_idx] = (end_pos,)
    else:
        return None

    # Giới hạn tối đa ~50% số dòng có nhấn để tránh cả bài bị nhấn sến.
    max_lines = max(1, (n_lines + 1) // 2)
    kept_indexes = set(sorted(selected_positions)[:max_lines])
    spans: list[EmphasisSpan] = []
    for idx in range(n_lines):
        if idx in kept_indexes:
            spans.append(EmphasisSpan(line_index=idx, syllable_positions=selected_positions[idx]))
        else:
            spans.append(EmphasisSpan(line_index=idx, syllable_positions=()))
    return tuple(spans)


def _sanitize_markup_tags(
    raw_tags: Any,
    norm_lines: list[Any],
    line_caesura: dict[int, tuple[int, ...]],
    *,
    segment_count: int | None = None,
) -> dict[int, tuple[tuple[int, str], ...]]:
    """Lọc & ép ngưỡng chống sến cho Gemini markup tags theo dòng (<= 1 <breath>/Phân khúc, tối đa 3/bài)."""
    if not isinstance(raw_tags, list) or not norm_lines:
        return {}

    n_lines = len(norm_lines)
    total_syll = sum(int(getattr(ln, "syllables", 0)) for ln in norm_lines)
    est_segments = (
        max(1, segment_count)
        if segment_count is not None
        else max(1, (n_lines + 9) // 10, (total_syll + 79) // 80)
    )
    max_vocal_tags = min(3, est_segments)
    vocal_count = 0
    sigh_count = 0
    long_pause_count = 0
    out: dict[int, tuple[tuple[int, str], ...]] = {}

    for item in raw_tags:
        if not isinstance(item, dict):
            continue
        try:
            line_val = item.get("line")
            if line_val is not None:
                line_idx = int(line_val) - 1
            else:
                line_idx = int(item["line_index"])
            pos = int(item.get("position", 0))
            tag = normalize_markup_tag(item.get("tag"))
        except (KeyError, TypeError, ValueError):
            continue

        if tag not in POETRY_MARKUP_TAGS:
            continue
        if not (0 <= line_idx < n_lines):
            continue
        # Tối đa 1 markup tag mỗi dòng để tránh chồng tag gây sến.
        if line_idx in out:
            continue

        n_syll = norm_lines[line_idx].syllables
        if not (0 <= pos <= n_syll):
            continue
        is_last_line = line_idx == n_lines - 1
        sylls = _line_syllables(norm_lines[line_idx].original)

        if tag in GEMINI_PAUSE_TAGS:
            if pos == 0:
                continue
            if tag == "<short pause>":
                # Ngắt nhẹ giữa dòng đã có ở line_caesura, tự động cuối dòng, hoặc đã có dấu câu.
                if (
                    pos == n_syll
                    or pos in line_caesura.get(line_idx, ())
                    or _token_has_punct(sylls, pos, _MIDLINE_PAUSE_PUNCT)
                ):
                    continue
            elif tag == "<long pause>":
                if is_last_line and pos == n_syll:
                    continue
                # Đã có dấu kết câu (`.`/`…`/`?`/`!`) giữa khổ -> tránh `. <long pause>` dư thừa.
                if _token_has_punct(sylls, pos, _TERMINAL_PAUSE_PUNCT):
                    continue
                if long_pause_count >= 1:
                    continue
                long_pause_count += 1
        elif tag in VOCAL_MARKUP_TAGS:
            if is_last_line and pos == n_syll:
                continue
            if vocal_count >= max_vocal_tags:
                continue
            if tag == "<sigh>" and sigh_count >= 1:
                continue
            vocal_count += 1
            if tag == "<sigh>":
                sigh_count += 1

        out[line_idx] = ((pos, tag),)
    return out


def validate_rhythm_suggestion(
    raw_text: str,
    poem: str,
    *,
    title: str = "",
    author: str = "",
    rhythm_book: RhythmBook | None = None,
) -> RhythmSuggestion:
    """Parse JSON từ text model và ép các guard chống sến / chống chặt vụn."""
    book = rhythm_book or load_rhythm_book()
    norm = normalize(poem, title=title, author=author, rhythm=book.get())
    data = _extract_json(raw_text)

    requested_preset = str(data.get("preset") or "").strip()
    if requested_preset in book.presets:
        preset_name = requested_preset
    elif "tu_nhien" in book.presets:
        preset_name = "tu_nhien"
    else:
        preset_name = book.selected
    base = book.get(preset_name)

    line_caesura = _sanitize_line_breaks(
        data.get("line_breaks"), norm.lines, base, norm.meter
    )
    pause_seconds = _sanitize_pause_seconds(data.get("pause_seconds"), base)
    line_tags = _sanitize_markup_tags(
        data.get("markup_tags"),
        norm.lines,
        line_caesura,
        segment_count=len(norm.segments) or 1,
    )
    emphasis_spans = _sanitize_emphasis(
        data.get("emphasis"),
        data.get("emphasis_lines"),
        len(norm.lines),
        norm.lines,
    )

    rhythm = RhythmPreset(
        name=base.name,
        label=f"{base.label} (AI)",
        caesura=base.caesura,
        pause_seconds=pause_seconds,
        line_caesura=line_caesura,
        line_tags=line_tags,
    )
    style_hint, _ = sanitize_style_prompt(str(data.get("style_hint") or ""))
    reason = " ".join(str(data.get("reason") or "").split())
    return RhythmSuggestion(
        preset_name=preset_name,
        rhythm=rhythm,
        emphasis_spans=emphasis_spans,
        style_hint=style_hint,
        reason=reason,
    )


async def suggest_rhythm(
    text_provider: TextProvider,
    poem: str,
    *,
    title: str = "",
    author: str = "",
    rhythm_book: RhythmBook | None = None,
    **options,
) -> tuple[RhythmSuggestion, TextResult]:
    """Gọi duy nhất TextProvider; validate + clamp nhịp tự nhiên, không gọi TTS."""
    book = rhythm_book or load_rhythm_book()
    prompt = build_rhythm_prompt(
        poem, title=title, author=author, rhythm_book=book
    )
    call_options = {"max_output_tokens": 4096, "temperature": 0.3, **options}
    result = await text_provider.complete(prompt, **call_options)
    try:
        suggestion = validate_rhythm_suggestion(
            result.text,
            poem,
            title=title,
            author=author,
            rhythm_book=book,
        )
    except RhythmSuggestionError as exc:
        raise RhythmSuggestionError(str(exc), result=result) from None
    return suggestion, result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="short-poem-rhythm-suggest",
        description="Gợi ý Preset nhịp và ngắt dòng tự nhiên qua text model.",
    )
    parser.add_argument("poem_file")
    parser.add_argument("--title", default="")
    parser.add_argument("--author", default="")
    parser.add_argument("--fake", action="store_true", help="dùng FakeTextProvider")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    config = Config.load()
    try:
        provider = build_text_provider(config, fake=args.fake)
    except (TextConfigError, ValueError) as exc:
        sys.exit(f"Không tạo được text provider: {exc}")

    poem = Path(args.poem_file).read_text(encoding="utf-8")
    try:
        suggestion, result = asyncio.run(
            suggest_rhythm(provider, poem, title=args.title, author=args.author)
        )
    except RhythmSuggestionError as exc:
        cost = (
            exc.result.cost.usd
            if exc.result is not None and exc.result.cost is not None
            else 0.0
        )
        sys.exit(f"Gợi ý nhịp không hợp lệ: {exc}\ncost_usd={cost:.6f}")
    except ProviderHTTPError as exc:
        sys.exit(f"Provider error {exc.status}: {exc}")

    cost = result.cost.usd if result.cost else 0.0
    payload = {
        "preset": suggestion.preset_name,
        "rhythm_config": suggestion.rhythm.to_dict(),
        "markup_tags": format_markup_tags_payload(suggestion.rhythm),
        "emphasis": (
            [
                {
                    "line_index": span.line_index,
                    "syllable_positions": list(span.syllable_positions),
                }
                for span in suggestion.emphasis_spans
            ]
            if suggestion.emphasis_spans is not None
            else None
        ),
        "style_hint": suggestion.style_hint,
        "reason": suggestion.reason,
        "cost_usd": cost,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"preset={suggestion.preset_name}")
        print(f"pause_seconds={suggestion.rhythm.pause_seconds}")
        print(f"line_caesura={suggestion.rhythm.line_caesura}")
        if suggestion.style_hint:
            print(f"style_hint={suggestion.style_hint}")
        if suggestion.reason:
            print(f"reason={suggestion.reason}")
        print(f"cost_usd={cost:.6f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
