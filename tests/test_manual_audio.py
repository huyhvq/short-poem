"""Thay audio gốc (Take / Dẫn thơ) — decode canonical, backup và chấm lại (ticket #13)."""
from __future__ import annotations

import io
import math
import shutil
import struct
import wave
from pathlib import Path

import pytest

from pipeline.audio import wav_duration_s
from pipeline.manual_audio import (
    AudioEditError,
    AudioTooLargeError,
    MAX_DURATION_S,
    MAX_UPLOAD_BYTES,
    atomic_write_bytes,
    backup_original,
    decode_to_canonical_pcm,
    validate_audio_upload,
)

requires_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="cần ffmpeg")


def _sine_wav(
    *,
    freq_hz: float = 440.0,
    duration_s: float = 1.0,
    sample_rate: int = 48000,
    channels: int = 2,
) -> bytes:
    frames = int(sample_rate * duration_s)
    amp = 0.2 * 32767
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        samples = []
        for i in range(frames):
            value = int(amp * math.sin(2.0 * math.pi * freq_hz * i / sample_rate))
            samples.extend([value] * channels)
        w.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


def _silent_wav(*, duration_s: float, sample_rate: int = 8000, channels: int = 1) -> bytes:
    frames = int(sample_rate * duration_s)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(b"\x00" * (frames * channels * 2))
    return buf.getvalue()


# ---------------------------------------------------------------- validation


def test_validate_accepts_wav_and_mp3_only_and_rejects_empty():
    validate_audio_upload("take1.wav", b"RIFF")
    validate_audio_upload("take1.mp3", b"ID3")

    with pytest.raises(AudioEditError):
        validate_audio_upload("take1.m4a", b"data")
    with pytest.raises(AudioEditError):
        validate_audio_upload("take1.wav", b"")
    with pytest.raises(AudioEditError):
        validate_audio_upload("", b"data")


def test_validate_rejects_upload_over_byte_cap():
    with pytest.raises(AudioTooLargeError):
        validate_audio_upload("take1.wav", b"x" * (MAX_UPLOAD_BYTES + 1))


# ---------------------------------------------------------------- decode


@requires_ffmpeg
def test_decode_converts_stereo_48k_wav_to_canonical_mono_24k():
    pcm = decode_to_canonical_pcm(_sine_wav(duration_s=1.0), filename="edit.wav")

    # Mono 16-bit at 24 kHz: 2 bytes per frame.
    duration = wav_duration_s(pcm, 24000, 1, 2)
    assert duration == pytest.approx(1.0, abs=0.02)
    assert len(pcm) % 2 == 0


@requires_ffmpeg
def test_decode_accepts_mp3(tmp_path):
    wav_path = tmp_path / "source.wav"
    mp3_path = tmp_path / "source.mp3"
    wav_path.write_bytes(_sine_wav(duration_s=0.5))
    proc = shutil.which("ffmpeg")
    import subprocess

    subprocess.run(
        [proc, "-hide_banner", "-loglevel", "error", "-y", "-i", str(wav_path), str(mp3_path)],
        check=True,
    )

    pcm = decode_to_canonical_pcm(mp3_path.read_bytes(), filename="edit.mp3")
    assert wav_duration_s(pcm, 24000, 1, 2) == pytest.approx(0.5, abs=0.05)


@requires_ffmpeg
def test_decode_rejects_corrupt_input():
    with pytest.raises(AudioEditError):
        decode_to_canonical_pcm(b"not audio at all", filename="broken.wav")


@requires_ffmpeg
def test_decode_rejects_audio_longer_than_cap():
    long_wav = _silent_wav(duration_s=MAX_DURATION_S + 5.0)
    with pytest.raises(AudioEditError):
        decode_to_canonical_pcm(long_wav, filename="long.wav")


# ---------------------------------------------------------------- write & backup


def test_atomic_write_bytes_replaces_target(tmp_path):
    target = tmp_path / "take1.wav"
    target.write_bytes(b"old")
    atomic_write_bytes(target, b"new")
    assert target.read_bytes() == b"new"
    assert not list(tmp_path.glob(".take1.wav.*"))


def test_backup_original_only_keeps_the_first_copy(tmp_path):
    original = tmp_path / "take1.wav"
    original.write_bytes(b"first-audio")

    backup_name = backup_original(tmp_path, "take1.wav")
    assert backup_name == "take1.pre_edit.wav"
    assert (tmp_path / backup_name).read_bytes() == b"first-audio"

    original.write_bytes(b"second-audio")
    again = backup_original(tmp_path, "take1.wav")
    assert again == "take1.pre_edit.wav"
    assert (tmp_path / backup_name).read_bytes() == b"first-audio"
