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
PAUSE_KINDS = ("ngat", "nghi_dong", "nghi_kho")
WORD_ALIGN_MIN_TOLERANCE = 2
WORD_ALIGN_RELATIVE_TOLERANCE = 0.15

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


def _words_align(words: list[dict], syllable_counts: list[int]) -> bool:
    total_syllables = sum(syllable_counts)
    if not words or not total_syllables:
        return False
    tolerance = max(
        WORD_ALIGN_MIN_TOLERANCE,
        int(WORD_ALIGN_RELATIVE_TOLERANCE * total_syllables),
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
        if gap >= required
    )


def pause_structure(
    plan: list[PauseEvent],
    silences: list[dict],
    *,
    min_pause_s: float = 0.22,
    ngat_min_pause_s: float = 0.15,
    words: list[dict] | None = None,
    syllable_counts: list[int] | None = None,
) -> dict:
    boundary = [p for p in plan if p.kind in PAUSE_KINDS]
    expected = len(boundary)
    if expected == 0:
        return {"expected": 0, "actual": 0, "missing": 0, "ratio": 1.0, "gate_ok": True, "mode": "none"}

    mode = "count"
    # Fallback đếm không map được loại boundary, nên giữ ngưỡng Nghỉ dòng/khổ
    # (0,22s) để không vô tình chấp nhận pause quá ngắn.
    actual = min(
        expected,
        len([s for s in silences if s["duration"] >= min_pause_s]),
    )
    if words and syllable_counts and _words_align(words, syllable_counts):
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
        "gate_ok": ratio >= 0.8,
        "mode": mode,
    }


# ---------------------------------------------------------------- pause repair

def _insert_silences(
    pcm: bytes,
    *,
    channels: int,
    sampwidth: int,
    zero_bytes_by_offset: dict[int, int],
) -> bytes:
    """Chèn zero-frame tại byte offset, duyệt từ phải sang trái để offset cũ không lệch."""
    frame_bytes = channels * sampwidth
    normalized: dict[int, int] = {}
    for raw_offset, nbytes in zero_bytes_by_offset.items():
        offset = min(max(raw_offset, 0), len(pcm))
        offset -= offset % frame_bytes
        normalized[offset] = max(normalized.get(offset, 0), nbytes)
    pieces: list[bytes] = []
    prev = len(pcm)
    for offset in sorted(normalized, reverse=True):
        pieces.append(pcm[offset:prev])
        pieces.append(b"\x00" * normalized[offset])
        prev = offset
    pieces.append(pcm[:prev])
    pieces.reverse()
    return b"".join(pieces)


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

    Chỉ chạy khi pause gate < 80% và word list khớp số Tiếng. Trả PCM mới, log
    repair và word timestamps đã dịch theo silence để lần chấm lại thấy gap mới.
    """
    if not words or not syllable_counts or not _words_align(words, syllable_counts):
        return pcm, [], words

    min_pause_s = float(thresholds["pause"]["min_pause_s"])
    ngat_min_pause_s = float(thresholds["pause"]["ngat_min_pause_s"])
    silences = detect_silences(
        pcm,
        sample_rate,
        threshold_db=thresholds["silence"]["threshold_db"],
        min_silence_s=ngat_min_pause_s,
        frame_ms=thresholds["silence"]["frame_ms"],
    )
    gate = pause_structure(
        plan,
        silences,
        min_pause_s=min_pause_s,
        ngat_min_pause_s=ngat_min_pause_s,
        words=words,
        syllable_counts=syllable_counts,
    )
    if gate["gate_ok"]:
        return pcm, [], words

    frame_bytes = channels * sampwidth
    zero_bytes_by_offset: dict[int, int] = {}
    inserted_s_by_time: dict[float, float] = {}
    repairs: list[dict] = []
    expected = _expected_pause_words(plan, syllable_counts)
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
        offset = int(round(end * sample_rate)) * frame_bytes
        if offset > len(pcm):
            continue
        zero_bytes_by_offset[offset] = max(
            zero_bytes_by_offset.get(offset, 0), frames * frame_bytes
        )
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
        _insert_silences(
            pcm,
            channels=channels,
            sampwidth=sampwidth,
            zero_bytes_by_offset=zero_bytes_by_offset,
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

    weights = thresholds["weights"]
    notes: list[str] = []
    min_pause_s = float(thresholds["pause"]["min_pause_s"])
    ngat_min_pause_s = float(thresholds["pause"]["ngat_min_pause_s"])

    cer_value = character_error_rate(context.speech_text, transcript.text)
    cer_component = max(0.0, 1.0 - cer_value / max(thresholds["hard_fail"]["cer"], 1e-9))

    silences = detect_silences(
        audio.audio,
        audio.sample_rate,
        threshold_db=thresholds["silence"]["threshold_db"],
        min_silence_s=ngat_min_pause_s,
        frame_ms=thresholds["silence"]["frame_ms"],
    )
    pauses = pause_structure(
        context.pause_plan,
        silences,
        min_pause_s=min_pause_s,
        ngat_min_pause_s=ngat_min_pause_s,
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
        click_limit=float(thresholds["integrity"]["click_limit"]),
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
    repairs = list(pause_repair or [])
    if not pauses["gate_ok"]:
        if repairs:
            notes.append(
                f"pause gate {pauses['ratio']:.0%} < 80% — vẫn cần pause repair"
            )
        else:
            notes.append(
                f"pause gate {pauses['ratio']:.0%} < 80% — không repair được "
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
