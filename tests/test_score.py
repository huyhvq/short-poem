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
    assert character_error_rate("Trăm năm", "tram nam") == 0.0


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
    assert auto_pick([hard, ok]) == 1
    assert auto_pick([hard]) is None
    unscored = TakeScore(take_index=2, total=0.0, breakdown={}, hard_fail=False, unscored=True)
    assert auto_pick([unscored]) is None
