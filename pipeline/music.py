"""Quản lý kho nhạc nền (`music/`) và phân giải đường dẫn nhạc an toàn cho API.

Mọi file nhạc người dùng chọn/upload phải nằm gọn trong thư mục `music_dir` với
đuôi audio chuẩn FFmpeg; file nhạc mặc định cấu hình của server được bảo vệ
khỏi thao tác xoá.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from urllib.parse import quote

ALLOWED_MUSIC_EXTENSIONS = (".mp3", ".m4a", ".wav", ".flac", ".ogg")
MAX_MUSIC_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB

MUSIC_MEDIA_TYPES = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
}


class MusicPathError(ValueError):
    """Đường dẫn hoặc tên file nhạc nền không hợp lệ."""


class MusicConflictError(RuntimeError):
    """Thao tác bị từ chối vì đụng file mặc định đang bảo vệ."""


def _is_default_track(path: Path, default_music: str | Path, music_dir: Path) -> bool:
    default_p = Path(default_music)
    try:
        if path.resolve() == default_p.resolve():
            return True
    except OSError:
        pass
    # Trường hợp `default_music` dạng tương đối như "music/default.m4a"
    try:
        rel_default = str(default_p).replace("\\", "/")
        if rel_default == f"{music_dir.name}/{path.name}" or rel_default == path.name:
            return True
    except OSError:
        pass
    return False


def _validate_single_filename(filename: str) -> str:
    if (
        not filename
        or "\x00" in filename
        or filename in (".", "..")
        or "/" in filename
        or "\\" in filename
        or ".." in filename
        or Path(filename).is_absolute()
    ):
        raise MusicPathError(f"tên file nhạc không hợp lệ: {filename!r}")
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_MUSIC_EXTENSIONS:
        allowed = ", ".join(ALLOWED_MUSIC_EXTENSIONS)
        raise MusicPathError(f"định dạng nhạc không hỗ trợ ({ext}); chỉ nhận: {allowed}")
    return filename


def sanitize_music_filename(filename: str) -> str:
    """Chuẩn hoá tên file upload thành basename an toàn và giữ nguyên đuôi hợp lệ."""
    if not filename or "\x00" in filename:
        raise MusicPathError("tên file upload không hợp lệ")
    raw_name = Path(filename.replace("\\", "/")).name.strip()
    if not raw_name or raw_name in (".", ".."):
        raise MusicPathError("tên file upload không hợp lệ")
    ext = Path(raw_name).suffix.lower()
    if ext not in ALLOWED_MUSIC_EXTENSIONS:
        allowed = ", ".join(ALLOWED_MUSIC_EXTENSIONS)
        raise MusicPathError(f"định dạng nhạc không hỗ trợ ({ext or 'trống'}); chỉ nhận: {allowed}")

    stem = Path(raw_name).stem
    ascii_stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    safe_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", ascii_stem).strip("._-")
    if not safe_stem:
        safe_stem = "track"
    return f"{safe_stem}{ext}"


def unique_music_path(music_dir: Path, filename: str) -> Path:
    """Tạo đường dẫn upload duy nhất trong `music_dir` (không ghi đè file trùng tên)."""
    music_dir = Path(music_dir)
    music_dir.mkdir(parents=True, exist_ok=True)
    safe_name = sanitize_music_filename(filename)
    stem = Path(safe_name).stem
    ext = Path(safe_name).suffix.lower()
    candidate = music_dir / safe_name
    index = 2
    while candidate.exists():
        candidate = music_dir / f"{stem}_{index}{ext}"
        index += 1
    return candidate


def resolve_music_file(music_dir: Path, filename: str) -> Path:
    """Resolve 1 file nhạc tồn tại bên trong `music_dir` (chặn path traversal)."""
    music_dir = Path(music_dir)
    clean_name = _validate_single_filename(filename)
    root = music_dir.resolve()
    target = (music_dir / clean_name).resolve()
    if target.parent != root:
        raise MusicPathError(f"đường dẫn nhạc vượt phạm vi thư mục: {filename!r}")
    if not target.is_file():
        raise FileNotFoundError(f"không tìm thấy file nhạc: {clean_name!r}")
    return target


def list_music_tracks(
    music_dir: Path | str, *, default_music: str | Path = "music/default.m4a"
) -> list[dict]:
    """Liệt kê các file nhạc nền trong `music_dir` (mặc định lên đầu)."""
    music_dir = Path(music_dir)
    if not music_dir.exists() or not music_dir.is_dir():
        return []
    tracks: list[dict] = []
    for item in music_dir.iterdir():
        if not item.is_file() or item.name.startswith("."):
            continue
        if item.suffix.lower() not in ALLOWED_MUSIC_EXTENSIONS:
            continue
        is_default = _is_default_track(item, default_music, music_dir)
        tracks.append(
            {
                "name": item.name,
                "path": f"music/{item.name}",
                "size_bytes": item.stat().st_size,
                "url": f"/api/music/{quote(item.name)}",
                "is_default": is_default,
            }
        )
    tracks.sort(key=lambda t: (0 if t["is_default"] else 1, t["name"].casefold()))
    return tracks


def normalize_music_choice(
    raw_music: str | None,
    *,
    music_dir: Path | str,
    default_music: str | Path,
) -> tuple[str, str]:
    """Validate và trả `(manifest_value, disk_path)` cho lựa chọn nhạc từ HTTP API.

    Nếu `raw_music` là `None`/rỗng thì dùng `default_music`. Ngược lại bắt buộc phải
    trỏ tới file hợp lệ bên trong `music_dir` (trừ khi khớp chính xác `default_music`
    của cấu hình server).
    """
    music_dir = Path(music_dir)
    default_str = str(default_music)
    if raw_music is None or not str(raw_music).strip():
        resolved = resolve_disk_music_path(
            default_str, music_dir=music_dir, fallback=default_str
        )
        return default_str, resolved

    candidate = str(raw_music).strip()
    if candidate == default_str and "\x00" not in candidate and ".." not in candidate:
        resolved = resolve_disk_music_path(
            candidate, music_dir=music_dir, fallback=default_str
        )
        return candidate, resolved

    cleaned = candidate.replace("\\", "/")
    if cleaned.startswith("music/"):
        cleaned = cleaned[len("music/") :]
    elif cleaned.startswith(f"{music_dir.name}/"):
        cleaned = cleaned[len(music_dir.name) + 1 :]

    target = resolve_music_file(music_dir, cleaned)
    return f"music/{target.name}", str(target)


def resolve_disk_music_path(
    stored_music: str | None,
    *,
    music_dir: Path | str,
    fallback: str | Path,
) -> str:
    """Đổi đường dẫn lưu trong manifest (như `music/rain.mp3`) thành đường dẫn thật trên đĩa."""
    music_dir = Path(music_dir)
    raw = str(stored_music or fallback).strip()
    if not raw:
        return str(fallback)
    raw_path = Path(raw)
    if raw_path.exists():
        return str(raw_path)
    # Nếu manifest lưu "music/foo.mp3" còn server chạy với `music_dir` riêng (test/custom):
    normalized = raw.replace("\\", "/")
    if normalized.startswith("music/"):
        candidate = music_dir / normalized[len("music/") :]
        if candidate.exists():
            return str(candidate)
    if "/" not in normalized and "\\" not in normalized and ".." not in normalized:
        candidate = music_dir / normalized
        if candidate.exists():
            return str(candidate)
    return raw


def delete_music_track(
    music_dir: Path | str, filename: str, *, default_music: str | Path
) -> str:
    """Xoá file nhạc phụ trong `music_dir`; chặn xoá file nhạc mặc định."""
    music_dir = Path(music_dir)
    target = resolve_music_file(music_dir, filename)
    if _is_default_track(target, default_music, music_dir):
        raise MusicConflictError(f"không thể xoá nhạc nền mặc định: {target.name}")
    target.unlink()
    return target.name
