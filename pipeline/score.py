"""Score — chấm một Take bằng ASR-CER + metric âm học (spec §Score).

Nguyên tắc:
- ASR-CER so với **Văn bản đọc** (đã bỏ tag), không so với Văn bản gốc.
- Pause so với **Pause plan** theo vị trí (dùng word timestamps), fallback đếm.
- Threshold/weight chỉ ở `presets/score.yaml` (không hardcode).
- ASR lỗi -> Take **Unscored**, không fail Job.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .audio import insert_silences_smooth
from .f0 import estimate_f0_stats
from .types import AudioResult, PauseEvent, TakeScore, TranscriptResult

TAG_RE = re.compile(r"<[^>]+>")
PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)
PAUSE_KINDS = ("ngat", "nghi_dong", "nghi_kho")

DEFAULT_SCORE_PATH = Path(__file__).resolve().parent.parent / "presets" / "score.yaml"


@dataclass
class ScoreContext:
    speech_text: str
    pause_plan: list[PauseEvent]
    syllable_counts: list[int]


def load_thresholds(path: Path | str | None = None) -> dict:
    """Đọc threshold từ preset (một nguồn sự thật). Thiếu file -> fail-fast."""
    p = Path(path) if path is not None else DEFAULT_SCORE_PATH
    if not p.exists():
        raise FileNotFoundError(f"thiếu preset score: {p}")
    import yaml

    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def _section_with_defaults(thresholds: dict, section: str) -> dict:
    sec = dict(thresholds.get(section) or {})
    defaults = load_thresholds().get(section) or {}
    for key, value in defaults.items():
        sec.setdefault(key, value)
    return sec


# ---------------------------------------------------------------- CER

def strip_tags(text: str) -> str:
    return TAG_RE.sub(" ", text)


def _fold_homophone_token(word: str) -> str:
    # Q11: chuẩn hoá biến thể chính tả/đồng âm giọng Bắc trong CER (`i/y`, `ch/tr`, `s/x`, `d/gi`).
    w = word.replace("y", "i")
    if w.startswith("tr"):
        w = "ch" + w[2:]
    elif w.startswith("x"):
        w = "s" + w[1:]
    elif w.startswith("gi"):
        # Trong chính tả tiếng Việt, "gi" đứng trước "e/ê" (giết/giễu/giệu) tương đương "die..."
        w = ("die" + w[3:]) if (len(w) > 2 and w[2] == "e") else ("d" + w[2:])
    return w


def normalize_for_cer(text: str, *, fold_homophones: bool = False) -> str:
    text = strip_tags(text).lower()
    text = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = text.replace("đ", "d")
    text = PUNCT_RE.sub(" ", text)
    tokens = text.split()
    if fold_homophones:
        tokens = [_fold_homophone_token(w) for w in tokens]
    return " ".join(tokens)


def _edit_distance(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(
                min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb))
            )
        previous = current
    return previous[-1]


def character_error_rate(reference: str, hypothesis: str) -> float:
    ref = normalize_for_cer(reference, fold_homophones=True)
    hyp = normalize_for_cer(hypothesis, fold_homophones=True)
    if not ref:
        return 0.0 if not hyp else 1.0
    return _edit_distance(ref, hyp) / len(ref)


# ---------------------------------------------------------------- audio metrics

def _samples(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float64) / 32768.0


def _db(value: float) -> float:
    return 20.0 * math.log10(max(value, 1e-12))


def peak_dbfs(pcm: bytes) -> float | None:
    samples = _samples(pcm)
    if samples.size == 0:
        return None
    return _db(float(np.max(np.abs(samples))))


def rms_dbfs(pcm: bytes) -> float | None:
    samples = _samples(pcm)
    if samples.size == 0:
        return None
    return _db(float(np.sqrt(np.mean(samples * samples))))


def clip_ratio(pcm: bytes) -> float:
    raw = np.frombuffer(pcm, dtype=np.int16).astype(np.int32)
    if raw.size == 0:
        return 0.0
    return float(np.count_nonzero(np.abs(raw) >= 32767) / raw.size)


def noise_floor_dbfs(pcm: bytes, sample_rate: int, *, frame_ms: float | None = None) -> float | None:
    if frame_ms is None:
        frame_ms = float(load_thresholds()["clean"]["noise_frame_ms"])
    samples = _samples(pcm)
    frame = max(int(sample_rate * frame_ms / 1000.0), 1)
    if samples.size < frame:
        return None
    floors = []
    for start in range(0, samples.size - frame + 1, frame):
        seg = samples[start:start + frame]
        floors.append(_db(float(np.sqrt(np.mean(seg * seg)))))
    return min(floors) if floors else None


def detect_silences(
    pcm: bytes,
    sample_rate: int,
    *,
    threshold_db: float | None = None,
    min_silence_s: float | None = None,
    frame_ms: float | None = None,
) -> list[dict]:
    if threshold_db is None or frame_ms is None or min_silence_s is None:
        preset = load_thresholds()
        if threshold_db is None:
            threshold_db = float(preset["silence"]["threshold_db"])
        if frame_ms is None:
            frame_ms = float(preset["silence"]["frame_ms"])
        if min_silence_s is None:
            min_silence_s = float(preset["pause"]["min_pause_s"])
    samples = _samples(pcm)
    frame = max(int(sample_rate * frame_ms / 1000.0), 1)
    silences: list[dict] = []
    run_start: float | None = None
    run_end: float | None = None
    for start in range(0, max(samples.size - frame + 1, 0), frame):
        seg = samples[start:start + frame]
        db = _db(float(np.sqrt(np.mean(seg * seg))))
        t0 = start / sample_rate
        t1 = (start + frame) / sample_rate
        if db < threshold_db:
            if run_start is None:
                run_start, run_end = t0, t1
            else:
                run_end = t1
        elif run_start is not None:
            if run_end is not None and run_end - run_start >= min_silence_s:
                silences.append({"start": run_start, "end": run_end, "duration": run_end - run_start})
            run_start = run_end = None
    if run_start is not None and run_end is not None and run_end - run_start >= min_silence_s:
        silences.append({"start": run_start, "end": run_end, "duration": run_end - run_start})
    return silences


def _words_align(
    words: list[dict],
    syllable_counts: list[int],
    *,
    min_tolerance: int | None = None,
    relative_tolerance: float | None = None,
) -> bool:
    total_syllables = sum(syllable_counts)
    if not words or not total_syllables:
        return False
    if min_tolerance is None or relative_tolerance is None:
        pause_cfg = load_thresholds()["pause"]
        if min_tolerance is None:
            min_tolerance = int(pause_cfg["word_align_min_tolerance"])
        if relative_tolerance is None:
            relative_tolerance = float(pause_cfg["word_align_relative_tolerance"])
    tolerance = max(
        min_tolerance,
        int(relative_tolerance * total_syllables),
    )
    return abs(len(words) - total_syllables) <= tolerance


def _expected_pause_words(
    plan: list[PauseEvent], syllable_counts: list[int]
) -> list[tuple[PauseEvent, int]]:
    """Map từng boundary (kể cả Ngắt) sang index của Tiếng đứng trước nó."""
    cumulative: list[int] = []
    total = 0
    for count in syllable_counts:
        cumulative.append(total)
        total += count
    expected: list[tuple[PauseEvent, int]] = []
    for event in plan:
        if event.kind not in PAUSE_KINDS:
            continue
        if event.line_index >= len(cumulative):
            continue
        expected.append(
            (event, cumulative[event.line_index] + event.syllable_position - 1)
        )
    return expected


def required_pause_s(
    event: PauseEvent, *, min_pause_s: float, ngat_min_pause_s: float
) -> float:
    """Ngắt trong Dòng ngắn hơn Nghỉ dòng/Nghỉ khổ nên có ngưỡng riêng."""
    return ngat_min_pause_s if event.kind == "ngat" else min_pause_s


def _expected_gaps(
    expected: list[tuple[PauseEvent, int]],
    words: list[dict],
    *,
    min_pause_s: float,
    ngat_min_pause_s: float,
):
    """Yield (event, index, end, gap, required) cho từng boundary đo được."""
    for event, index in expected:
        if index < 0 or index + 1 >= len(words):
            continue
        end = words[index].get("end")
        nxt = words[index + 1].get("start")
        if end is None or nxt is None:
            continue
        required = required_pause_s(
            event, min_pause_s=min_pause_s, ngat_min_pause_s=ngat_min_pause_s
        )
        yield event, index, float(end), float(nxt) - float(end), required


def _positional_pause_match(
    expected: list[tuple[PauseEvent, int]],
    words: list[dict],
    *,
    min_pause_s: float,
    ngat_min_pause_s: float,
) -> int:
    return sum(
        1
        for _event, _index, _end, gap, required in _expected_gaps(
            expected,
            words,
            min_pause_s=min_pause_s,
            ngat_min_pause_s=ngat_min_pause_s,
        )
        if gap >= required - 1e-9
    )


def pause_structure(
    plan: list[PauseEvent],
    silences: list[dict],
    *,
    min_pause_s: float | None = None,
    ngat_min_pause_s: float | None = None,
    gate_ratio: float | None = None,
    word_align_min_tolerance: int | None = None,
    word_align_relative_tolerance: float | None = None,
    words: list[dict] | None = None,
    syllable_counts: list[int] | None = None,
) -> dict:
    if (
        min_pause_s is None
        or ngat_min_pause_s is None
        or gate_ratio is None
        or word_align_min_tolerance is None
        or word_align_relative_tolerance is None
    ):
        pause_cfg = load_thresholds()["pause"]
        if min_pause_s is None:
            min_pause_s = float(pause_cfg["min_pause_s"])
        if ngat_min_pause_s is None:
            ngat_min_pause_s = float(pause_cfg["ngat_min_pause_s"])
        if gate_ratio is None:
            gate_ratio = float(pause_cfg["gate_ratio"])
        if word_align_min_tolerance is None:
            word_align_min_tolerance = int(pause_cfg["word_align_min_tolerance"])
        if word_align_relative_tolerance is None:
            word_align_relative_tolerance = float(pause_cfg["word_align_relative_tolerance"])

    boundary = [p for p in plan if p.kind in PAUSE_KINDS]
    expected = len(boundary)
    if expected == 0:
        return {"expected": 0, "actual": 0, "missing": 0, "ratio": 1.0, "gate_ok": True, "mode": "none"}

    mode = "count"
    # Fallback đếm không map được loại boundary, nên giữ ngưỡng Nghỉ dòng/khổ
    # để không vô tình chấp nhận pause quá ngắn.
    actual = min(
        expected,
        len([s for s in silences if s["duration"] >= min_pause_s]),
    )
    if words and syllable_counts and _words_align(
        words,
        syllable_counts,
        min_tolerance=word_align_min_tolerance,
        relative_tolerance=word_align_relative_tolerance,
    ):
        actual = _positional_pause_match(
            _expected_pause_words(boundary, syllable_counts),
            words,
            min_pause_s=min_pause_s,
            ngat_min_pause_s=ngat_min_pause_s,
        )
        mode = "positional"

    missing = max(0, expected - actual)
    ratio = min(actual, expected) / expected
    return {
        "expected": expected,
        "actual": actual,
        "missing": missing,
        "ratio": ratio,
        "gate_ok": ratio >= gate_ratio,
        "mode": mode,
    }


# ---------------------------------------------------------------- pause repair


def repair_take_pauses(
    pcm: bytes,
    sample_rate: int,
    *,
    channels: int = 1,
    sampwidth: int = 2,
    plan: list[PauseEvent],
    words: list[dict],
    syllable_counts: list[int],
    thresholds: dict,
) -> tuple[bytes, list[dict], list[dict]]:
    """Pause repair bằng word timestamps: chèn silence đủ ngưỡng, không gọi lại TTS.

    Chạy khi pause gate < ngưỡng `pause.gate_ratio` hoặc số pause thiếu đạt
    `pause.missing_hard_fail` (tránh vùng chết >=80% vẫn bị hard-fail trên bài dài),
    với điều kiện word list khớp số Tiếng. Trả PCM mới, log repair và word
    timestamps đã dịch theo silence để lần chấm lại thấy gap mới.
    """
    pause_cfg = _section_with_defaults(thresholds, "pause")
    silence_cfg = _section_with_defaults(thresholds, "silence")
    word_align_min = int(pause_cfg["word_align_min_tolerance"])
    word_align_rel = float(pause_cfg["word_align_relative_tolerance"])
    if not words or not syllable_counts or not _words_align(
        words,
        syllable_counts,
        min_tolerance=word_align_min,
        relative_tolerance=word_align_rel,
    ):
        return pcm, [], words

    min_pause_s = float(pause_cfg["min_pause_s"])
    ngat_min_pause_s = float(pause_cfg["ngat_min_pause_s"])
    gate_ratio = float(pause_cfg["gate_ratio"])
    missing_hard_fail = int(pause_cfg["missing_hard_fail"])
    silences = detect_silences(
        pcm,
        sample_rate,
        threshold_db=float(silence_cfg["threshold_db"]),
        min_silence_s=ngat_min_pause_s,
        frame_ms=float(silence_cfg["frame_ms"]),
    )
    gate = pause_structure(
        plan,
        silences,
        min_pause_s=min_pause_s,
        ngat_min_pause_s=ngat_min_pause_s,
        gate_ratio=gate_ratio,
        word_align_min_tolerance=word_align_min,
        word_align_relative_tolerance=word_align_rel,
        words=words,
        syllable_counts=syllable_counts,
    )
    if gate["gate_ok"] and gate["missing"] < missing_hard_fail:
        return pcm, [], words

    frames_by_sample: dict[int, int] = {}
    inserted_s_by_time: dict[float, float] = {}
    repairs: list[dict] = []
    expected = _expected_pause_words(plan, syllable_counts)
    total_samples = len(pcm) // max(1, channels * sampwidth)
    for event, index, end, gap, required in _expected_gaps(
        expected,
        words,
        min_pause_s=min_pause_s,
        ngat_min_pause_s=ngat_min_pause_s,
    ):
        if gap >= required:
            continue
        need_s = required - gap
        frames = int(math.ceil(need_s * sample_rate))
        inserted_s = frames / sample_rate
        sample_idx = int(round(end * sample_rate))
        if sample_idx > total_samples:
            continue
        frames_by_sample[sample_idx] = max(frames_by_sample.get(sample_idx, 0), frames)
        inserted_s_by_time[end] = max(
            inserted_s_by_time.get(end, 0.0), inserted_s
        )
        repairs.append(
            {
                "kind": event.kind,
                "line_index": event.line_index,
                "syllable_position": event.syllable_position,
                "word_index": index,
                "at_s": end,
                "gap_s": gap,
                "required_s": required,
                "inserted_s": inserted_s,
            }
        )

    if not repairs:
        return pcm, [], words

    # Word sau boundary phải dịch theo silence vừa chèn, nếu không lần chấm lại
    # vẫn thấy gap cũ và pause gate không cải thiện.
    ordered = sorted(inserted_s_by_time.items())
    shifted_words: list[dict] = []
    for word in words:
        start = word.get("start")
        if start is None:
            shifted_words.append(dict(word))
            continue
        delta = sum(amount for at, amount in ordered if at <= float(start) + 1e-9)
        moved = dict(word)
        moved["start"] = float(start) + delta
        if word.get("end") is not None:
            moved["end"] = float(word["end"]) + delta
        shifted_words.append(moved)

    # Verify bằng word timestamps đã dịch, không chỉ tin vào phép chèn.
    for repair in repairs:
        index = int(repair["word_index"])
        if 0 <= index and index + 1 < len(shifted_words):
            gap_after = float(shifted_words[index + 1]["start"]) - float(
                shifted_words[index]["end"]
            )
            repair["gap_after_s"] = gap_after
            repair["verified"] = gap_after >= float(repair["required_s"]) - 1e-9
        else:
            repair["verified"] = False

    return (
        insert_silences_smooth(
            pcm,
            sample_rate,
            channels=channels,
            sampwidth=sampwidth,
            frames_by_offset=frames_by_sample,
        ),
        repairs,
        shifted_words,
    )


# ---------------------------------------------------------------- component scores

def tempo_s_per_syllable(duration_s: float, syllables: int) -> float:
    return duration_s / syllables if syllables else 0.0


def tempo_score(tempo: float, lo: float, hi: float) -> float:
    if lo <= tempo <= hi:
        return 1.0
    if tempo < lo:
        return max(0.0, 1.0 - (lo - tempo) / lo)
    return max(0.0, 1.0 - (tempo - hi) / hi)


def pitch_score(
    median: float | None,
    std: float | None,
    band: tuple[float, float],
    std_limit: float,
    *,
    fallback_score: float | None = None,
    std_penalty_max: float | None = None,
) -> float:
    if fallback_score is None or std_penalty_max is None:
        pitch_cfg = load_thresholds()["pitch"]
        if fallback_score is None:
            fallback_score = float(pitch_cfg["fallback_score"])
        if std_penalty_max is None:
            std_penalty_max = float(pitch_cfg["std_penalty_max"])
    if median is None:
        return fallback_score
    lo, hi = band
    if lo <= median <= hi:
        base = 1.0
    elif median < lo:
        base = max(0.0, 1.0 - (lo - median) / max(lo, 1e-9))
    else:
        base = max(0.0, 1.0 - (median - hi) / max(hi, 1e-9))
    if std is not None and std > std_limit:
        base -= min(std_penalty_max, (std - std_limit) / std_limit * std_penalty_max)
    return max(0.0, base)


def clean_score(
    *,
    peak_db: float | None,
    clip: float,
    noise_db: float | None,
    lufs: float | None,
    thresholds: dict,
    clip_limit: float,
) -> float:
    cfg = thresholds
    if not all(
        k in cfg
        for k in ("peak_scale_db", "noise_scale_db", "lufs_out_of_range_score", "fallback_score")
    ):
        defaults = load_thresholds()["clean"]
        cfg = {**defaults, **cfg}
    parts: list[float] = []
    if peak_db is not None:
        limit = float(cfg["peak_max_dbfs"])
        scale = max(float(cfg["peak_scale_db"]), 1e-9)
        parts.append(1.0 if peak_db <= limit else max(0.0, 1.0 - (peak_db - limit) / scale))
    parts.append(1.0 if clip <= clip_limit else 0.0)
    if noise_db is not None:
        limit = float(cfg["noise_floor_dbfs"])
        scale = max(float(cfg["noise_scale_db"]), 1e-9)
        parts.append(1.0 if noise_db <= limit else max(0.0, 1.0 - (noise_db - limit) / scale))
    if lufs is not None:
        lo, hi = float(cfg["lufs_min"]), float(cfg["lufs_max"])
        parts.append(1.0 if lo <= lufs <= hi else float(cfg["lufs_out_of_range_score"]))
    return sum(parts) / len(parts) if parts else float(cfg["fallback_score"])


def integrity_score(
    pcm: bytes,
    sample_rate: int,
    *,
    tail_ms: float | None = None,
    tail_dbfs: float | None = None,
    click_limit: float | None = None,
    head_ms: float | None = None,
    head_click_score: float | None = None,
    empty_score: float | None = None,
) -> tuple[float, list[str]]:
    if any(
        v is None
        for v in (tail_ms, tail_dbfs, click_limit, head_ms, head_click_score, empty_score)
    ):
        cfg = load_thresholds()["integrity"]
        if tail_ms is None:
            tail_ms = float(cfg["tail_ms"])
        if tail_dbfs is None:
            tail_dbfs = float(cfg["tail_dbfs"])
        if click_limit is None:
            click_limit = float(cfg["click_limit"])
        if head_ms is None:
            head_ms = float(cfg["head_ms"])
        if head_click_score is None:
            head_click_score = float(cfg["head_click_score"])
        if empty_score is None:
            empty_score = float(cfg["empty_score"])

    notes: list[str] = []
    samples = _samples(pcm)
    if samples.size == 0:
        return empty_score, notes
    parts: list[float] = []

    n_tail = max(int(sample_rate * tail_ms / 1000.0), 1)
    tail = samples[-n_tail:] if samples.size >= n_tail else samples
    tail_db = _db(float(np.sqrt(np.mean(tail * tail))))
    if tail_db > tail_dbfs:
        parts.append(1.0)
    else:
        parts.append(0.0)
        notes.append(f"đuôi lửng ({tail_db:.1f} dBFS < {tail_dbfs})")

    head = samples[: max(int(sample_rate * head_ms / 1000.0), 2)]
    click = float(np.max(np.abs(np.diff(head)))) if head.size > 1 else 0.0
    if click < click_limit:
        parts.append(1.0)
    else:
        parts.append(head_click_score)
        notes.append("click đầu")

    return sum(parts) / len(parts), notes


# ---------------------------------------------------------------- take scoring

def score_take(
    *,
    take_index: int,
    audio: AudioResult,
    transcript: TranscriptResult | None,
    context: ScoreContext,
    voice_entry: dict,
    thresholds: dict,
    lufs: float | None = None,
    pause_repair: list[dict] | None = None,
) -> TakeScore:
    if transcript is None:
        return TakeScore(
            take_index=take_index,
            total=0.0,
            breakdown={},
            hard_fail=False,
            notes=["Unscored: ASR lỗi"],
            metrics={},
            unscored=True,
        )

    weights = _section_with_defaults(thresholds, "weights")
    pause_cfg = _section_with_defaults(thresholds, "pause")
    silence_cfg = _section_with_defaults(thresholds, "silence")
    tempo_cfg = _section_with_defaults(thresholds, "tempo")
    pitch_cfg = _section_with_defaults(thresholds, "pitch")
    clean_cfg = _section_with_defaults(thresholds, "clean")
    integrity_cfg = _section_with_defaults(thresholds, "integrity")
    hard_fail_cfg = _section_with_defaults(thresholds, "hard_fail")

    notes: list[str] = []
    min_pause_s = float(pause_cfg["min_pause_s"])
    ngat_min_pause_s = float(pause_cfg["ngat_min_pause_s"])
    gate_ratio = float(pause_cfg["gate_ratio"])
    word_align_min = int(pause_cfg["word_align_min_tolerance"])
    word_align_rel = float(pause_cfg["word_align_relative_tolerance"])

    cer_value = character_error_rate(context.speech_text, transcript.text)
    cer_component = max(0.0, 1.0 - cer_value / max(float(hard_fail_cfg["cer"]), 1e-9))

    silences = detect_silences(
        audio.audio,
        audio.sample_rate,
        threshold_db=float(silence_cfg["threshold_db"]),
        min_silence_s=ngat_min_pause_s,
        frame_ms=float(silence_cfg["frame_ms"]),
    )
    pauses = pause_structure(
        context.pause_plan,
        silences,
        min_pause_s=min_pause_s,
        ngat_min_pause_s=ngat_min_pause_s,
        gate_ratio=gate_ratio,
        word_align_min_tolerance=word_align_min,
        word_align_relative_tolerance=word_align_rel,
        words=transcript.words,
        syllable_counts=context.syllable_counts,
    )

    syllables = sum(context.syllable_counts)
    tempo_value = tempo_s_per_syllable(audio.duration_s, syllables)
    tempo_lo = float(tempo_cfg["min_s_per_syllable"])
    tempo_hi = float(tempo_cfg["max_s_per_syllable"])
    tempo_component = tempo_score(tempo_value, tempo_lo, tempo_hi)
    if not (tempo_lo <= tempo_value <= tempo_hi):
        notes.append(f"tempo {tempo_value:.2f} s/tiếng ngoài {tempo_lo:g}–{tempo_hi:g}")

    f0_median, f0_std = estimate_f0_stats(audio.audio, audio.sample_rate)
    band = tuple(voice_entry.get("f0_band") or pitch_cfg["default_f0_band"])
    std_limit = float(pitch_cfg["f0_std_limit_hz"])
    pitch_component = pitch_score(
        f0_median,
        f0_std,
        band,
        std_limit,
        fallback_score=float(pitch_cfg["fallback_score"]),
        std_penalty_max=float(pitch_cfg["std_penalty_max"]),
    )
    if f0_median is None:
        notes.append("không đo được F0")
    elif not (band[0] <= f0_median <= band[1]):
        notes.append(f"F0 {f0_median:.0f} Hz ngoài band {band[0]:g}–{band[1]:g}")
    if f0_std is not None and f0_std > std_limit:
        notes.append(f"F0 std {f0_std:.0f} Hz > {std_limit:g} (lên bổng)")

    peak = peak_dbfs(audio.audio)
    noise = noise_floor_dbfs(
        audio.audio, audio.sample_rate, frame_ms=float(clean_cfg["noise_frame_ms"])
    )
    clip = clip_ratio(audio.audio)
    clean_component = clean_score(
        peak_db=peak,
        clip=clip,
        noise_db=noise,
        lufs=lufs,
        thresholds=clean_cfg,
        clip_limit=float(hard_fail_cfg["clip_ratio"]),
    )
    if peak is not None and peak > float(clean_cfg["peak_max_dbfs"]):
        notes.append(f"peak {peak:.1f} dBFS > {float(clean_cfg['peak_max_dbfs']):g}")
    if noise is not None and noise > float(clean_cfg["noise_floor_dbfs"]):
        notes.append(f"noise floor {noise:.0f} dBFS > {float(clean_cfg['noise_floor_dbfs']):g}")
    if lufs is not None and not (
        float(clean_cfg["lufs_min"]) <= lufs <= float(clean_cfg["lufs_max"])
    ):
        notes.append(
            f"LUFS {lufs:.1f} ngoài {float(clean_cfg['lufs_min']):g}…{float(clean_cfg['lufs_max']):g}"
        )

    integrity_component, integrity_notes = integrity_score(
        audio.audio,
        audio.sample_rate,
        tail_ms=float(integrity_cfg["tail_ms"]),
        tail_dbfs=float(integrity_cfg["tail_dbfs"]),
        click_limit=float(integrity_cfg["click_limit"]),
        head_ms=float(integrity_cfg["head_ms"]),
        head_click_score=float(integrity_cfg["head_click_score"]),
        empty_score=float(integrity_cfg["empty_score"]),
    )
    notes.extend(integrity_notes)

    breakdown = {
        "cer": cer_component,
        "pauses": pauses["ratio"],
        "tempo": tempo_component,
        "pitch": pitch_component,
        "clean": clean_component,
        "integrity": integrity_component,
    }
    total = sum(float(weights[key]) * breakdown.get(key, 0.0) for key in weights)

    hard_fail = False
    if cer_value > float(hard_fail_cfg["cer"]):
        hard_fail = True
        notes.append(f"CER {cer_value:.3f} > {hard_fail_cfg['cer']}")
    if clip > float(hard_fail_cfg["clip_ratio"]):
        hard_fail = True
        notes.append(f"clip {clip:.3%} > {float(hard_fail_cfg['clip_ratio']):.1%}")
    if pauses["missing"] >= int(pause_cfg["missing_hard_fail"]):
        hard_fail = True
        notes.append(f"thiếu {pauses['missing']} pause so với Pause plan")
    elif pauses["missing"] > 0:
        notes.append(f"thiếu {pauses['missing']} pause")
    repairs = list(pause_repair or [])
    if not pauses["gate_ok"]:
        if repairs:
            notes.append(
                f"pause gate {pauses['ratio']:.0%} < {gate_ratio:.0%} — vẫn cần pause repair"
            )
        else:
            notes.append(
                f"pause gate {pauses['ratio']:.0%} < {gate_ratio:.0%} — không repair được "
                "(thiếu word timestamps hoặc không khớp số Tiếng)"
            )
    if repairs:
        verified = sum(1 for repair in repairs if repair.get("verified", True))
        notes.append(f"đã pause repair {verified}/{len(repairs)} boundary")
        if verified < len(repairs):
            notes.append("pause repair chưa đạt ngưỡng ở một số boundary")

    metrics = {
        "cer": cer_value,
        "tempo_s_per_syllable": tempo_value,
        "f0_median_hz": f0_median,
        "f0_std_hz": f0_std,
        "clip_ratio": clip,
        "peak_dbfs": peak,
        "noise_floor_dbfs": noise,
        "lufs": lufs,
        "pause_expected": pauses["expected"],
        "pause_actual": pauses["actual"],
        "pause_missing": pauses["missing"],
        "pause_mode": pauses["mode"],
        "pause_gate_ok": pauses["gate_ok"],
        "pause_repair": repairs,
        "duration_s": audio.duration_s,
        "syllables": syllables,
    }

    return TakeScore(
        take_index=take_index,
        total=total,
        breakdown=breakdown,
        hard_fail=hard_fail,
        notes=notes,
        metrics=metrics,
    )


@dataclass(frozen=True)
class PickResult:
    take_index: int | None
    mode: str | None  # "auto" | "best_effort" | None
    reason: str = ""


def auto_pick(scores: list[TakeScore]) -> PickResult:
    """Chọn Take tốt nhất; khi mọi Take Hard-fail thì trả best-effort kèm lý do."""
    scored = [s for s in scores if not s.unscored]
    if not scored:
        if scores:
            reason = (
                f"Tất cả {len(scores)} Take đều Unscored (ASR lỗi); "
                "không chọn Auto-pick."
            )
        else:
            reason = "Không có Take nào để chấm."
        return PickResult(None, None, reason)

    eligible = [s for s in scored if not s.hard_fail]
    if eligible:
        best = max(eligible, key=lambda s: s.total)
        return PickResult(best.take_index, "auto")

    best = max(scored, key=lambda s: s.total)
    return PickResult(
        best.take_index,
        "best_effort",
        (
            f"Tất cả {len(scored)} Take đều Hard-fail; chọn Take {best.take_index + 1} "
            f"điểm cao nhất ({best.total:.3f}) làm best-effort. Nên render thêm Take."
        ),
    )
