"""F0 (fundamental frequency) — autocorrelation, chỉ numpy (không librosa).

Dùng cho audition (chốt f0_band) và Score (M2).
"""
from __future__ import annotations

import numpy as np

DEFAULTS = {
    "min_hz": 60.0,
    "max_hz": 400.0,
    "frame_ms": 25.0,
    "hop_ms": 10.0,
    "energy_floor": 1e6,
}


def frame_f0s(
    pcm: bytes,
    sample_rate: int,
    *,
    min_hz: float = 60.0,
    max_hz: float = 400.0,
    frame_ms: float = 25.0,
    hop_ms: float = 10.0,
    energy_floor: float = 1e6,
) -> list[float]:
    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float64)
    if samples.size == 0:
        return []

    frame = max(int(sample_rate * frame_ms / 1000.0), 1)
    hop = max(int(sample_rate * hop_ms / 1000.0), 1)
    min_lag = max(int(sample_rate / max_hz), 2)
    max_lag = min(int(sample_rate / min_hz), frame - 1)

    f0s: list[float] = []
    for start in range(0, samples.size - frame + 1, hop):
        seg = samples[start:start + frame]
        seg = seg - seg.mean()
        if float((seg * seg).sum()) < energy_floor:  # bỏ frame im lặng
            continue
        ac = np.correlate(seg, seg, mode="full")[frame - 1:]
        ac = ac / (ac[0] + 1e-9)
        lo, hi = min_lag, min(max_lag, ac.size - 1)
        if hi <= lo:
            continue
        lag = int(np.argmax(ac[lo:hi + 1])) + lo
        f0s.append(sample_rate / lag)
    return f0s


def estimate_f0_median(pcm: bytes, sample_rate: int, **kwargs) -> float | None:
    f0s = frame_f0s(pcm, sample_rate, **kwargs)
    return float(np.median(f0s)) if f0s else None


def estimate_f0_stats(pcm: bytes, sample_rate: int, **kwargs) -> tuple[float | None, float | None]:
    """Trả (median Hz, std Hz); (None, None) nếu toàn im lặng."""
    f0s = frame_f0s(pcm, sample_rate, **kwargs)
    if not f0s:
        return None, None
    arr = np.array(f0s)
    return float(np.median(arr)), float(np.std(arr))
