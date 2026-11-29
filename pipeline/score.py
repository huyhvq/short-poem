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

from .f0 import estimate_f0_stats
from .types import AudioResult, PauseEvent, TakeScore, TranscriptResult

TAG_RE = re.compile(r"<[^>]+>")
PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)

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


# ---------------------------------------------------------------- CER

def strip_tags(text: str) -> str:
    return TAG_RE.sub(" ", text)


def normalize_for_cer(text: str) -> str:
    text = strip_tags(text).lower()
    text = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = text.replace("đ", "d")
    text = PUNCT_RE.sub(" ", text)
    return " ".join(text.split())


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
    ref = normalize_for_cer(reference)
    hyp = normalize_for_cer(hypothesis)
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


def noise_floor_dbfs(pcm: bytes, sample_rate: int, *, frame_ms: float = 20.0) -> float | None:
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
    threshold_db: float = -40.0,
    min_silence_s: float = 0.22,
    frame_ms: float = 10.0,
) -> list[dict]:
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


def _expected_pause_words(plan: list[PauseEvent], syllable_counts: list[int]) -> list[tuple[PauseEvent, int]]:
    cumulative: list[int] = []
    total = 0
    for count in syllable_counts:
        cumulative.append(total)
        total += count
    expected: list[tuple[PauseEvent, int]] = []
    for event in plan:
        if event.kind not in ("nghi_dong", "nghi_kho"):
            continue
        if event.line_index >= len(cumulative):
            continue
        expected.append((event, cumulative[event.line_index] + event.syllable_position - 1))
    return expected


def _positional_pause_match(expected: list[tuple[PauseEvent, int]], words: list[dict], min_pause_s: float) -> int:
    matched = 0
    for _event, index in expected:
        if index < 0 or index + 1 >= len(words):
            continue
        end = words[index].get("end")
        nxt = words[index + 1].get("start")
        if end is not None and nxt is not None and (nxt - end) >= min_pause_s:
            matched += 1
    return matched


def pause_structure(
    plan: list[PauseEvent],
    silences: list[dict],
    *,
    min_pause_s: float = 0.22,
    words: list[dict] | None = None,
    syllable_counts: list[int] | None = None,
) -> dict:
    boundary = [p for p in plan if p.kind in ("nghi_dong", "nghi_kho")]
    expected = len(boundary)
    if expected == 0:
        return {"expected": 0, "actual": 0, "missing": 0, "ratio": 1.0, "gate_ok": True, "mode": "none"}

    mode = "count"
    actual = len([s for s in silences if s["duration"] >= min_pause_s])
    if words and syllable_counts:
        total_syllables = sum(syllable_counts)
        # Guard: word list phải khớp gần với số Tiếng, nếu không fallback đếm.
        if total_syllables and abs(len(words) - total_syllables) <= max(2, int(0.15 * total_syllables)):
            actual = _positional_pause_match(
                _expected_pause_words(boundary, syllable_counts), words, min_pause_s
            )
            mode = "positional"

    missing = max(0, expected - actual)
    ratio = min(actual, expected) / expected
    return {
        "expected": expected,
        "actual": actual,
        "missing": missing,
        "ratio": ratio,
        "gate_ok": ratio >= 0.8,
        "mode": mode,
    }


# ---------------------------------------------------------------- component scores

def tempo_s_per_syllable(duration_s: float, syllables: int) -> float:
    return duration_s / syllables if syllables else 0.0


def tempo_score(tempo: float, lo: float, hi: float) -> float:
    if lo <= tempo <= hi:
        return 1.0
    if tempo < lo:
        return max(0.0, 1.0 - (lo - tempo) / lo)
    return max(0.0, 1.0 - (tempo - hi) / hi)


def pitch_score(median: float | None, std: float | None, band: tuple[float, float], std_limit: float) -> float:
    if median is None:
        return 0.5
    lo, hi = band
    if lo <= median <= hi:
        base = 1.0
    elif median < lo:
        base = max(0.0, 1.0 - (lo - median) / max(lo, 1e-9))
    else:
        base = max(0.0, 1.0 - (median - hi) / max(hi, 1e-9))
    if std is not None and std > std_limit:
        base -= min(0.5, (std - std_limit) / std_limit * 0.5)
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
    parts: list[float] = []
    if peak_db is not None:
        limit = thresholds["peak_max_dbfs"]
        parts.append(1.0 if peak_db <= limit else max(0.0, 1.0 - (peak_db - limit) / 10.0))
    parts.append(1.0 if clip <= clip_limit else 0.0)
    if noise_db is not None:
        limit = thresholds["noise_floor_dbfs"]
        parts.append(1.0 if noise_db <= limit else max(0.0, 1.0 - (noise_db - limit) / 20.0))
    if lufs is not None:
        lo, hi = thresholds["lufs_min"], thresholds["lufs_max"]
        parts.append(1.0 if lo <= lufs <= hi else 0.5)
    return sum(parts) / len(parts) if parts else 0.5


def integrity_score(
    pcm: bytes,
    sample_rate: int,
    *,
    tail_ms: float = 120.0,
    tail_dbfs: float = -35.0,
    click_limit: float = 0.5,
) -> tuple[float, list[str]]:
    notes: list[str] = []
    samples = _samples(pcm)
    if samples.size == 0:
        return 0.5, notes
    parts: list[float] = []

    n_tail = max(int(sample_rate * tail_ms / 1000.0), 1)
    tail = samples[-n_tail:] if samples.size >= n_tail else samples
    tail_db = _db(float(np.sqrt(np.mean(tail * tail))))
    if tail_db > tail_dbfs:
        parts.append(1.0)
    else:
        parts.append(0.0)
        notes.append(f"đuôi lửng ({tail_db:.1f} dBFS < {tail_dbfs})")

    head = samples[: max(int(sample_rate * 0.01), 2)]
    click = float(np.max(np.abs(np.diff(head)))) if head.size > 1 else 0.0
    if click < click_limit:
        parts.append(1.0)
    else:
        parts.append(0.5)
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

    weights = thresholds["weights"]
    notes: list[str] = []

    cer_value = character_error_rate(context.speech_text, transcript.text)
    cer_component = max(0.0, 1.0 - cer_value / max(thresholds["hard_fail"]["cer"], 1e-9))

    silences = detect_silences(
        audio.audio,
        audio.sample_rate,
        threshold_db=thresholds["silence"]["threshold_db"],
        min_silence_s=thresholds["pause"]["min_pause_s"],
        frame_ms=thresholds["silence"]["frame_ms"],
    )
    pauses = pause_structure(
        context.pause_plan,
        silences,
        min_pause_s=thresholds["pause"]["min_pause_s"],
        words=transcript.words,
        syllable_counts=context.syllable_counts,
    )

    syllables = sum(context.syllable_counts)
    tempo_value = tempo_s_per_syllable(audio.duration_s, syllables)
    tempo_lo = thresholds["tempo"]["min_s_per_syllable"]
    tempo_hi = thresholds["tempo"]["max_s_per_syllable"]
    tempo_component = tempo_score(tempo_value, tempo_lo, tempo_hi)
    if not (tempo_lo <= tempo_value <= tempo_hi):
        notes.append(f"tempo {tempo_value:.2f} s/tiếng ngoài {tempo_lo:g}–{tempo_hi:g}")

    f0_median, f0_std = estimate_f0_stats(audio.audio, audio.sample_rate)
    band = tuple(voice_entry.get("f0_band") or (0.0, 10000.0))
    std_limit = thresholds["pitch"]["f0_std_limit_hz"]
    pitch_component = pitch_score(f0_median, f0_std, band, std_limit)
    if f0_median is None:
        notes.append("không đo được F0")
    elif not (band[0] <= f0_median <= band[1]):
        notes.append(f"F0 {f0_median:.0f} Hz ngoài band {band[0]:g}–{band[1]:g}")
    if f0_std is not None and f0_std > std_limit:
        notes.append(f"F0 std {f0_std:.0f} Hz > {std_limit:g} (lên bổng)")

    peak = peak_dbfs(audio.audio)
    noise = noise_floor_dbfs(audio.audio, audio.sample_rate)
    clip = clip_ratio(audio.audio)
    clean_component = clean_score(
        peak_db=peak,
        clip=clip,
        noise_db=noise,
        lufs=lufs,
        thresholds=thresholds["clean"],
        clip_limit=thresholds["hard_fail"]["clip_ratio"],
    )
    if peak is not None and peak > thresholds["clean"]["peak_max_dbfs"]:
        notes.append(f"peak {peak:.1f} dBFS > {thresholds['clean']['peak_max_dbfs']:g}")
    if noise is not None and noise > thresholds["clean"]["noise_floor_dbfs"]:
        notes.append(f"noise floor {noise:.0f} dBFS > {thresholds['clean']['noise_floor_dbfs']:g}")
    if lufs is not None and not (thresholds["clean"]["lufs_min"] <= lufs <= thresholds["clean"]["lufs_max"]):
        notes.append(f"LUFS {lufs:.1f} ngoài {thresholds['clean']['lufs_min']:g}…{thresholds['clean']['lufs_max']:g}")

    integrity_component, integrity_notes = integrity_score(
        audio.audio,
        audio.sample_rate,
        tail_ms=thresholds["integrity"]["tail_ms"],
        tail_dbfs=thresholds["integrity"]["tail_dbfs"],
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
    total = sum(weights[key] * breakdown.get(key, 0.0) for key in weights)

    hard_fail = False
    if cer_value > thresholds["hard_fail"]["cer"]:
        hard_fail = True
        notes.append(f"CER {cer_value:.3f} > {thresholds['hard_fail']['cer']}")
    if clip > thresholds["hard_fail"]["clip_ratio"]:
        hard_fail = True
        notes.append(f"clip {clip:.3%} > {thresholds['hard_fail']['clip_ratio']:.1%}")
    if pauses["missing"] >= thresholds["pause"]["missing_hard_fail"]:
        hard_fail = True
        notes.append(f"thiếu {pauses['missing']} pause so với Pause plan")
    elif pauses["missing"] > 0:
        notes.append(f"thiếu {pauses['missing']} pause")
    if not pauses["gate_ok"]:
        notes.append(f"pause gate {pauses['ratio']:.0%} < 80% — cần pause repair (M3)")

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


def auto_pick(scores: list[TakeScore]) -> int | None:
    eligible = [s for s in scores if not s.hard_fail and not s.unscored]
    if not eligible:
        return None
    return max(eligible, key=lambda s: s.total).take_index
