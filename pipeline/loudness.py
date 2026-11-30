"""Đo LUFS/true peak bằng ffmpeg `ebur128` (fallback None nếu thiếu ffmpeg).

Không dùng cho unit test thuần; `score_job` và `mix` gọi khi có ffmpeg.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass

from .audio import pcm_to_wav_bytes

_LUFS_RE = re.compile(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS")
_TRUE_PEAK_RE = re.compile(
    r"True peak:\s*Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", re.DOTALL
)


@dataclass(frozen=True)
class LoudnessMeasurement:
    integrated_lufs: float | None
    true_peak_db: float | None


def _ebur128_stderr(
    pcm: bytes, sample_rate: int, channels: int, sampwidth: int
) -> str:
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
    return proc.stderr


def measure_ebur128(
    pcm: bytes,
    sample_rate: int,
    channels: int = 1,
    sampwidth: int = 2,
) -> LoudnessMeasurement:
    """Đo integrated loudness + true peak của PCM (None nếu không đo được)."""
    stderr = _ebur128_stderr(pcm, sample_rate, channels, sampwidth)
    matches = _LUFS_RE.findall(stderr)
    peak = _TRUE_PEAK_RE.search(stderr)
    return LoudnessMeasurement(
        integrated_lufs=float(matches[-1]) if matches else None,
        true_peak_db=float(peak.group(1)) if peak else None,
    )


def measure_lufs(
    pcm: bytes, sample_rate: int, channels: int = 1, sampwidth: int = 2
) -> float | None:
    return measure_ebur128(pcm, sample_rate, channels, sampwidth).integrated_lufs
