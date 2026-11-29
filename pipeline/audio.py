"""Helpers WAV <-> PCM canonical (24 kHz mono 16-bit).

Không dùng `audioop` (đã bị xoá trong Python 3.13+). Gemini trả WAV có RIFF header;
canonical nội bộ là raw PCM (bỏ header). WAV/MP3 chỉ là export (ADR-0001).
"""
from __future__ import annotations

import io
import wave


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
