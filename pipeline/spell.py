"""`spell_numbers()` — viết số/ngày/năm ra chữ, tất định.

Gemini API không có param `text_normalization` (xem docs/research/gemini-direct-api.md),
nên ta tự viết số thành chữ trước khi gửi TTS. Những gì không xử lý được sẽ được đánh
dấu (warning) để preview báo cho người dùng viết ra chữ.
"""
from __future__ import annotations

import re

UNITS = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]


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
    head = ["hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"][tens - 2] + " mươi"
    if unit == 0:
        return head
    return head + " " + _tens_unit(unit)


def _spell_0_999(n: int) -> str:
    if n < 100:
        return _spell_0_99(n)
    hundreds, rest = divmod(n, 100)
    head = UNITS[hundreds] + " trăm"
    if rest == 0:
        return head
    if rest < 10:
        return head + " lẻ " + UNITS[rest]
    return head + " " + _spell_0_99(rest)


def spell_number(n: int) -> str:
    """Viết số nguyên 0–999 thành chữ tiếng Việt."""
    if not (0 <= n <= 999):
        raise ValueError(f"số ngoài khoảng 0–999: {n}")
    return _spell_0_999(n)


def spell_year(year: int) -> str:
    """Viết năm 1000–2099 thành chữ tiếng Việt (vd 2026 -> "hai nghìn hai mươi sáu")."""
    if not (1000 <= year <= 2099):
        raise ValueError(f"năm ngoài khoảng 1000–2099: {year}")
    thousands, rest = divmod(year, 1000)
    if rest == 0:
        return UNITS[thousands] + " nghìn"
    if rest < 10:
        return f"{UNITS[thousands]} nghìn lẻ {UNITS[rest]}"
    if rest < 100:
        return f"{UNITS[thousands]} nghìn {_spell_0_99(rest)}"
    return f"{UNITS[thousands]} nghìn {_spell_0_999(rest)}"


_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b")


def spell_numbers(text: str) -> tuple[str, list[str]]:
    """Thay số/ngày/năm trong `text` bằng chữ. Trả (text mới, danh sách warning)."""
    warnings: list[str] = []

    def _date(m: re.Match) -> str:
        d = int(m.group(1))
        mo = int(m.group(2))
        # Không tự thêm "ngày": người dùng thường đã viết "ngày 3/2".
        parts = f"{spell_number(d)} tháng {spell_number(mo)}"
        if m.group(3):
            y = int(m.group(3))
            if y < 100:
                y += 2000
            if 1000 <= y <= 2099:
                parts += f" năm {spell_year(y)}"
            else:
                warnings.append(f"không thể viết năm thành chữ: {m.group(3)}")
        return parts

    out = _DATE_RE.sub(_date, text)

    def _num(m: re.Match) -> str:
        token = m.group(0)
        n = int(token)
        if n <= 999:
            return spell_number(n)
        if 1000 <= n <= 2099:
            return spell_year(n)
        warnings.append(f"không thể viết số thành chữ: {token}")
        return token

    out = re.sub(r"\d+", _num, out)
    return out, warnings
