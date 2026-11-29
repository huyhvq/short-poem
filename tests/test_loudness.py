import shutil

import numpy as np
import pytest

from pipeline.loudness import measure_lufs

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="cần ffmpeg")


def test_measure_lufs_returns_float():
    sample_rate = 24000
    t = np.arange(sample_rate) / sample_rate
    pcm = (0.3 * 32767 * np.sin(2 * np.pi * 1000 * t)).astype(np.int16).tobytes()
    lufs = measure_lufs(pcm, sample_rate)
    assert isinstance(lufs, float)
    assert -50.0 < lufs < 0.0
