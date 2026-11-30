"""CLI recent — liệt kê Job gần đây từ `jobs/*/manifest.json`.

Manifest cũ/thiếu field được chuẩn hoá qua JobStore; manifest hỏng hiện một dòng
`invalid` kèm lỗi rõ thay vì làm sập cả danh sách.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from .jobstore import JobStore, ManifestError, mtime_iso


@dataclass
class RecentJob:
    job_id: str
    state: str
    title: str
    cost_usd: float
    created_at: str
    job_dir: Path
    error: str = ""

    def as_json(self) -> dict:
        data = asdict(self)
        data["job_dir"] = str(self.job_dir)
        return data


def load_recent(jobs_root: Path | str = "jobs", *, limit: int | None = None) -> list[RecentJob]:
    jobs_root = Path(jobs_root)
    if not jobs_root.exists():
        return []
    entries: list[RecentJob] = []
    for manifest_path in jobs_root.glob("*/manifest.json"):
        job_dir = manifest_path.parent
        try:
            manifest = JobStore(job_dir).read()
        except ManifestError as exc:
            entries.append(
                RecentJob(
                    job_id=job_dir.name,
                    state="failed",
                    title="",
                    cost_usd=0.0,
                    created_at=mtime_iso(manifest_path) or "",
                    job_dir=job_dir,
                    error=str(exc),
                )
            )
            continue
        entries.append(
            RecentJob(
                job_id=manifest["job_id"],
                state=manifest["state"],
                title=manifest.get("title") or "",
                cost_usd=float(manifest["cost"]["total"]),
                created_at=manifest["created_at"],
                job_dir=job_dir,
            )
        )
    entries.sort(key=lambda entry: entry.created_at, reverse=True)
    if limit is not None:
        entries = entries[: max(0, limit)]
    return entries


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="short-poem-recent",
        description="Liệt kê Render gần đây từ manifest của các Job.",
    )
    parser.add_argument("--jobs", default="jobs", help="thư mục chứa các job-*")
    parser.add_argument("--limit", type=int, default=None, help="số job tối đa")
    parser.add_argument("--json", action="store_true", help="in JSON thay vì bảng")
    args = parser.parse_args(argv)

    entries = load_recent(args.jobs, limit=args.limit)
    if args.json:
        print(json.dumps([entry.as_json() for entry in entries], ensure_ascii=False, indent=2))
        return 0
    if not entries:
        print(f"chưa có Job nào trong {Path(args.jobs)}")
        return 0

    print(f"{'job_id':<24} {'state':<9} {'cost_usd':>10}  {'created_at':<24} title")
    for entry in entries:
        title = entry.title or ("(manifest lỗi)" if entry.error else "")
        print(
            f"{entry.job_id:<24} {entry.state:<9} {entry.cost_usd:>10.6f}  "
            f"{entry.created_at:<24} {title}"
        )
        if entry.error:
            print(f"  ! {entry.error}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
