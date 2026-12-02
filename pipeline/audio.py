"""Helpers WAV <-> PCM canonical (24 kHz mono 16-bit) và ghép nối DSP mượt.

Không dùng `audioop` (đã bị xoá trong Python 3.13+). Gemini trả WAV có RIFF header;
canonical nội bộ là raw PCM (bỏ header). WAV/MP3 chỉ là export (ADR-0001).
"""
from __future__ import annotations

import io
import math
import wave

import numpy as np


def wav_bytes_to_pcm(wav_bytes: bytes) -> tuple[bytes, int, int, int]:
    """Trả (pcm, sample_rate, channels, sampwidth)."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as w:
        channels = w.getnchannels()
        sampwidth = w.getsampwidth()
        framerate = w.getframerate()
        pcm = w.readframes(w.getnframes())
    return pcm, framerate, channels, sampwidth


def pcm_to_wav_bytes(pcm: bytes, sample_rate: int, channels: int, sampwidth: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(sampwidth)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


def wav_duration_s(pcm: bytes, sample_rate: int, channels: int, sampwidth: int) -> float:
    if sample_rate <= 0 or channels * sampwidth == 0:
        return 0.0
    nframes = len(pcm) // (channels * sampwidth)
    return nframes / sample_rate


def trim_edges_pcm(
    pcm: bytes,
    sample_rate: int = 24000,
    *,
    threshold_db: float = -50.0,
    keep_head_ms: float = 25.0,
    keep_tail_ms: float = 40.0,
) -> np.ndarray:
    """Cắt khoảng lặng thừa đầu/cuối do TTS đệm sẵn, giữ lại đầu/đuôi thở tự nhiên."""
    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float64)
    if x.size == 0:
        return x
    win = max(1, int(sample_rate * 0.010))
    thresh = 32768.0 * (10.0 ** (threshold_db / 20.0))
    sq = np.convolve(x * x, np.ones(win) / win, mode="same")
    active = np.flatnonzero(np.sqrt(sq) > thresh)
    if active.size == 0:
        return x
    head_pad = int(sample_rate * keep_head_ms / 1000.0)
    tail_pad = int(sample_rate * keep_tail_ms / 1000.0)
    start = max(0, int(active[0]) - head_pad)
    end = min(x.size, int(active[-1]) + tail_pad)
    return x[start:end]


def apply_cosine_fades(
    samples: np.ndarray,
    sample_rate: int,
    *,
    fade_in_ms: float = 10.0,
    fade_out_ms: float = 18.0,
) -> np.ndarray:
    """Làm mượt hai đầu bằng half-cosine ramp để triệt tiêu click/step discontinuity."""
    out = samples.copy()
    if out.size == 0:
        return out
    n_in = min(out.size // 2, int(sample_rate * fade_in_ms / 1000.0))
    n_out = min(out.size // 2, int(sample_rate * fade_out_ms / 1000.0))
    if n_in > 1:
        out[:n_in] *= 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, n_in)))
    if n_out > 1:
        out[-n_out:] *= 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, n_out)))
    return out


def match_rms_db(
    samples: np.ndarray,
    *,
    target_dbfs: float = -20.5,
    max_gain_db: float = 6.0,
) -> np.ndarray:
    """Cân bằng âm lượng tuyến tính giữa Intro và các Phân khúc trước khi nối."""
    if samples.size == 0:
        return samples
    active = samples[np.abs(samples) > 32768.0 * (10.0 ** (-45.0 / 20.0))]
    if active.size == 0:
        return samples
    rms = float(np.sqrt(np.mean(active * active)))
    current_db = 20.0 * math.log10(max(rms / 32768.0, 1e-9))
    gain_db = float(np.clip(target_dbfs - current_db, -max_gain_db, max_gain_db))
    gain = 10.0 ** (gain_db / 20.0)
    return np.clip(samples * gain, -32767.0, 32767.0)


def _room_tone(
    n_samples: int,
    *,
    room_tone_dbfs: float = -74.0,
    rng: np.random.Generator,
) -> np.ndarray:
    if n_samples <= 0:
        return np.zeros(0, dtype=np.float64)
    noise_amp = 32768.0 * (10.0 ** (room_tone_dbfs / 20.0))
    return rng.normal(0.0, noise_amp, size=n_samples)


def stitch_segments_pcm(
    segments_pcm: list[bytes],
    gaps_s: list[float],
    *,
    sample_rate: int = 24000,
    room_tone_dbfs: float = -74.0,
    seed: int = 42,
    trim_silence: bool = True,
    match_levels: bool = True,
) -> bytes:
    """Ghép nối mượt nhiều đoạn PCM: Trim -> Level Match -> Cosine Fade -> Room-Tone Pad."""
    if len(gaps_s) != max(0, len(segments_pcm) - 1):
        raise ValueError("gaps_s phải có đúng len(segments_pcm) - 1 phần tử")
    for gap in gaps_s:
        if gap < 0:
            raise ValueError("gap_s phải >= 0")

    rng = np.random.default_rng(seed)
    pieces: list[np.ndarray] = []
    for idx, raw_pcm in enumerate(segments_pcm):
        seg = (
            trim_edges_pcm(raw_pcm, sample_rate)
            if trim_silence
            else np.frombuffer(raw_pcm, dtype=np.int16).astype(np.float64)
        )
        if match_levels:
            seg = match_rms_db(seg)
        seg = apply_cosine_fades(seg, sample_rate)
        pieces.append(seg)
        if idx < len(gaps_s):
            n_gap = max(0, int(round(gaps_s[idx] * sample_rate)))
            pieces.append(_room_tone(n_gap, room_tone_dbfs=room_tone_dbfs, rng=rng))

    joined = np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.float64)
    return np.clip(np.round(joined), -32767, 32767).astype(np.int16).tobytes()


def find_safe_splice_sample(
    samples: np.ndarray,
    approx_idx: int,
    sample_rate: int,
    *,
    search_ms: float = 60.0,
) -> int:
    """Tìm đáy năng lượng (RMS valley) + zero-crossing quanh vị trí dự kiến để cắt không click."""
    if samples.size <= 1:
        return min(max(0, approx_idx), samples.size)
    radius = int(sample_rate * search_ms / 1000.0)
    lo = max(1, approx_idx - radius)
    hi = min(samples.size - 1, approx_idx + radius)
    if hi <= lo:
        return min(max(0, approx_idx), samples.size)

    win = max(1, int(sample_rate * 0.005))
    region = samples[lo:hi]
    energy = np.convolve(region * region, np.ones(win) / win, mode="same")
    valley_idx = lo + int(np.argmin(energy))

    zc_radius = max(1, int(sample_rate * 0.002))
    zlo = max(1, valley_idx - zc_radius)
    zhi = min(samples.size - 1, valley_idx + zc_radius)
    signs = np.signbit(samples[zlo : zhi + 1])
    crossings = np.flatnonzero(signs[:-1] != signs[1:])
    if crossings.size > 0:
        return zlo + int(crossings[np.argmin(np.abs(zlo + crossings - valley_idx))])
    return valley_idx


def insert_silences_smooth(
    pcm: bytes,
    sample_rate: int,
    *,
    channels: int,
    sampwidth: int,
    frames_by_offset: dict[int, int],
    fade_ms: float = 8.0,
    room_tone_dbfs: float = -74.0,
    seed: int = 42,
) -> bytes:
    """Chèn khoảng lặng tại đáy năng lượng + zero-crossing kèm micro-fade (không click)."""
    if not frames_by_offset:
        return pcm
    if channels != 1 or sampwidth != 2:
        frame_bytes = channels * sampwidth
        pieces: list[bytes] = []
        prev = len(pcm)
        for sample_idx in sorted(frames_by_offset, reverse=True):
            byte_off = min(max(sample_idx * frame_bytes, 0), len(pcm))
            pieces.append(pcm[byte_off:prev])
            pieces.append(b"\x00" * (frames_by_offset[sample_idx] * frame_bytes))
            prev = byte_off
        pieces.append(pcm[:prev])
        pieces.reverse()
        return b"".join(pieces)

    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float64)
    rng = np.random.default_rng(seed)
    fade_n = max(2, int(round(sample_rate * fade_ms / 1000.0)))

    # Gộp các splice gần nhau và snap vào safe splice sample trước khi chèn từ phải sang trái
    resolved: dict[int, int] = {}
    for approx_idx, n_frames in frames_by_offset.items():
        if n_frames <= 0:
            continue
        safe_idx = find_safe_splice_sample(samples, approx_idx, sample_rate)
        resolved[safe_idx] = max(resolved.get(safe_idx, 0), n_frames)

    chunks: list[np.ndarray] = []
    prev = samples.size
    for idx in sorted(resolved, reverse=True):
        tail = samples[idx:prev].copy()
        n_in = min(tail.size, fade_n)
        if n_in > 1:
            tail[:n_in] *= 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, n_in)))
        chunks.append(tail)
        chunks.append(_room_tone(resolved[idx], room_tone_dbfs=room_tone_dbfs, rng=rng))
        prev = idx

    head = samples[:prev].copy()
    # Với vết cắt cuối cùng từ trái (nếu có splice ở cuối head): fade-out được áp lên từng đoạn giữa ở trên;
    # riêng tại `prev` (nếu prev < samples.size) ta cần fade-out đuôi của `head` / đoạn bên trái mỗi splice.
    chunks.append(head)
    chunks.reverse()

    # Áp fade-out lên mép trái của từng room-tone gap (các phần tử ở vị trí chẵn 0, 2, ... trừ cuối)
    for i in range(0, len(chunks) - 1, 2):
        left = chunks[i]
        n_out = min(left.size, fade_n)
        if n_out > 1:
            left[-n_out:] *= 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, n_out)))

    joined = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float64)
    return np.clip(np.round(joined), -32767, 32767).astype(np.int16).tobytes()
