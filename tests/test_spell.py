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
    assert spell_year(2005) == "hai nghìn lẻ năm"
    assert spell_year(2026) == "hai nghìn hai mươi sáu"
    assert spell_year(1999) == "một nghìn chín trăm chín mươi chín"


def test_spell_numbers_text():
    text, warnings = spell_numbers("năm 2026 và ngày 3/2")
    assert text == "năm hai nghìn hai mươi sáu và ngày ba tháng hai"
    assert warnings == []


def test_unhandled_number_warns():
    text, warnings = spell_numbers("số 12345")
    assert text == "số 12345"
    assert any("12345" in w for w in warnings)
