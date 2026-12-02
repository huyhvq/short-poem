"""Tests cho gợi ý Preset nhịp qua TextProvider và các guard chống sến / chặt vụn."""

import json

import pytest

from pipeline.fakes import FakeTextProvider
from pipeline.normalize import normalize
from pipeline.rhythm import RhythmPreset, load_rhythm_book, load_rhythm_preset
from pipeline.rhythm_suggest import (
    RhythmSuggestionError,
    build_rhythm_prompt,
    main as rhythm_suggest_main,
    suggest_rhythm,
    validate_rhythm_suggestion,
)

POEM_7 = "\n".join(
    [
        "Trong làn nắng ửng khói mơ tan",
        "Đôi mái nhà tranh lấm tấm vàng",
        "Sột soạt gió trêu tà áo biếc",
        "Trên giàn thiên lý bóng xuân sang",
    ]
)


def test_tu_nhien_preset_in_book_has_fewer_breaks():
    book = load_rhythm_book()
    assert {"chuan", "tu_nhien", "ngat_dai"} <= set(book.presets)
    natural = load_rhythm_preset("tu_nhien")
    assert natural.caesura_positions("that_ngon", 7) == (4,)
    assert natural.pause_seconds["nghi_dong"] == pytest.approx(0.30)


def test_rhythm_preset_line_caesura_overrides_per_line():
    preset = RhythmPreset.from_dict(
        "tu_nhien",
        {
            "label": "Tự nhiên (AI)",
            "caesura": {"that_ngon": {"7": [4]}},
            "pause_seconds": {"ngat": 0.15, "nghi_dong": 0.30, "nghi_kho": 0.65},
            "line_caesura": {"0": [2], "1": [], "2": [2, 4], "3": [4]},
        },
    )
    norm = normalize(POEM_7, rhythm=preset)
    assert "Trong làn <short pause> nắng ửng" in norm.speech_text
    # Dòng 1 để trống [] -> không bị tách "Đôi mái | nhà tranh".
    assert "Đôi mái nhà tranh lấm tấm vàng" in norm.speech_text
    assert "Sột soạt <short pause> gió trêu <short pause> tà áo biếc" in norm.speech_text
    assert "Trên giàn thiên lý <short pause> bóng xuân sang." in norm.speech_text


def test_validate_rhythm_suggestion_caps_over_choppy_breaks_and_clamps_pauses():
    raw = json.dumps(
        {
            "preset": "tu_nhien",
            "line_breaks": [
                [2, 4],       # 7 tiếng không dấu phẩy -> bị cap còn tối đa 1 điểm giữa (4)
                [1, 3, 5],    # 7 tiếng -> bị cap còn tối đa 1 điểm (3)
                [],           # đọc liền giữ nguyên []
                [2, 4, 99],   # 99 nằm ngoài độ dài -> bỏ; cap còn 1 điểm (4)
            ],
            "pause_seconds": {"ngat": 0.9, "nghi_dong": 2.0, "nghi_kho": 3.5},
            "emphasis_lines": [2, 4],
            "style_hint": "calm, restrained recitation",
            "reason": "Giữ cụm nghĩa tự nhiên.",
        }
    )

    suggestion = validate_rhythm_suggestion(raw, POEM_7)

    assert suggestion.preset_name == "tu_nhien"
    assert suggestion.rhythm.line_caesura == {
        0: (4,),
        1: (3,),
        2: (),
        3: (4,),
    }
    # Không cho pause lê thê quá đà.
    assert suggestion.rhythm.pause_seconds == {
        "ngat": 0.25,
        "nghi_dong": 0.55,
        "nghi_kho": 0.95,
    }
    # Chỉ nhấn nhẹ dòng 2 và 4 (0-based 1, 3); dòng 1 và 3 không viết HOA nhấn.
    norm = normalize(
        POEM_7,
        rhythm=suggestion.rhythm,
        emphasis_spans=suggestion.emphasis_spans,
    )
    assert "mơ tan <short pause>" in norm.speech_text
    assert "lấm tấm VÀNG" in norm.speech_text
    assert "áo biếc <short pause>" in norm.speech_text
    assert "xuân SANG." in norm.speech_text


async def test_suggest_rhythm_accepts_fenced_json_and_tracks_cost():
    payload = {
        "preset": "tu_nhien",
        "line_breaks": [[4], [4], [2], [4]],
        "pause_seconds": {"ngat": 0.16, "nghi_dong": 0.32, "nghi_kho": 0.65},
        "emphasis_lines": [4],
        "style_hint": "natural, calm recitation",
        "reason": "Tránh tách cụm danh từ.",
    }
    provider = FakeTextProvider(
        text=f"```json\n{json.dumps(payload, ensure_ascii=False)}\n```",
        cost_usd=0.0002,
    )

    suggestion, result = await suggest_rhythm(
        provider, POEM_7, title="Mùa Xuân Chín", author="Hàn Mặc Tử"
    )

    assert len(provider.calls) == 1
    assert "Đôi mái nhà tranh" in provider.calls[0]
    assert suggestion.preset_name == "tu_nhien"
    assert suggestion.reason == "Tránh tách cụm danh từ."
    assert result.cost.usd == pytest.approx(0.0002)


async def test_suggest_rhythm_invalid_json_preserves_billed_result():
    provider = FakeTextProvider(text="không phải json", cost_usd=0.0003)

    with pytest.raises(RhythmSuggestionError) as exc_info:
        await suggest_rhythm(provider, POEM_7)

    assert exc_info.value.result is not None
    assert exc_info.value.result.cost.usd == pytest.approx(0.0003)


def test_build_rhythm_prompt_contains_anti_melodrama_rules():
    prompt = build_rhythm_prompt(POEM_7, title="Mùa Xuân Chín", author="Hàn Mặc Tử")
    assert "TUYỆT ĐỐI KHÔNG tách giữa từ ghép" in prompt
    assert "Markup tag guide" in prompt
    assert "<breath>" in prompt
    assert "<long pause>" in prompt
    assert "tu_nhien" in prompt
    assert "1. [7 tiếng]" in prompt


def test_validate_rhythm_suggestion_sanitizes_markup_tags_and_word_emphasis():
    raw = json.dumps(
        {
            "preset": "tu_nhien",
            "line_breaks": [[4], [], [4], [4]],
            "pause_seconds": {"ngat": 0.15, "nghi_dong": 0.30, "nghi_kho": 0.65},
            "markup_tags": [
                {"line": 1, "position": 0, "tag": "<laugh>"},       # bị loại: không hợp đọc thơ
                {"line": 2, "position": 7, "tag": "<long pause>"},  # nâng nghỉ cuối dòng 2
                {"line": 3, "position": 0, "tag": "breath"},        # chuẩn hoá -> <breath>
                {"line": 4, "position": 0, "tag": "<sigh>"},        # vượt ngưỡng 1 vocal tag/4 dòng -> bị loại
                {"line": 3, "position": 4, "tag": "<breath>"},      # trùng dòng 3 -> bị loại
            ],
            "emphasis": [
                {"line": 1, "positions": [4]},
                {"line": 2, "positions": [7, 6]},  # cap 1 tiếng nhấn/dòng -> chỉ lấy 7
                {"line": 3, "positions": [5]},     # vượt trần max 2 dòng/4 dòng -> bị loại
                {"line": 4, "positions": [6]},     # vượt trần -> bị loại
            ],
            "style_hint": "calm, natural recitation",
            "reason": "Thở nhẹ đầu câu 3 và nghỉ sâu cuối câu 2.",
        }
    )

    suggestion = validate_rhythm_suggestion(raw, POEM_7)
    assert suggestion.rhythm.line_tags == {
        1: ((7, "<long pause>"),),
        2: ((0, "<breath>"),),
    }

    norm = normalize(
        POEM_7,
        rhythm=suggestion.rhythm,
        emphasis_spans=suggestion.emphasis_spans,
    )
    assert "Trong làn nắng ửng <short pause> khói mơ TAN" not in norm.speech_text
    assert "nắng ỬNG <short pause> khói mơ tan <short pause>" in norm.speech_text
    assert "Đôi mái nhà tranh lấm tấm VÀNG <long pause>" in norm.speech_text
    assert "<long pause> <breath> Sột soạt gió trêu <short pause> tà áo biếc" in norm.speech_text
    # Pause plan đổi dòng 2 sang nghi_kho khớp với <long pause>, không thêm fake silence cho <breath>.
    assert [p.kind for p in norm.pause_plan] == ["ngat", "nghi_dong", "nghi_kho", "ngat", "nghi_dong", "ngat"]


def test_rhythm_preset_rejects_unknown_markup_tag():
    with pytest.raises(ValueError, match="Markup tag"):
        RhythmPreset.from_dict(
            "custom",
            {"line_tags": {"0": [{"position": 0, "tag": "<explosion>"}]}},
        )


def test_validate_rhythm_suggestion_drops_pause_tags_on_existing_punctuation():
    poem = "\n".join(
        [
            "Đêm nay, trời lặng như tờ.",
            "Gió qua, bên thềm nắng vỡ.",
            "Bâng khuâng nhặt lá bên thềm",
            "Mùa thu khẽ bước qua đêm một mình",
        ]
    )
    raw = json.dumps(
        {
            "preset": "tu_nhien",
            "line_breaks": [
                [2, 4],  # vị trí 2 là `,` -> bị loại; dòng <= 7 tiếng cap tối đa 1 chỗ (4)
                [2, 5],  # vị trí 2 là `,` -> bị loại; giữ 5
                [3],
                [4],
            ],
            "pause_seconds": {"ngat": 0.15, "nghi_dong": 0.30, "nghi_kho": 0.65},
            "markup_tags": [
                {"line": 1, "position": 2, "tag": "<short pause>"},  # trùng `,` -> bỏ
                {"line": 1, "position": 6, "tag": "<long pause>"},   # trùng `.` giữa khổ -> bỏ
                {"line": 3, "position": 0, "tag": "<breath>"},       # hợp lệ
            ],
            "style_hint": "calm recitation",
            "reason": "Tận dụng dấu câu tự nhiên.",
        }
    )

    suggestion = validate_rhythm_suggestion(raw, poem)
    assert suggestion.rhythm.line_caesura == {
        0: (4,),
        1: (5,),
        2: (3,),
        3: (4,),
    }
    assert suggestion.rhythm.line_tags == {
        2: ((0, "<breath>"),),
    }
    norm = normalize(poem, rhythm=suggestion.rhythm)
    assert "Đêm nay, <short pause>" not in norm.speech_text
    assert "tờ. <short pause>" not in norm.speech_text
    assert "tờ. <long pause>" not in norm.speech_text
    assert "<breath> Bâng khuâng nhặt" in norm.speech_text


def test_validate_rhythm_suggestion_ignores_first_word_emphasis_and_sanitizes_style():
    raw = json.dumps(
        {
            "preset": "tu_nhien",
            "line_breaks": [[], [], [], []],
            "pause_seconds": {"ngat": 0.15, "nghi_dong": 0.30, "nghi_kho": 0.65},
            "markup_tags": [],
            "emphasis": [
                {"line": 1, "positions": [1]},  # tiếng đầu bài -> phải bỏ qua
                {"line": 4, "positions": [7]},
            ],
            "style_hint": "Northern female voice, calm warm poetic recitation, long pauses between lines",
            "reason": "Tránh gằn chữ đầu.",
        }
    )
    suggestion = validate_rhythm_suggestion(raw, POEM_7)
    assert suggestion.emphasis_spans[0].syllable_positions == ()
    assert suggestion.emphasis_spans[3].syllable_positions == (7,)
    assert "female" not in suggestion.style_hint.lower()
    assert "long pauses between lines" not in suggestion.style_hint.lower()


async def test_suggest_rhythm_caps_max_output_tokens_to_4096():
    captured_options = {}

    class SpyTextProvider(FakeTextProvider):
        async def complete(self, prompt: str, **options):
            captured_options.update(options)
            return await super().complete(prompt, **options)

    payload = {
        "preset": "tu_nhien",
        "line_breaks": [[4], [4], [2], [4]],
        "pause_seconds": {"ngat": 0.16, "nghi_dong": 0.32, "nghi_kho": 0.65},
        "style_hint": "calm recitation",
        "reason": "ok",
    }
    provider = SpyTextProvider(text=json.dumps(payload))
    await suggest_rhythm(provider, POEM_7)
    assert captured_options.get("max_output_tokens") == 4096
    assert captured_options.get("temperature") == pytest.approx(0.3)


def test_cli_rhythm_suggest_fake_json(tmp_path, capsys):
    poem_file = tmp_path / "poem.txt"
    poem_file.write_text(POEM_7, encoding="utf-8")

    # FakeTextProvider mặc định trả text thường -> kiểm tra exit cleanly khi invalid vs valid:
    # test với --fake phải fail rõ ràng nếu text không phải JSON, không traceback.
    with pytest.raises(SystemExit) as exc_info:
        rhythm_suggest_main([str(poem_file), "--fake", "--json"])
    assert "Gợi ý nhịp không hợp lệ" in str(exc_info.value)


def test_segment_count_and_emphasis_lines_skips_pos1():
    # Bài 10 dòng ngắn (< 80 tiếng, 1 Phân khúc) giữ trần 1 vocal tag; emphasis_lines bỏ pos 1 dòng 1.
    raw = json.dumps(
        {
            "preset": "tu_nhien",
            "line_breaks": [[], [2]],
            "pause_seconds": {"ngat": 0.16, "nghi_dong": 0.30, "nghi_kho": 0.65},
            "markup_tags": [
                {"line": 1, "position": 0, "tag": "<sigh>"},
                {"line": 2, "position": 0, "tag": "<breath>"},
            ],
            "emphasis_lines": [1, 2],
            "style_hint": "calm poetic recitation",
            "reason": "ok",
        }
    )
    suggestion = validate_rhythm_suggestion(raw, "Ơi\nNghe tiếng gió về đêm nay")
    line_tags = suggestion.rhythm.line_tags
    assert line_tags == {0: ((0, "<sigh>"),)}
    # Dòng 1 chỉ có 1 tiếng (line 1, pos 1) nên phải bị bỏ qua, không CAPS tiếng mở đầu.
    assert suggestion.emphasis_spans[0].syllable_positions == ()
    assert suggestion.emphasis_spans[1].syllable_positions == (6,)
