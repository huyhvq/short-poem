from pipeline.spell import spell_number, spell_numbers, spell_year


def test_units():
    assert spell_number(0) == "không"
    assert spell_number(5) == "năm"
    assert spell_number(9) == "chín"


def test_teens():
    assert spell_number(10) == "mười"
    assert spell_number(11) == "mười một"
    assert spell_number(14) == "mười bốn"
    assert spell_number(15) == "mười lăm"


def test_tens():
    assert spell_number(20) == "hai mươi"
    assert spell_number(21) == "hai mươi mốt"
    assert spell_number(24) == "hai mươi tư"
    assert spell_number(25) == "hai mươi lăm"
    assert spell_number(55) == "năm mươi lăm"
    assert spell_number(99) == "chín mươi chín"


def test_hundreds():
    assert spell_number(100) == "một trăm"
    assert spell_number(105) == "một trăm lẻ năm"
    assert spell_number(234) == "hai trăm ba mươi tư"


def test_years():
    assert spell_year(2000) == "hai nghìn"
    assert spell_year(2005) == "hai nghìn không trăm linh năm"
    assert spell_year(1005) == "một nghìn không trăm linh năm"
    assert spell_year(2026) == "hai nghìn không trăm hai mươi sáu"
    assert spell_year(1999) == "một nghìn chín trăm chín mươi chín"


def test_spell_numbers_text():
    text, warnings = spell_numbers("năm 2026 và ngày 3/2")
    assert text == "năm hai nghìn không trăm hai mươi sáu và ngày ba tháng hai"
    assert warnings == []


def test_spell_numbers_for_ear_extended_cases():
    text, warnings = spell_numbers(
        "Từ 1930–1945, ngày 30/4/1975, 15000 người, 12,5% ở thế kỷ XX tại TP.HCM."
    )
    assert "một nghìn chín trăm ba mươi đến một nghìn chín trăm bốn mươi lăm" in text
    assert "ba mươi tháng tư năm một nghìn chín trăm bảy mươi lăm" in text
    assert "mười lăm nghìn người" in text
    assert "mười hai phẩy năm phần trăm" in text
    assert "thế kỷ hai mươi" in text
    assert "Thành phố Hồ Chí Minh" in text
    assert warnings == []

    dot_pct, _ = spell_numbers("tăng 12.5% và tỷ lệ 0,05")
    assert "mười hai phẩy năm phần trăm" in dot_pct
    assert "không phẩy không năm" in dot_pct


def test_invalid_date_does_not_spell_invalid_month():
    text, _ = spell_numbers("tỷ lệ 3/15")
    assert "tháng mười lăm" not in text


def test_unhandled_number_warns():
    text, warnings = spell_numbers("số 1234567890")
    assert text == "số 1234567890"
    assert any("1234567890" in w for w in warnings)
