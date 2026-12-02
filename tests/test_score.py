import numpy as np
import pytest

from pipeline.score import (
    ScoreContext,
    auto_pick,
    character_error_rate,
    detect_silences,
    load_thresholds,
    normalize_for_cer,
    pause_structure,
    repair_take_pauses,
    score_take,
    strip_tags,
    tempo_score,
)
from pipeline.types import AudioResult, Cost, PauseEvent, TakeScore, TranscriptResult

SR = 24000
VOICE = {"f0_band": [150, 260]}


def _tone(freq: float = 220.0, seconds: float = 0.5, amp: float = 0.3) -> np.ndarray:
    t = np.arange(int(SR * seconds)) / SR
    return (amp * 32767 * np.sin(2 * np.pi * freq * t)).astype(np.int16)


def _silence(seconds: float) -> np.ndarray:
    return np.zeros(int(SR * seconds), dtype=np.int16)


def _pcm(*parts: np.ndarray) -> bytes:
    return np.concatenate(parts).tobytes()


def _audio(pcm: bytes) -> AudioResult:
    return AudioResult(
        audio=pcm,
        format="pcm",
        sample_rate=SR,
        channels=1,
        sampwidth=2,
        duration_s=len(pcm) / 2 / SR,
        cost=Cost(usd=0.0, source="n/a"),
    )


def _ctx(speech_text: str = "trăm năm trong cõi người ta", boundaries: int = 1, syllables=None) -> ScoreContext:
    plan = [PauseEvent("nghi_dong", i, 6, 0.35) for i in range(boundaries)]
    return ScoreContext(
        speech_text=speech_text,
        pause_plan=plan,
        syllable_counts=syllables or [5],
    )


def test_strip_tags():
    assert strip_tags("a <short pause> b").split() == ["a", "b"]


def test_normalize_for_cer_strips_diacritics_and_punctuation():
    assert normalize_for_cer("Trăm Năm, trong cõi!") == "tram nam trong coi"


def test_cer_zero_after_normalize():
    assert character_error_rate("Trăm Năm", "tram nam") == 0.0


def test_cer_folds_vietnamese_homophone_spelling_variants():
    # Q11: i/y, ch/tr, s/x, d/gi (ví dụ ASR chép "chiền chiện" thành "triền triện")
    assert character_error_rate("chim chiền chiện", "chim triền triện") == 0.0
    assert character_error_rate("kỳ diệu xa xôi dòng sông", "kì giệu sa sôi giòng xông") == 0.0


def test_cer_detects_swallowed_word():
    ref = "trăm năm trong cõi người ta"
    hyp = "trăm năm trong cõi ta"
    assert character_error_rate(ref, hyp) > 0.08


def test_detect_silences_finds_gap():
    pcm = _pcm(_tone(seconds=0.4), _silence(0.3), _tone(seconds=0.4))
    silences = detect_silences(pcm, SR, threshold_db=-40.0, min_silence_s=0.22)
    assert len(silences) == 1
    assert silences[0]["duration"] == pytest.approx(0.3, abs=0.05)


def test_pause_structure_counts_missing():
    plan = [PauseEvent("nghi_dong", i, 6, 0.35) for i in range(3)]
    silences = [{"start": 0.0, "end": 0.3, "duration": 0.3}]
    result = pause_structure(plan, silences, min_pause_s=0.22)
    assert result["expected"] == 3
    assert result["actual"] == 1
    assert result["missing"] == 2
    assert result["ratio"] == pytest.approx(1 / 3)


def test_tempo_score_band():
    assert tempo_score(0.45, 0.38, 0.52) == 1.0
    assert tempo_score(0.9, 0.38, 0.52) < 1.0


def test_score_breakdown_is_weighted_sum():
    pcm = _pcm(_tone(0.6), _silence(0.3), _tone(0.6), _silence(0.3), _tone(0.6))
    ctx = _ctx(boundaries=2, syllables=[5])
    score = score_take(
        take_index=0,
        audio=_audio(pcm),
        transcript=TranscriptResult(text=ctx.speech_text),
        context=ctx,
        voice_entry=VOICE,
        thresholds=load_thresholds(),
        lufs=-16.0,
    )
    weights = load_thresholds()["weights"]
    assert set(score.breakdown) == {"cer", "pauses", "tempo", "pitch", "clean", "integrity"}
    assert score.total == pytest.approx(
        sum(weights[key] * score.breakdown[key] for key in weights)
    )
    assert score.hard_fail is False


def test_hard_fail_on_high_cer():
    pcm = _pcm(_tone(0.6), _silence(0.3), _tone(0.6))
    ctx = _ctx(boundaries=1, syllables=[5])
    score = score_take(
        take_index=0,
        audio=_audio(pcm),
        transcript=TranscriptResult(text="hoàn toàn sai lệch"),
        context=ctx,
        voice_entry=VOICE,
        thresholds=load_thresholds(),
        lufs=-16.0,
    )
    assert score.hard_fail is True
    assert any("CER" in note for note in score.notes)


def test_hard_fail_on_clip():
    clipped = np.full(int(SR * 1.0), 32767, dtype=np.int16).tobytes()
    ctx = _ctx(boundaries=0, syllables=[1])
    score = score_take(
        take_index=0,
        audio=_audio(clipped),
        transcript=TranscriptResult(text=ctx.speech_text),
        context=ctx,
        voice_entry=VOICE,
        thresholds=load_thresholds(),
        lufs=-16.0,
    )
    assert score.hard_fail is True
    assert any("clip" in note.lower() for note in score.notes)


def test_hard_fail_on_missing_pauses():
    pcm = _tone(seconds=1.0)  # không có khoảng lặng
    ctx = _ctx(boundaries=2, syllables=[2])
    score = score_take(
        take_index=0,
        audio=_audio(pcm),
        transcript=TranscriptResult(text=ctx.speech_text),
        context=ctx,
        voice_entry=VOICE,
        thresholds=load_thresholds(),
        lufs=-16.0,
    )
    assert score.hard_fail is True
    assert any("pause" in note for note in score.notes)


def test_unscored_when_transcript_none():
    score = score_take(
        take_index=0,
        audio=_audio(_tone(0.5)),
        transcript=None,
        context=_ctx(),
        voice_entry=VOICE,
        thresholds=load_thresholds(),
    )
    assert score.unscored is True
    assert score.hard_fail is False
    assert score.total == 0.0


def test_tags_not_in_cer_normalization():
    assert "short pause" not in normalize_for_cer("a <short pause> b")


def test_pause_structure_positional_matches_at_boundary():
    plan = [PauseEvent("nghi_dong", 0, 2, 0.35)]
    words = [
        {"text": "a", "start": 0.0, "end": 0.3},
        {"text": "b", "start": 0.3, "end": 0.6},
        {"text": "c", "start": 1.5, "end": 1.8},
        {"text": "d", "start": 1.8, "end": 2.1},
    ]
    result = pause_structure(
        plan,
        [{"start": 0.6, "end": 1.5, "duration": 0.9}],
        min_pause_s=0.22,
        words=words,
        syllable_counts=[2, 2],
    )
    assert result["mode"] == "positional"
    assert result["actual"] == 1


def test_pause_structure_positional_detects_misplaced():
    plan = [PauseEvent("nghi_dong", 0, 2, 0.35)]
    words = [
        {"text": "a", "start": 0.0, "end": 0.3},
        {"text": "b", "start": 0.3, "end": 0.6},
        {"text": "c", "start": 0.7, "end": 1.0},
        {"text": "d", "start": 1.0, "end": 1.3},
    ]
    result = pause_structure(
        plan,
        [{"start": 1.3, "end": 1.9, "duration": 0.6}],
        min_pause_s=0.22,
        words=words,
        syllable_counts=[2, 2],
    )
    assert result["mode"] == "positional"
    assert result["actual"] == 0
    assert result["missing"] == 1


def test_tempo_note_when_too_fast():
    pcm = _tone(seconds=0.5)
    ctx = _ctx(boundaries=0, syllables=[20])
    score = score_take(
        take_index=0,
        audio=_audio(pcm),
        transcript=TranscriptResult(text=ctx.speech_text),
        context=ctx,
        voice_entry=VOICE,
        thresholds=load_thresholds(),
        lufs=-16.0,
    )
    assert score.breakdown["tempo"] < 1.0
    assert any("tempo" in note for note in score.notes)


def test_auto_pick_skips_hard_fail():
    hard = TakeScore(take_index=0, total=0.9, breakdown={}, hard_fail=True)
    ok = TakeScore(take_index=1, total=0.5, breakdown={}, hard_fail=False)
    pick = auto_pick([hard, ok])
    assert pick.take_index == 1
    assert pick.mode == "auto"
    assert pick.reason == ""


def test_auto_pick_best_effort_when_all_hard_fail():
    a = TakeScore(take_index=0, total=0.4, breakdown={}, hard_fail=True)
    b = TakeScore(take_index=1, total=0.6, breakdown={}, hard_fail=True)
    pick = auto_pick([a, b])
    assert pick.take_index == 1
    assert pick.mode == "best_effort"
    assert "Hard-fail" in pick.reason


def test_auto_pick_ignores_unscored():
    unscored = TakeScore(
        take_index=2, total=0.0, breakdown={}, hard_fail=False, unscored=True
    )
    pick = auto_pick([unscored])
    assert pick.take_index is None
    assert pick.mode is None


def test_pause_structure_includes_ngat_with_own_threshold():
    plan = [
        PauseEvent("ngat", 0, 2, 0.15),
        PauseEvent("nghi_dong", 0, 4, 0.35),
    ]
    words = [
        {"text": "a", "start": 0.0, "end": 0.3},
        {"text": "b", "start": 0.3, "end": 0.6},
        {"text": "c", "start": 0.76, "end": 1.0},  # Ngắt 0,16s >= 0,15s
        {"text": "d", "start": 1.0, "end": 1.3},
        {"text": "e", "start": 1.55, "end": 1.8},  # Nghỉ dòng 0,25s >= 0,22s
    ]
    result = pause_structure(
        plan,
        [],
        min_pause_s=0.22,
        ngat_min_pause_s=0.15,
        words=words,
        syllable_counts=[4],
    )
    assert result["mode"] == "positional"
    assert result["expected"] == 2
    assert result["actual"] == 2
    assert result["missing"] == 0


def test_pause_structure_detects_missing_ngat():
    plan = [PauseEvent("ngat", 0, 2, 0.15)]
    words = [
        {"text": "a", "start": 0.0, "end": 0.3},
        {"text": "b", "start": 0.3, "end": 0.6},
        {"text": "c", "start": 0.7, "end": 1.0},  # chỉ 0,10s < 0,15s
    ]
    result = pause_structure(
        plan,
        [],
        min_pause_s=0.22,
        ngat_min_pause_s=0.15,
        words=words,
        syllable_counts=[3],
    )
    assert result["mode"] == "positional"
    assert result["expected"] == 1
    assert result["actual"] == 0
    assert result["missing"] == 1


def test_pause_repair_increases_gap_at_boundary():
    pcm = _pcm(_tone(seconds=0.3), _silence(0.05), _tone(seconds=0.3))
    words = [
        {"text": "a", "start": 0.0, "end": 0.3},
        {"text": "b", "start": 0.35, "end": 0.65},
    ]
    plan = [PauseEvent("nghi_dong", 0, 1, 0.35)]

    repaired, repairs, shifted = repair_take_pauses(
        pcm,
        SR,
        plan=plan,
        words=words,
        syllable_counts=[1],
        thresholds=load_thresholds(),
    )

    assert repairs
    assert repairs[0]["inserted_s"] == pytest.approx(0.17, abs=0.001)
    assert repairs[0]["verified"] is True
    assert len(repaired) > len(pcm)
    assert shifted[0]["end"] == pytest.approx(0.3)
    assert shifted[1]["start"] == pytest.approx(0.52, abs=0.001)
    silences = detect_silences(repaired, SR, threshold_db=-40.0, min_silence_s=0.22)
    assert any(s["duration"] >= 0.22 for s in silences)


def test_hard_fail_when_two_ngat_boundaries_missing():
    plan = [
        PauseEvent("ngat", 0, 2, 0.15),
        PauseEvent("ngat", 1, 2, 0.15),
    ]
    words = [
        {"text": str(i), "start": i * 0.2, "end": i * 0.2 + 0.15}
        for i in range(8)
    ]
    score = score_take(
        take_index=0,
        audio=_audio(_tone(seconds=1.0)),
        transcript=TranscriptResult(text="trăm năm trong cõi người ta"),
        context=ScoreContext(
            speech_text="trăm năm trong cõi người ta",
            pause_plan=plan,
            syllable_counts=[4, 4],
        ),
        voice_entry=VOICE,
        thresholds=load_thresholds(),
        lufs=-16.0,
    )
    assert score.breakdown["pauses"] == 0.0
    assert score.hard_fail is True
    assert any("thiếu 2 pause" in note for note in score.notes)


def test_click_limit_read_from_preset(tmp_path):
    yaml = pytest.importorskip("yaml")
    click = np.array([0, 30000, -30000, 0] + [0] * 200, dtype=np.int16)
    pcm = _pcm(click, _tone(seconds=0.4))
    ctx = _ctx(boundaries=0, syllables=[1])

    thresholds = load_thresholds()
    thresholds["integrity"]["click_limit"] = 0.01
    low_path = tmp_path / "low.yaml"
    low_path.write_text(yaml.safe_dump(thresholds), encoding="utf-8")
    low = score_take(
        take_index=0,
        audio=_audio(pcm),
        transcript=TranscriptResult(text=ctx.speech_text),
        context=ctx,
        voice_entry=VOICE,
        thresholds=load_thresholds(low_path),
        lufs=-16.0,
    )

    thresholds["integrity"]["click_limit"] = 2.0
    high_path = tmp_path / "high.yaml"
    high_path.write_text(yaml.safe_dump(thresholds), encoding="utf-8")
    high = score_take(
        take_index=0,
        audio=_audio(pcm),
        transcript=TranscriptResult(text=ctx.speech_text),
        context=ctx,
        voice_entry=VOICE,
        thresholds=load_thresholds(high_path),
        lufs=-16.0,
    )

    assert "click đầu" in low.notes
    assert "click đầu" not in high.notes


def test_new_threshold_keys_read_from_preset():
    thresholds = load_thresholds()
    plan = [PauseEvent("nghi_dong", i, 6, 0.35) for i in range(4)]
    silences = [{"start": float(i), "end": float(i) + 0.3, "duration": 0.3} for i in range(3)]
    assert pause_structure(plan, silences, gate_ratio=0.75)["gate_ok"] is True
    assert pause_structure(plan, silences, gate_ratio=0.80)["gate_ok"] is False

    # Override clean.lufs_out_of_range_score and pitch.std_penalty_max
    pcm = _pcm(_tone(freq=180.0, seconds=0.6))
    ctx = _ctx(boundaries=0, syllables=[2])
    t_custom = load_thresholds()
    t_custom["clean"]["lufs_out_of_range_score"] = 0.2
    s_custom = score_take(
        take_index=0,
        audio=_audio(pcm),
        transcript=TranscriptResult(text=ctx.speech_text),
        context=ctx,
        voice_entry=VOICE,
        thresholds=t_custom,
        lufs=-30.0,
    )
    t_default = load_thresholds()
    t_default["clean"]["lufs_out_of_range_score"] = 0.8
    s_default = score_take(
        take_index=0,
        audio=_audio(pcm),
        transcript=TranscriptResult(text=ctx.speech_text),
        context=ctx,
        voice_entry=VOICE,
        thresholds=t_default,
        lufs=-30.0,
    )
    assert s_custom.breakdown["clean"] < s_default.breakdown["clean"]
    assert thresholds["pause"]["gate_ratio"] == pytest.approx(0.8)


def _words_with_gaps(gaps_s: list[float]) -> list[dict]:
    words = []
    t = 0.0
    for i, gap in enumerate(gaps_s):
        words.append({"text": f"w{i}", "start": t, "end": t + 0.1})
        t += 0.1 + gap
    words.append({"text": f"w{len(gaps_s)}", "start": t, "end": t + 0.1})
    return words


def test_pause_repair_runs_when_gate_ok_but_missing_reaches_hard_fail():
    # 12 boundary, 10 đạt (83.3% >= 80%) và 2 thiếu (>= missing_hard_fail=2) -> vẫn phải repair.
    gaps = [0.25] * 10 + [0.02, 0.02]
    words = _words_with_gaps(gaps)
    plan = [PauseEvent("ngat", 0, i + 1, 0.15) for i in range(12)]
    pcm = _pcm(_tone(seconds=4.5))

    repaired, repairs, shifted = repair_take_pauses(
        pcm,
        SR,
        plan=plan,
        words=words,
        syllable_counts=[13],
        thresholds=load_thresholds(),
    )

    assert len(repairs) == 2
    assert all(r["verified"] for r in repairs)
    assert len(repaired) > len(pcm)
    result = pause_structure(plan, [], words=shifted, syllable_counts=[13])
    assert result["missing"] == 0


def test_pause_repair_skips_when_gate_ok_and_missing_below_hard_fail():
    # 6 boundary, 5 đạt (83.3% >= 80%) và chỉ thiếu 1 (< missing_hard_fail=2) -> giữ nguyên.
    gaps = [0.25] * 5 + [0.05]
    words = _words_with_gaps(gaps)
    plan = [PauseEvent("ngat", 0, i + 1, 0.15) for i in range(6)]
    pcm = _pcm(_tone(seconds=2.5))

    repaired, repairs, shifted = repair_take_pauses(
        pcm,
        SR,
        plan=plan,
        words=words,
        syllable_counts=[7],
        thresholds=load_thresholds(),
    )

    assert repairs == []
    assert repaired == pcm
    assert shifted == words


def test_pause_repair_avoids_hard_step_click_on_continuous_tone():
    # Chèn silence ngay tại đỉnh sóng sin liên tục (0.40113s): cắt thô sẽ tạo bước nhảy ~0.5,
    # cần find_safe_splice_sample + micro-fade làm mượt xuống < 0.15.
    pcm = _tone(freq=220.0, seconds=0.8, amp=0.5).tobytes()
    words = [
        {"text": "a", "start": 0.0, "end": 0.40113},
        {"text": "b", "start": 0.41113, "end": 0.8},
    ]
    plan = [PauseEvent("nghi_dong", 0, 1, 0.35)]
    repaired, repairs, _ = repair_take_pauses(
        pcm,
        SR,
        plan=plan,
        words=words,
        syllable_counts=[1],
        thresholds=load_thresholds(),
    )
    assert repairs
    samples = np.frombuffer(repaired, dtype=np.int16).astype(np.float64) / 32768.0
    max_diff = float(np.max(np.abs(np.diff(samples))))
    assert max_diff < 0.15

