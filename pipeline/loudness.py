"""Đo LUFS bằng ffmpeg `ebur128` (fallback None nếu thiếu ffmpeg).

Không dùng cho unit test thuần; `score_job` gọi khi có ffmpeg.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile

from .audio import pcm_to_wav_bytes

_LUFS_RE = re.compile(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS")


def measure_lufs(pcm: bytes, sample_rate: int, channels: int = 1, sampwidth: int = 2) -> float | None:
    if not shutil.which("ffmpeg"):
        # spec §Runtime: ffmpeg/ffprobe là dependency hệ thống -> fail-fast, không degrade im lặng.
        raise RuntimeError(
            "thiếu ffmpeg/ffprobe (dependency hệ thống). Cài ffmpeg rồi chạy lại "
            "(trong Docker image đã có sẵn)."
        )
    wav = pcm_to_wav_bytes(pcm, sample_rate, channels, sampwidth)
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    try:
        tmp.write(wav)
        tmp.close()
        proc = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-nostats",
                "-i",
                tmp.name,
                "-af",
                "ebur128=peak=true",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        try:
            import os

            os.unlink(tmp.name)
        except OSError:
            pass
    matches = _LUFS_RE.findall(proc.stderr)
    return float(matches[-1]) if matches else None
