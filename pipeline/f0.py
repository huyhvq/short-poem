"""F0 (fundamental frequency) — autocorrelation, chỉ numpy (không librosa).

Dùng cho audition (chốt f0_band) và Score (M2).
"""
from __future__ import annotations

import numpy as np

DEFAULTS = {
    "min_hz": 60.0,
    "max_hz": 400.0,
    "frame_ms": 45.0,
    "hop_ms": 10.0,
    "rms_floor": 0.01,
    "voicing_threshold": 0.55,
}


def frame_f0s(
    pcm: bytes,
    sample_rate: int,
    *,
    min_hz: float = 60.0,
    max_hz: float = 400.0,
    frame_ms: float = 45.0,
    hop_ms: float = 10.0,
    rms_floor: float = 0.01,
    voicing_threshold: float = 0.55,
) -> list[float]:
    """Ước lượng F0 từng frame có tiếng (normalized autocorrelation + voiced gate)."""
    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float64) / 32768.0
    if samples.size == 0:
        return []

    frame = max(int(sample_rate * frame_ms / 1000.0), 1)
    hop = max(int(sample_rate * hop_ms / 1000.0), 1)
    min_lag = max(int(sample_rate / max_hz), 2)
    max_lag = min(int(sample_rate / min_hz), frame - 2)
    w_len = frame - max_lag
    if samples.size < frame or w_len < 8 or max_lag <= min_lag:
        return []

    f0s: list[float] = []
    for start in range(0, samples.size - frame + 1, hop):
        seg = samples[start : start + frame]
        if float(np.sqrt(np.mean(seg * seg))) < rms_floor:
            continue
        seg = seg - seg.mean()
        ref = seg[:w_len]
        ref_energy = float(np.dot(ref, ref))
        if ref_energy <= 1e-12:
            continue

        num = np.correlate(seg, ref, mode="valid")
        cs = np.empty(seg.size + 1, dtype=np.float64)
        cs[0] = 0.0
        np.cumsum(seg * seg, out=cs[1:])
        cand_energy = cs[w_len:] - cs[:-w_len]
        r = num[min_lag : max_lag + 1] / np.sqrt(
            ref_energy * cand_energy[min_lag : max_lag + 1] + 1e-18
        )

        peak_r = float(np.max(r))
        if peak_r < voicing_threshold:
            continue

        # Chọn đỉnh cục bộ đầu tiên >= 90% peak_r để tránh nhảy xuống nửa tần số (2*T).
        thresh = 0.90 * peak_r
        chosen: int | None = None
        for idx in range(1, r.size - 1):
            if r[idx] >= thresh and r[idx] >= r[idx - 1] and r[idx] >= r[idx + 1]:
                chosen = idx
                break
        if chosen is None:
            chosen = int(np.argmax(r))
        lag = min_lag + chosen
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
