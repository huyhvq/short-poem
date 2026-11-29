import numpy as np
import pytest

from pipeline.f0 import estimate_f0_median


def _sine_pcm(freq: float, sample_rate: int, seconds: float = 0.5, amp: int = 12000) -> bytes:
    t = np.arange(int(sample_rate * seconds)) / sample_rate
    samples = (amp * np.sin(2 * np.pi * freq * t)).astype(np.int16)
    return samples.tobytes()


def test_sine_f0_median():
    pcm = _sine_pcm(200.0, 24000)
    f0 = estimate_f0_median(pcm, 24000)
    assert f0 is not None
    assert f0 == pytest.approx(200.0, abs=5.0)


def test_silence_returns_none():
    pcm = bytes(24000 * 2)
    assert estimate_f0_median(pcm, 24000) is None
