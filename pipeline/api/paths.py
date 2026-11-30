"""Resolve đường dẫn Job/file an toàn cho HTTP layer (chặn path traversal)."""
from __future__ import annotations

from pathlib import Path


def resolve_job_dir(
    jobs_root: Path | str, job_id: str, *, require_manifest: bool = True
) -> Path:
    if (
        not job_id
        or job_id in (".", "..")
        or "/" in job_id
        or "\\" in job_id
        or ".." in job_id
    ):
        raise ValueError("job_id không hợp lệ")
    job_dir = Path(jobs_root) / job_id
    if require_manifest and not (job_dir / "manifest.json").exists():
        raise FileNotFoundError(f"không có Job {job_id!r}")
    return job_dir


def resolve_job_file(jobs_root: Path | str, job_id: str, filename: str) -> Path:
    if (
        not filename
        or filename in (".", "..")
        or "/" in filename
        or "\\" in filename
        or ".." in filename
        or Path(filename).is_absolute()
    ):
        raise ValueError("filename không hợp lệ")
    job_dir = resolve_job_dir(jobs_root, job_id)
    target = (job_dir / filename).resolve()
    if target.parent != job_dir.resolve():
        raise ValueError("filename không hợp lệ")
    if not target.is_file():
        raise FileNotFoundError(f"không có file {filename!r}")
    return target
