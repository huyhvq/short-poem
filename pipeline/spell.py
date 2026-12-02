"""`spell_numbers()` — viết số/ngày/năm/La Mã/viết tắt ra chữ, tất định.

Gemini API không có param `text_normalization` (xem docs/research/gemini-direct-api.md),
nên ta tự viết số thành chữ trước khi gửi TTS. Những gì không xử lý được sẽ được đánh
dấu (warning) để preview báo cho người dùng viết ra chữ.
"""
from __future__ import annotations

import re
import unicodedata

from .rhythm import normalize_markup_tag

UNITS = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]

_ROMAN_MAP: dict[str, str] = {
    "I": "một",
    "II": "hai",
    "III": "ba",
    "IV": "bốn",
    "V": "năm",
    "VI": "sáu",
    "VII": "bảy",
    "VIII": "tám",
    "IX": "chín",
    "X": "mười",
    "XI": "mười một",
    "XII": "mười hai",
    "XIII": "mười ba",
    "XIV": "mười bốn",
    "XV": "mười lăm",
    "XVI": "mười sáu",
    "XVII": "mười bảy",
    "XVIII": "mười tám",
    "XIX": "mười chín",
    "XX": "hai mươi",
    "XXI": "hai mươi mốt",
}

DEFAULT_ABBREV_MAP: dict[str, str] = {
    "TP.HCM": "Thành phố Hồ Chí Minh",
    "TPHCM": "Thành phố Hồ Chí Minh",
    "TP.": "Thành phố",
    "HN": "Hà Nội",
    "VN": "Việt Nam",
    "NXB": "Nhà xuất bản",
    "GS": "Giáo sư",
    "TS": "Tiến sĩ",
}


def _teens_unit(u: int) -> str:
    # sau "mười" (10–19): 15 -> "mười lăm"; 14 -> "mười bốn"; 11 -> "mười một"
    if u == 5:
        return "lăm"
    return UNITS[u]


def _tens_unit(u: int) -> str:
    # sau "mươi" (20–99): 1->mốt, 4->tư, 5->lăm
    if u == 1:
        return "mốt"
    if u == 4:
        return "tư"
    if u == 5:
        return "lăm"
    return UNITS[u]


def _spell_0_99(n: int) -> str:
    if n < 10:
        return UNITS[n]
    if n < 20:
        if n == 10:
            return "mười"
        return "mười " + _teens_unit(n - 10)
    tens, unit = divmod(n, 10)
    head = UNITS[tens] + " mươi"
    if unit == 0:
        return head
    return head + " " + _tens_unit(unit)


def _spell_0_999(n: int, *, zero_hundred: bool = False) -> str:
    if n < 100 and not zero_hundred:
        return _spell_0_99(n)
    hundreds, rest = divmod(n, 100)
    head = UNITS[hundreds] + " trăm"
    if rest == 0:
        return head
    if rest < 10:
        sep = "linh" if zero_hundred else "lẻ"
        return f"{head} {sep} {UNITS[rest]}"
    return head + " " + _spell_0_99(rest)


def spell_number(n: int) -> str:
    """Viết số nguyên 0–999 thành chữ tiếng Việt."""
    if not (0 <= n <= 999):
        raise ValueError(f"số ngoài khoảng 0–999: {n}")
    return _spell_0_999(n)


def spell_int_vi(n: int) -> str:
    """Viết số nguyên tiếng Việt chuẩn từ 0 đến 999.999.999."""
    if not (0 <= n <= 999_999_999):
        raise ValueError(f"số ngoài khoảng 0–999999999: {n}")
    if n == 0:
        return "không"
    scales = [(1_000_000, "triệu"), (1_000, "nghìn")]
    parts: list[str] = []
    rem = n
    started = False
    for value, label in scales:
        if rem >= value:
            chunk, rem = divmod(rem, value)
            parts.append(f"{_spell_0_999(chunk, zero_hundred=started)} {label}")
            started = True
    if rem > 0:
        parts.append(_spell_0_999(rem, zero_hundred=started))
    return " ".join(parts)


def spell_year(year: int) -> str:
    """Viết năm 1000–2099 thành chữ tiếng Việt (vd 2026 -> "hai nghìn không trăm hai mươi sáu")."""
    if not (1000 <= year <= 2099):
        raise ValueError(f"năm ngoài khoảng 1000–2099: {year}")
    return spell_int_vi(year)


_ROMAN_CONTEXT_RE = re.compile(
    r"\b(thế\s+kỷ|chương|phần|khổ|mục)\s+(XXI|XX|XIX|XVIII|XVII|XVI|XV|XIV|XIII|XII|XI|X|IX|VIII|VII|VI|V|IV|III|II|I)\b",
    re.IGNORECASE,
)
_YEAR_RANGE_RE = re.compile(r"\b(1\d{3}|20\d{2})\s*[-–—]\s*(1\d{3}|20\d{2})\b")
_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b")
_PERCENT_RE = re.compile(r"(\d+)(?:[.,](\d+))?\s*%")
_DECIMAL_RE = re.compile(r"\b(\d+),(\d+)\b|\b(\d+)\.(\d{1,2})\b(?!\d)")
_ABBREV_RE = re.compile(
    r"(?<!\w)(?:" + "|".join(re.escape(k) for k in sorted(DEFAULT_ABBREV_MAP, key=len, reverse=True)) + r")(?!\w)"
)
_ABBREV_LOWER = {k.casefold(): v for k, v in DEFAULT_ABBREV_MAP.items()}


def _spell_fractional_digits(frac: str) -> str:
    """Đọc phần thập phân, giữ các số `0` đứng đầu (vd `05` -> `không năm`)."""
    zeros = len(frac) - len(frac.lstrip("0"))
    parts = ["không"] * zeros
    rest = frac.lstrip("0")
    if rest:
        n_rest = int(rest)
        if n_rest <= 999_999_999:
            parts.append(spell_int_vi(n_rest))
        else:
            parts.extend(spell_number(int(ch)) for ch in rest)
    return " ".join(parts)


def _spell_decimal(whole: str, frac: str) -> str | None:
    w_num = int(whole)
    if w_num > 999_999_999 or len(frac) > 9:
        return None
    return f"{spell_int_vi(w_num)} phẩy {_spell_fractional_digits(frac)}"


def spell_numbers(text: str) -> tuple[str, list[str]]:
    """Thay viết tắt, La Mã ngữ cảnh, khoảng năm, ngày/tháng, %, số thập phân & số nguyên thành chữ."""
    warnings: list[str] = []

    out = _ABBREV_RE.sub(lambda m: _ABBREV_LOWER[m.group(0).casefold()], text)
    out = _ROMAN_CONTEXT_RE.sub(
        lambda m: f"{m.group(1)} {_ROMAN_MAP[m.group(2).upper()]}", out
    )
    out = _YEAR_RANGE_RE.sub(
        lambda m: f"{spell_year(int(m.group(1)))} đến {spell_year(int(m.group(2)))}",
        out,
    )

    def _date(m: re.Match) -> str:
        d = int(m.group(1))
        mo = int(m.group(2))
        if not (1 <= d <= 31 and 1 <= mo <= 12):
            return m.group(0)
        mo_word = "tư" if mo == 4 else spell_number(mo)
        # Không tự thêm "ngày": người dùng thường đã viết "ngày 3/2".
        parts = f"{spell_number(d)} tháng {mo_word}"
        if m.group(3):
            y = int(m.group(3))
            if y < 100:
                y += 2000
            if 1000 <= y <= 2099:
                parts += f" năm {spell_year(y)}"
            else:
                warnings.append(f"không thể viết năm thành chữ: {m.group(3)}")
        return parts

    out = _DATE_RE.sub(_date, out)

    def _percent(m: re.Match) -> str:
        whole, frac = m.group(1), m.group(2)
        if frac is not None:
            spelled_dec = _spell_decimal(whole, frac)
            if spelled_dec is not None:
                return f"{spelled_dec} phần trăm"
            return m.group(0)
        w_num = int(whole)
        if w_num <= 999_999_999:
            return f"{spell_int_vi(w_num)} phần trăm"
        return m.group(0)

    def _decimal(m: re.Match) -> str:
        whole = m.group(1) if m.group(1) is not None else m.group(3)
        frac = m.group(2) if m.group(2) is not None else m.group(4)
        return _spell_decimal(whole, frac) or m.group(0)

    out = _PERCENT_RE.sub(_percent, out)
    out = _DECIMAL_RE.sub(_decimal, out)

    def _num(m: re.Match) -> str:
        token = m.group(0)
        n = int(token)
        if n <= 999_999_999:
            return spell_int_vi(n)
        warnings.append(f"không thể viết số thành chữ: {token}")
        return token

    out = re.sub(r"\d+", _num, out)
    return out, warnings


_ANGLE_TAG_RE = re.compile(r"<[^>]*>")
_SPEAKER_PREFIX_RE = re.compile(
    r"^\s*(?:speaker\s*[a-z0-9]+|giọng\s*(?:đọc|nữ|nam)?|người\s*đọc|dẫn\s*thơ|lời\s*dẫn|đọc\s+[^:]{1,25})\s*:\s*",
    re.IGNORECASE,
)
_BRACKET_NOTE_RE = re.compile(r"\[[^\]\n]{1,80}\]")
_LEADING_DASH_RE = re.compile(r"^\s*(?:--|—|–|-)\s+")
_INLINE_DASH_RE = re.compile(r"\s+(?:--|—|–|-)\s+")
_ELLIPSIS_RE = re.compile(r"(?:\.\s*){3,}|…+")
_QUOTE_TRANS = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "„": '"', "‟": '"'})


def validate_angle_tags(text: str) -> str:
    """Chuẩn hoá mọi `<...>` hợp lệ sang dạng chuẩn Gemini hoặc raise ValueError."""
    def _check(m: re.Match) -> str:
        return normalize_markup_tag(m.group(0))

    return _ANGLE_TAG_RE.sub(_check, text)


def clean_text_for_ear(text: str) -> tuple[str, list[str]]:
    """Làm sạch văn bản cho tai nghe: NFC, validate `<tag>`, gỡ speaker/ghi chú `[...]`, dọn dấu câu rời."""
    warnings: list[str] = []
    s = unicodedata.normalize("NFC", text or "").strip()
    if not s:
        return "", warnings

    s = validate_angle_tags(s)

    if _SPEAKER_PREFIX_RE.match(s):
        s = _SPEAKER_PREFIX_RE.sub("", s, count=1)
        warnings.append("Đã gỡ nhãn người đọc/chỉ dẫn đầu dòng khỏi Văn bản đọc.")
    if _BRACKET_NOTE_RE.search(s):
        s = _BRACKET_NOTE_RE.sub(" ", s)
        warnings.append("Đã gỡ ghi chú trong ngoặc vuông [...] khỏi Văn bản đọc.")

    s = _LEADING_DASH_RE.sub("", s)
    s = _INLINE_DASH_RE.sub(", ", s)
    s = _ELLIPSIS_RE.sub("…", s)
    s = s.translate(_QUOTE_TRANS)
    s = re.sub(r"\s+([,.;:?!…])", r"\1", s)
    s = " ".join(s.split())
    return s, warnings
