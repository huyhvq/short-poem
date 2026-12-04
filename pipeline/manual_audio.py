"""Thay audio gốc (Take / Dẫn thơ) bằng file người dùng sửa tay.

FFmpeg giải mã WAV/MP3 upload về PCM canonical (24 kHz mono 16-bit), có trần
20 MB / 120 giây. Ghi file atomic; lần sửa đầu giữ bản gốc `*.pre_edit.wav`.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

CANONICAL_SAMPLE_RATE = 24000
CANONICAL_CHANNELS = 1
CANONICAL_SAMPWIDTH = 2
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB
MAX_DURATION_S = 120.0
ALLOWED_AUDIO_EXTENSIONS = (".wav", ".mp3")

FFMPEG_DECODE_TIMEOUT_S = 180


class AudioEditError(ValueError):
    """File audio upload không giải mã được hoặc vi phạm giới hạn."""


class AudioTooLargeError(AudioEditError):
    """File audio upload vượt trần 20 MB."""


def validate_audio_upload(filename: str, data: bytes) -> None:
    """Chặn rỗng/đuôi lạ/quá cỡ trước khi gọi ffmpeg."""
    name = Path(str(filename or "")).name
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_AUDIO_EXTENSIONS:
        allowed = ", ".join(ALLOWED_AUDIO_EXTENSIONS)
        raise AudioEditError(
            f"định dạng audio không hỗ trợ ({ext or 'trống'}); chỉ nhận: {allowed}"
        )
    if not data:
        raise AudioEditError("file audio upload rỗng")
    if len(data) > MAX_UPLOAD_BYTES:
        raise AudioTooLargeError(
            f"file audio vượt quá giới hạn {MAX_UPLOAD_BYTES // (1024 * 1024)} MB"
        )


def _ffmpeg_executable(ffmpeg: str) -> str:
    executable = shutil.which(ffmpeg) or (ffmpeg if Path(ffmpeg).exists() else "")
    if not executable:
        raise AudioEditError(
            "thiếu ffmpeg (dependency hệ thống) để chuyển audio upload; cài ffmpeg rồi thử lại."
        )
    return executable


def decode_to_canonical_pcm(
    data: bytes,
    *,
    filename: str = "",
    ffmpeg: str = "ffmpeg",
) -> bytes:
    """Giải mã WAV/MP3 upload thành PCM 24 kHz mono 16-bit; từ chối file hỏng/rỗng/quá dài."""
    validate_audio_upload(filename, data)
    executable = _ffmpeg_executable(ffmpeg)
    try:
        proc = subprocess.run(
            [
                executable,
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostdin",
                "-i",
                "pipe:0",
                "-vn",
                "-f",
                "s16le",
                "-acodec",
                "pcm_s16le",
                "-ac",
                str(CANONICAL_CHANNELS),
                "-ar",
                str(CANONICAL_SAMPLE_RATE),
                "pipe:1",
            ],
            input=data,
            capture_output=True,
            timeout=FFMPEG_DECODE_TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AudioEditError("giải mã audio upload quá lâu; kiểm tra lại file.") from exc

    if proc.returncode != 0:
        tail = "\n".join(
            (proc.stderr or proc.stdout or b"").decode("utf-8", "replace").strip().splitlines()[-6:]
        )
        raise AudioEditError(
            f"không giải mã được audio upload (ffmpeg exit {proc.returncode}): {tail}"
        )

    pcm = proc.stdout
    if not pcm:
        raise AudioEditError("file audio upload không có dữ liệu âm thanh")
    # Bỏ byte lẻ cuối (nếu có) để PCM luôn là frame 16-bit trọn vẹn.
    if len(pcm) % 2:
        pcm = pcm[:-1]
    duration = len(pcm) / (CANONICAL_SAMPLE_RATE * CANONICAL_SAMPWIDTH)
    if duration > MAX_DURATION_S:
        raise AudioEditError(
            f"audio dài {duration:.1f} giây, vượt giới hạn {MAX_DURATION_S:.0f} giây."
        )
    return pcm


def atomic_write_bytes(path: Path | str, data: bytes) -> None:
    """Ghi temp file cùng thư mục rồi `os.replace` — không để lại file dở."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def backup_original(job_dir: Path | str, filename: str) -> str:
    """Giữ bản gốc lần sửa đầu tại `<stem>.pre_edit.wav`; các lần sau không ghi đè backup."""
    job_dir = Path(job_dir)
    source = job_dir / filename
    stem = Path(filename).stem
    backup_name = f"{stem}.pre_edit.wav"
    backup = job_dir / backup_name
    if source.exists() and not backup.exists():
        shutil.copy2(source, backup)
    return backup_name


def take_audio_filename(index: int) -> str:
    return f"take{int(index) + 1}.wav"


def intro_audio_filename() -> str:
    return "intro.wav"
