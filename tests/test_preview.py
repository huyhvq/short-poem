"""Golden tests cho Preset nhịp, Nhấn span, Respell và CLI preview (ticket 02).

Seam: `pipeline.rhythm` (dữ liệu preset), `pipeline.normalize` (golden input → output)
và `pipeline.preview.main` (CLI 0đ, không gọi provider).
"""
from __future__ import annotations

import json

import pytest

from pipeline.normalize import normalize
from pipeline.rhythm import load_rhythm_book, load_rhythm_preset
from pipeline.types import EmphasisSpan

LUC_BAT = "Trăm năm trong cõi người ta\nChữ tài chữ mệnh khéo là ghét nhau"


# ---------------------------------------------------------------- Preset nhịp


def test_default_rhythm_preset_uses_tu_nhien():
    book = load_rhythm_book()
    assert book.selected == "tu_nhien"
    preset = load_rhythm_preset()
    assert preset.name == "tu_nhien"
    assert preset.caesura_positions("luc_bat", 6) == (2,)
    assert preset.caesura_positions("luc_bat", 8) == (4,)
    assert preset.caesura_positions("that_ngon", 7) == (4,)
    assert preset.caesura_positions("tu_do", 5) == ()
    assert preset.pause_seconds == {"ngat": 0.15, "nghi_dong": 0.30, "nghi_kho": 0.65}


def test_second_preset_changes_caesura_and_pause_durations():
    preset = load_rhythm_preset("ngat_dai")
    assert preset.caesura_positions("luc_bat", 6) == (2,)
    assert preset.caesura_positions("luc_bat", 8) == (2, 4)
    assert preset.caesura_positions("that_ngon", 7) == (3,)
    # tự do dùng wildcard "*": ngắt sau Tiếng thứ 2 nếu Dòng đủ dài.
    assert preset.caesura_positions("tu_do", 4) == (2,)
    assert preset.caesura_positions("tu_do", 1) == ()
    assert preset.pause_seconds["ngat"] == pytest.approx(0.30)
    assert preset.pause_seconds["nghi_kho"] == pytest.approx(1.10)


def test_unknown_rhythm_preset_fails_clearly():
    with pytest.raises(KeyError):
        load_rhythm_preset("khong_ton_tai")


# ---------------------------------------------------------------- Normalize


def test_default_preset_golden_luc_bat():
    result = normalize(LUC_BAT)
    assert result.original_text == LUC_BAT
    assert result.meter == "luc_bat"
    assert result.syllable_counts == [6, 8]
    assert result.speech_text == (
        "Trăm năm <short pause> trong cõi người ta <short pause> "
        "Chữ tài chữ mệnh <short pause> khéo là ghét nhau."
    )
    assert [p.kind for p in result.pause_plan] == ["ngat", "nghi_dong", "ngat"]
    assert result.pause_plan[0].target_seconds == pytest.approx(0.15)


def test_default_preset_golden_that_ngon():
    result = normalize("Trời thu xanh ngắt mấy tầng cao")
    assert result.meter == "that_ngon"
    assert result.speech_text == "Trời thu xanh ngắt <short pause> mấy tầng cao."


def test_default_preset_golden_tu_do_has_no_caesura():
    result = normalize("Gió\nthoảng qua thềm\nrất khẽ")
    assert result.meter == "tu_do"
    assert result.speech_text == "Gió <short pause> thoảng qua thềm <short pause> rất khẽ."


def test_changing_preset_changes_speech_text_and_pause_plan():
    default = normalize(LUC_BAT)
    alt = normalize(LUC_BAT, rhythm=load_rhythm_preset("ngat_dai"))

    assert alt.speech_text != default.speech_text
    assert alt.speech_text == (
        "Trăm năm <short pause> trong cõi người ta <short pause> "
        "Chữ tài <short pause> chữ mệnh <short pause> khéo là ghét nhau."
    )
    assert [p.kind for p in alt.pause_plan] == ["ngat", "nghi_dong", "ngat", "ngat"]
    assert alt.pause_plan[0].target_seconds == pytest.approx(0.30)
    assert alt.pause_plan[1].target_seconds == pytest.approx(0.60)


def test_rhythm_preset_accepts_dict():
    rhythm = {
        "label": "custom",
        "caesura": {"luc_bat": {"6": [3], "8": [4]}},
        "pause_seconds": {"ngat": 0.2, "nghi_dong": 0.4, "nghi_kho": 0.8},
    }
    result = normalize(LUC_BAT, rhythm=rhythm)
    assert result.speech_text.startswith("Trăm năm trong <short pause> cõi người ta")
    assert result.pause_plan[0].target_seconds == pytest.approx(0.2)


def test_interval_golden_kho_and_punctuation():
    poem = (
        "Trăm năm trong cõi người ta\n"
        "Chữ tài chữ mệnh khéo là ghét nhau\n"
        "\n"
        "Trời mưa rơi trên phố xưa?"
    )
    result = normalize(poem)
    assert result.meter == "luc_bat"
    assert result.syllable_counts == [6, 8, 6]
    assert any(p.kind == "nghi_kho" and p.line_index == 1 for p in result.pause_plan)
    # Dấu câu của người dùng được giữ; không tự thêm dấu giữa Dòng.
    assert "phố xưa?" in result.speech_text


# ---------------------------------------------------------------- Nhấn (emphasis)


def test_emphasis_defaults_to_none_selective_emphasis():
    result = normalize("Trăm năm trong cõi người ta")
    assert result.emphasis_spans == (EmphasisSpan(0, ()),)
    assert result.speech_text == "Trăm năm trong cõi người ta."


def test_emphasis_span_sets_selective_caps_on_that_line():
    result = normalize(
        "Trăm năm trong cõi người ta",
        emphasis_spans=[EmphasisSpan(0, (2,))],
    )
    assert result.emphasis_spans == (EmphasisSpan(0, (2,)),)
    assert "Trăm NĂM trong cõi người ta." in result.speech_text
    assert "TA." not in result.speech_text


def test_emphasis_span_caps_to_one_syllable_per_line_with_warning():
    result = normalize(
        "Trăm năm trong cõi người ta",
        emphasis_spans=[EmphasisSpan(0, (2, 4))],
    )
    assert "Trăm NĂM trong cõi người ta." in result.speech_text
    assert "CÕI" not in result.speech_text
    assert any("Nhấn" in w for w in result.warnings)


def test_emphasis_span_only_affects_the_named_line():
    poem = "Mưa? xuân\nNgắt mấy tầng cao"
    result = normalize(poem, emphasis_spans=[EmphasisSpan(0, (2,))])
    assert "Mưa? XUÂN" in result.speech_text
    # Dòng 1: không có span -> không tự viết HOA.
    assert "cao." in result.speech_text


def test_emphasis_out_of_range_warns_and_is_ignored():
    result = normalize("Một dòng", emphasis_spans=[EmphasisSpan(0, (9,))])
    assert any("Nhấn" in w and "9" in w for w in result.warnings)
    assert "DÒNG" not in result.speech_text


def test_missing_caps_emphasis_fails_fast():
    class Caps:
        supports_angle_tags = True
        supports_caps_emphasis = False

    with pytest.raises(ValueError):
        normalize("Một dòng", capabilities=Caps())


# ---------------------------------------------------------------- Respell / warnings


def test_respell_changes_speech_text_only():
    poem = "Gọi ĐT nhé"
    result = normalize(poem, respell_map={"ĐT": "điện thoại"})
    assert result.original_text == poem
    assert "điện thoại" in result.speech_text
    assert "ĐT" not in result.speech_text


def test_unspellable_number_warning_surfaces_in_result():
    result = normalize("số 1234567890")
    assert any("1234567890" in w for w in result.warnings)


# ---------------------------------------------------------------- Preview CLI

from pipeline import preview  # noqa: E402


def _poem_file(tmp_path, text: str):
    path = tmp_path / "poem.txt"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_preview_makes_no_network_call_and_needs_no_key(tmp_path, monkeypatch, capsys):
    import socket

    def _no_network(*_args, **_kwargs):
        raise AssertionError("preview không được mở network socket")

    monkeypatch.setattr(socket, "socket", _no_network)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    rc = preview.main([_poem_file(tmp_path, LUC_BAT), "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["speech_text"]


def test_preview_json_has_all_sections(tmp_path, capsys):
    rc = preview.main(
        [_poem_file(tmp_path, LUC_BAT), "--json", "--title", "Truyện Kiều", "--author", "Nguyễn Du"]
    )
    assert rc == 0
    data = json.loads(capsys.readouterr().out)

    assert data["title"] == "Truyện Kiều"
    assert data["author"] == "Nguyễn Du"
    assert data["rhythm_preset"] == "tu_nhien"
    assert data["meter"] == "luc_bat"
    assert data["syllable_counts"] == [6, 8]
    assert data["original_text"] == LUC_BAT
    assert data["speech_text"] == (
        "Trăm năm <short pause> trong cõi người ta <short pause> "
        "Chữ tài chữ mệnh <short pause> khéo là ghét nhau."
    )
    assert data["pause_plan"][0] == {
        "kind": "ngat",
        "line_index": 0,
        "syllable_position": 2,
        "target_seconds": 0.15,
    }
    assert [p["kind"] for p in data["pause_plan"]] == ["ngat", "nghi_dong", "ngat"]
    assert data["estimated_duration_s"] > 0
    assert data["pricing_available"] is True
    expected = data["estimated_duration_s"] * 25 / 1_000_000 * 9.0
    assert data["estimated_cost_usd"] == pytest.approx(expected, rel=1e-6)
    assert data["warnings"] == []
    assert data["emphasis"][0] == {"line_index": 0, "syllable_positions": []}


def test_preview_human_output_lists_sections(tmp_path, capsys):
    rc = preview.main([_poem_file(tmp_path, LUC_BAT)])
    assert rc == 0
    out = capsys.readouterr().out
    for label in (
        "Văn bản gốc",
        "Văn bản đọc",
        "Thể thơ",
        "Số Tiếng",
        "Pause plan",
        "Thời lượng",
        "Cost",
        "Cảnh báo",
    ):
        assert label in out
    assert "ngat" in out and "nghi_dong" in out


def test_preview_rhythm_preset_flag_changes_output(tmp_path, capsys):
    path = _poem_file(tmp_path, LUC_BAT)
    preview.main([path, "--json"])
    default = json.loads(capsys.readouterr().out)

    preview.main([path, "--json", "--rhythm-preset", "ngat_dai"])
    alt = json.loads(capsys.readouterr().out)

    assert alt["rhythm_preset"] == "ngat_dai"
    assert alt["speech_text"] != default["speech_text"]
    assert alt["pause_plan"][0]["target_seconds"] == pytest.approx(0.30)
    assert alt["pause_plan"][1]["target_seconds"] == pytest.approx(0.60)


def test_preview_respell_only_changes_speech(tmp_path, capsys):
    rc = preview.main(
        [_poem_file(tmp_path, "Gọi ĐT nhé"), "--json", "--respell", "ĐT=điện thoại"]
    )
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["original_text"] == "Gọi ĐT nhé"
    assert "điện thoại" in data["speech_text"]
    assert "ĐT" not in data["speech_text"]


def test_preview_emphasis_flag_is_one_based(tmp_path, capsys):
    rc = preview.main([_poem_file(tmp_path, LUC_BAT), "--json", "--emphasis", "1:2"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["emphasis"][0] == {"line_index": 0, "syllable_positions": [2]}
    assert "Trăm NĂM" in data["speech_text"]
    assert "ghét nhau." in data["speech_text"]  # Dòng 2 không tự nhấn mặc định (ADR-0012)


def test_preview_surfaces_number_warning_in_json_and_human(tmp_path, capsys):
    path = _poem_file(tmp_path, "số 1234567890")

    preview.main([path, "--json"])
    data = json.loads(capsys.readouterr().out)
    assert any("1234567890" in w for w in data["warnings"])

    preview.main([path])
    assert "1234567890" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("flag", "message"),
    [
        ("--no-angle-tags", "angle tags"),
        ("--no-caps-emphasis", "caps emphasis"),
    ],
)
def test_preview_missing_capability_fails_before_output(tmp_path, capsys, flag, message):
    rc = preview.main([_poem_file(tmp_path, LUC_BAT), flag])
    captured = capsys.readouterr()
    assert rc != 0
    assert captured.out == ""
    assert message in captured.err


def test_preview_pricing_unavailable_shows_zero_without_failing(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(preview, "load_tts_pricing", lambda path=None: None)
    rc = preview.main([_poem_file(tmp_path, LUC_BAT), "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["pricing_available"] is False
    assert data["estimated_cost_usd"] == 0.0
