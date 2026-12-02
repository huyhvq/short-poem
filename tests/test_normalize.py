import pytest

from pipeline.normalize import (
    apply_speech_text_override,
    count_syllables,
    detect_meter,
    normalize,
    split_speech_segments,
)
from pipeline.types import EmphasisSpan

LUC_BAT = "Trăm năm trong cõi người ta\nChữ tài chữ mệnh khéo là ghét nhau"


def test_count_syllables():
    assert count_syllables("Trăm năm trong cõi người ta") == 6
    assert count_syllables("Chữ tài chữ mệnh khéo là ghét nhau") == 8


def test_detect_meter():
    assert detect_meter([6, 8]) == "luc_bat"
    assert detect_meter([6, 8, 6, 8]) == "luc_bat"
    assert detect_meter([7]) == "that_ngon"
    assert detect_meter([5, 7]) == "tu_do"


def test_luc_bat_speech_text_uses_tu_nhien_and_no_auto_caps():
    result = normalize(LUC_BAT)
    assert result.meter == "luc_bat"
    assert result.syllable_counts == [6, 8]
    # Preset mặc định tu_nhien + ADR-0012 không tự động viết HOA cuối mỗi Dòng.
    assert result.speech_text == (
        "Trăm năm <short pause> trong cõi người ta <short pause> "
        "Chữ tài chữ mệnh <short pause> khéo là ghét nhau."
    )
    assert result.segments == (result.speech_text,)


def test_luc_bat_pause_plan():
    result = normalize(LUC_BAT)
    assert [p.kind for p in result.pause_plan] == ["ngat", "nghi_dong", "ngat"]
    assert result.pause_plan[1].kind == "nghi_dong"
    assert result.pause_plan[1].line_index == 0


def test_that_ngon():
    # "Trời thu xanh ngắt mấy tầng cao" — Nguyễn Khuyến, đúng 7 Tiếng.
    result = normalize("Trời thu xanh ngắt mấy tầng cao")
    assert result.meter == "that_ngon"
    assert result.speech_text == "Trời thu xanh ngắt <short pause> mấy tầng cao."


def test_tu_do_no_caesura():
    result = normalize("Gió\nthoảng qua thềm\nrất khẽ")
    assert result.meter == "tu_do"
    assert result.speech_text == "Gió <short pause> thoảng qua thềm <short pause> rất khẽ."


def test_punctuation_preserved():
    result = normalize("Trời mưa?")
    assert result.speech_text == "Trời mưa?"


def test_final_punctuation_added():
    result = normalize("Một dòng")
    assert result.speech_text == "Một dòng."


def test_stanza_gets_pause_without_stacking_on_period():
    poem = (
        "Đêm nay, trời lặng như tờ.\n"
        "Nghe lòng khẽ lay.\n"
        "\n"
        "Khổ sau tiếp nối nhẹ nhàng"
    )
    result = normalize(poem)
    assert any(p.kind == "nghi_kho" and p.line_index == 1 for p in result.pause_plan)
    # Dấu chấm cuối khổ không bị bồi `. <long pause>` mà chỉ đệm nhẹ `<short pause>`.
    assert "lay. <long pause>" not in result.speech_text
    assert "lay. <short pause>" in result.speech_text


def test_semicolon_suppresses_trailing_short_pause():
    poem = "Bao cô thôn nữ hát trên đồi;\nNgày mai trong đám xuân xanh ấy"
    result = normalize(poem)
    assert "đồi; <short pause>" not in result.speech_text
    assert "đồi; Ngày mai" in result.speech_text


def test_spell_numbers_and_respell_run_before_syllable_count():
    result = normalize("năm 2026\nGọi ĐT nhé", respell_map={"ĐT": "điện thoại"})
    assert "năm hai nghìn không trăm hai mươi sáu" in result.speech_text
    assert "Gọi điện thoại nhé." in result.speech_text
    # "năm hai nghìn không trăm hai mươi sáu" = 8 Tiếng; "Gọi điện thoại nhé" = 4 Tiếng
    assert result.syllable_counts == [8, 4]


def test_ear_cleaning_strips_speaker_notes_and_leading_dash_with_warnings():
    poem = "Giọng nữ: – Ngày mai [thở khẽ] -- trời lại sáng..."
    result = normalize(poem)
    assert "Giọng nữ" not in result.speech_text
    assert "[thở khẽ]" not in result.speech_text
    assert not result.speech_text.startswith("–")
    assert "sáng…" in result.speech_text
    assert len(result.warnings) >= 2


def test_invalid_angle_tag_raises_value_error():
    with pytest.raises(ValueError, match="Markup tag"):
        normalize("Trăm năm <pause 1s> trong cõi")

    norm = normalize(LUC_BAT)
    with pytest.raises(ValueError, match="Markup tag"):
        apply_speech_text_override(norm, "Trăm năm <đọc chậm> trong cõi.")


def test_manual_override_keeps_caps_and_warns_on_first_word_caps():
    norm = normalize(LUC_BAT)
    text, edited, warn = apply_speech_text_override(
        norm,
        "TRĂM năm trong cõi người ta <short pause> Chữ tài chữ mệnh khéo là ghét nhau.",
    )
    assert edited is True
    assert text.startswith("TRĂM")
    assert warn is not None and "đầu" in warn.lower()


def test_respell_matches_explicit_emphasis_word():
    """Respell chạy trước Nhấn nên Từ cuối Dòng (khi được Nhấn tường minh) vẫn được thay."""
    poem = "Trăm năm trong cõi Kiều"
    result = normalize(
        poem,
        respell_map={"Kiều": "Kiêu"},
        emphasis_spans=[EmphasisSpan(0, (5,))],
    )
    assert result.speech_text.endswith("cõi KIÊU.")
    assert "KIỀU" not in result.speech_text
    assert result.original_text == poem


def test_long_poem_splits_into_stanza_segments_and_enforces_max_limit():
    stanza = "\n".join(
        [
            "Trăm năm trong cõi người ta",
            "Chữ tài chữ mệnh khéo là ghét nhau",
            "Trải qua một cuộc bể dâu",
            "Những điều trông thấy mà đau đớn lòng",
        ]
    )
    poem_12 = "\n\n".join([stanza, stanza, stanza])
    result = normalize(poem_12)
    assert len(result.segments) >= 2
    assert "\n\n" in result.speech_text
    assert all(not seg.endswith("<long pause>") for seg in result.segments)
    assert split_speech_segments(result.speech_text) == list(result.segments)

    # Quá 32 dòng -> fail-fast
    too_long = "\n".join(["Một hai ba bốn năm"] * 33)
    with pytest.raises(ValueError, match="32"):
        normalize(too_long)


def test_missing_angle_tags_fails():
    class NoTags:
        supports_angle_tags = False
        supports_caps_emphasis = True

    with pytest.raises(ValueError):
        normalize("Một dòng", capabilities=NoTags())


def test_skips_redundant_pause_tag_on_midline_comma_and_midstanza_period():
    poem = (
        "Đêm nay, trời lặng như tờ.\n"
        "Gió qua hiên vắng,\n"
        "Nghe lòng khẽ lay.\n"
        "\n"
        "Khổ sau tiếp nối nhẹ nhàng"
    )
    rhythm = {
        "name": "custom",
        "caesura": {"tu_do": {"6": [2, 4]}},
        "pause_seconds": {"ngat": 0.15, "nghi_dong": 0.30, "nghi_kho": 0.65},
    }
    result = normalize(poem, rhythm=rhythm)

    assert "Đêm nay, <short pause>" not in result.speech_text
    assert "Đêm nay, trời lặng <short pause> như tờ." in result.speech_text
    assert "như tờ. <short pause>" not in result.speech_text
    assert "hiên vắng, <short pause>" in result.speech_text
    assert "khẽ lay. <long pause>" not in result.speech_text
    assert "khẽ lay. <short pause>" in result.speech_text
    assert [p.kind for p in result.pause_plan] == [
        "ngat",
        "nghi_dong",
        "nghi_dong",
        "nghi_kho",
        "ngat",
        "ngat",
    ]
