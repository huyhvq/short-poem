import pytest

from pipeline.normalize import count_syllables, detect_meter, normalize

LUC_BAT = "Trăm năm trong cõi người ta\nChữ tài chữ mệnh khéo là ghét nhau"


def test_count_syllables():
    assert count_syllables("Trăm năm trong cõi người ta") == 6
    assert count_syllables("Chữ tài chữ mệnh khéo là ghét nhau") == 8


def test_detect_meter():
    assert detect_meter([6, 8]) == "luc_bat"
    assert detect_meter([6, 8, 6, 8]) == "luc_bat"
    assert detect_meter([7]) == "that_ngon"
    assert detect_meter([5, 7]) == "tu_do"


def test_luc_bat_speech_text():
    result = normalize(LUC_BAT)
    assert result.meter == "luc_bat"
    assert result.syllable_counts == [6, 8]
    assert result.speech_text == (
        "Trăm năm <short pause> trong cõi <short pause> người TA <short pause> "
        "Chữ tài chữ mệnh <short pause> khéo là ghét NHAU."
    )


def test_luc_bat_pause_plan():
    result = normalize(LUC_BAT)
    assert [p.kind for p in result.pause_plan] == ["ngat", "ngat", "nghi_dong", "ngat"]
    assert result.pause_plan[2].kind == "nghi_dong"
    assert result.pause_plan[2].line_index == 0


def test_that_ngon():
    # "Trời thu xanh ngắt mấy tầng cao" — Nguyễn Khuyến, đúng 7 Tiếng.
    result = normalize("Trời thu xanh ngắt mấy tầng cao")
    assert result.meter == "that_ngon"
    assert result.speech_text == "Trời thu <short pause> xanh ngắt <short pause> mấy tầng CAO."


def test_tu_do_no_caesura():
    result = normalize("Gió\nthoảng qua thềm\nrất khẽ")
    assert result.meter == "tu_do"
    assert result.speech_text == "GIÓ <short pause> thoảng qua THỀM <short pause> rất KHẼ."


def test_punctuation_preserved():
    result = normalize("Trời mưa?")
    assert result.speech_text == "Trời MƯA?"


def test_final_punctuation_added():
    result = normalize("Một dòng")
    assert result.speech_text == "Một DÒNG."


def test_stanza_gets_long_pause():
    poem = (
        "Trăm năm trong cõi người ta\n"
        "Chữ tài chữ mệnh khéo là ghét nhau\n"
        "\n"
        "Làn thu thủy nét xuân sơn\n"
        "Hoa ghen thua thắm liễu hờn kém xanh"
    )
    result = normalize(poem)
    assert result.meter == "luc_bat"
    assert result.syllable_counts == [6, 8, 6, 8]
    assert any(p.kind == "nghi_kho" and p.line_index == 1 for p in result.pause_plan)


def test_spell_numbers_integrated():
    result = normalize("năm 2026")
    assert "hai nghìn hai mươi" in result.speech_text
    assert "SÁU" in result.speech_text  # Tiếng cuối được Nhấn HOA


def test_apply_respell_and_normalize():
    from pipeline.normalize import apply_respell

    assert apply_respell("Gọi ĐT nhé", {"ĐT": "điện thoại"}) == "Gọi điện thoại nhé"
    result = normalize("Gọi ĐT nhé", respell_map={"ĐT": "điện thoại"})
    assert "điện thoại" in result.speech_text
    assert "ĐT" not in result.speech_text


def test_respell_matches_line_final_emphasis_word():
    """Respell chạy trước Nhấn nên Từ cuối Dòng (chỗ gieo vần) vẫn được thay."""
    poem = "Trăm năm trong cõi Kiều"
    result = normalize(poem, respell_map={"Kiều": "Kiêu"})
    assert result.speech_text.endswith("cõi KIÊU.")
    assert "KIỀU" not in result.speech_text
    assert result.original_text == poem


def test_missing_angle_tags_fails():
    class NoTags:
        supports_angle_tags = False
        supports_caps_emphasis = True

    with pytest.raises(ValueError):
        normalize("Một dòng", capabilities=NoTags())
