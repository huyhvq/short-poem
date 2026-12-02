"""Hằng số và bộ chuẩn hóa Style dùng chung (tách biệt với Giọng, tránh voice drift)."""
from __future__ import annotations

import re

DEFAULT_STYLE = (
    "Lyrical Northern Hanoi female voice, deep warm tone, slow deliberate recitation, "
    "tender and solemn emotion, long pauses between lines, calm studio recording."
)
MAX_STYLE_WORDS = 16

_FORBIDDEN_STYLE_PHRASES = re.compile(
    r"\b(?:"
    r"long\s+pauses?\s+between\s+lines"
    r"|vietnamese(?:\s+voice)?"
    r"|hanoi(?:\s+accent)?|saigon(?:\s+accent)?"
    r"|northern|southern|central"
    r"|female|male|woman|man|girl|boy"
    r"|\d+\s*-?\s*year\s*-?\s*old"
    r"|suited\s+for\s+[^,.;]+"
    r")\b",
    re.IGNORECASE,
)

_RECITATION_RE = re.compile(r"\b(?:poetic\s+)?recitation\b", re.IGNORECASE)
_VERSE_RE = re.compile(r"\bpoetry\s+reading\b", re.IGNORECASE)


def normalize_style_prompt(
    style: str | None,
    *,
    fallback: str = DEFAULT_STYLE,
) -> str:
    """Chuẩn hoá khoảng trắng cho Style người dùng nhập mà giữ nguyên nội dung."""
    raw = " ".join(str(style or "").strip().split())
    return raw or fallback


def sanitize_style_prompt(
    style: str | None,
    *,
    fallback: str = DEFAULT_STYLE,
    max_words: int = MAX_STYLE_WORDS,
) -> tuple[str, list[str]]:
    """Làm sạch Style: bỏ thuộc tính nhân khẩu học của Giọng và giới hạn độ dài <= 16 từ."""
    raw = " ".join(str(style or "").strip().split())
    if not raw:
        return fallback, []

    warnings: list[str] = []
    cleaned = _FORBIDDEN_STYLE_PHRASES.sub("", raw)
    # Gỡ từ "voice" đứng rời sau khi đã bỏ tính từ vùng/giới tính (nhưng giữ "warm tone" v.v.)
    cleaned = re.sub(r"\bvoice\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*,\s*(?:,\s*)+", ", ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.;")
    if cleaned != raw:
        warnings.append(
            "Style đã được gỡ các từ khóa nhân khẩu học/khoảng nghỉ dài (để Giọng và Pause tag kiểm soát)."
        )

    words = cleaned.split()
    if not words:
        return fallback, warnings
    if len(words) > max_words:
        cleaned = " ".join(words[:max_words]).rstrip(" ,.;")
        warnings.append(f"Style dài quá {max_words} từ — đã rút gọn thành {cleaned!r}.")
    return cleaned, warnings


def derive_intro_style(poem_style: str | None) -> str:
    """Chuyển Style của Bài thơ sang sắc thái tự sự mượt mà cho Dẫn thơ (0đ, tất định)."""
    base = normalize_style_prompt(poem_style, fallback=DEFAULT_STYLE)
    if _RECITATION_RE.search(base):
        derived = _RECITATION_RE.sub("literary narration", base)
    elif _VERSE_RE.search(base):
        derived = _VERSE_RE.sub("literary narration", base)
    else:
        derived = f"{base}, smooth literary narration"
    return normalize_style_prompt(derived, fallback=DEFAULT_STYLE)


DEFAULT_INTRO_STYLE = derive_intro_style(DEFAULT_STYLE)
