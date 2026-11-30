"""Job store — manifest v2, atomic write và lock theo từng Job.

Manifest là source of truth của **Job**. Mọi stage (render, score, ...) đọc/ghi qua
`JobStore` để không ghi đè field của nhau và không để lại manifest nửa vời.
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

try:  # POSIX (Linux/Docker); fallback chỉ dùng thread lock nếu thiếu fcntl.
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None

MANIFEST_NAME = "manifest.json"
COST_LOG_NAME = "cost_log.jsonl"
LOCK_NAME = ".manifest.lock"
SCHEMA_VERSION = 2

STAGES = ("normalize", "intro", "takes", "score", "mix")
JOB_STATES = ("queued", "running", "partial", "done", "failed")
STAGE_STATUSES = ("pending", "running", "done", "failed", "skipped")
SELECTED_MODES = ("auto", "override", "best_effort")


class ManifestError(RuntimeError):
    """Manifest thiếu/hỏng — thông báo kèm đường dẫn để người dùng sửa."""


def utc_now() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def new_stage(status: str = "pending", **extra: Any) -> dict[str, Any]:
    stage = {
        "status": status,
        "started": None,
        "finished": None,
        "error": None,
    }
    stage.update(extra)
    return stage


def default_stages() -> dict[str, dict[str, Any]]:
    return {
        name: new_stage("skipped" if name == "intro" else "pending")
        for name in STAGES
    }


def empty_cost() -> dict[str, float]:
    return cost_breakdown()


def cost_breakdown(
    *,
    tts: float = 0.0,
    asr: float = 0.0,
    text: float = 0.0,
    attempt_tts: float = 0.0,
    attempt_asr: float = 0.0,
    attempt_text: float = 0.0,
) -> dict[str, float]:
    """Một nguồn duy nhất cho shape cost và alias `cost_usd`/`attempt_cost_usd`."""
    total = float(tts) + float(asr) + float(text)
    attempt_total = float(attempt_tts) + float(attempt_asr) + float(attempt_text)
    return {
        "tts": float(tts),
        "asr": float(asr),
        "text": float(text),
        "total": total,
        "attempt_tts": float(attempt_tts),
        "attempt_asr": float(attempt_asr),
        "attempt_text": float(attempt_text),
        "cost_usd": total,
        "attempt_cost_usd": attempt_total,
    }


def new_manifest(
    job_id: str,
    *,
    title: str = "",
    author: str = "",
    created_at: str | None = None,
    **fields: Any,
) -> dict[str, Any]:
    now = created_at or utc_now()
    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "job_id": job_id,
        "created_at": now,
        "updated_at": now,
        "state": "queued",
        "title": title,
        "author": author,
        "stages": default_stages(),
        "takes": [],
        "cost": empty_cost(),
        "cost_log": COST_LOG_NAME,
        "errors": [],
        "selected_take": None,
        "selected_mode": None,
        "selected_reason": "",
        "intro": {
            "enabled": False,
            "text": "",
            "audio": None,
            "cost": 0.0,
            "cost_usd": 0.0,
        },
        "final": None,
    }
    manifest.update(fields)
    return manifest


def mtime_iso(path: Path) -> str | None:
    try:
        return (
            datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
    except OSError:
        return None


def _normalize_stage(raw: Any) -> dict[str, Any]:
    stage = dict(raw) if isinstance(raw, dict) else {}
    if isinstance(raw, str):
        stage["status"] = raw
    # Manifest v2 cũ (trước khi chốt tên key) dùng started_at/finished_at.
    if "started" not in stage and "started_at" in stage:
        stage["started"] = stage.pop("started_at")
    if "finished" not in stage and "finished_at" in stage:
        stage["finished"] = stage.pop("finished_at")
    status = stage.get("status")
    if status not in STAGE_STATUSES:
        status = "pending"
    stage["status"] = status
    stage.setdefault("started", None)
    stage.setdefault("finished", None)
    error = stage.get("error")
    stage["error"] = str(error) if error else None
    return stage


def _as_float(value: Any, fallback: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(fallback)


def _normalize_take(
    raw: Any,
    index: int,
    *,
    defaults: dict[str, Any],
) -> dict[str, Any]:
    take = dict(raw) if isinstance(raw, dict) else {}
    try:
        take_index = int(take.get("index", index))
    except (TypeError, ValueError):
        take_index = index
    take["index"] = take_index
    take["take_id"] = str(take.get("take_id") or "")
    take["audio"] = str(take.get("audio") or f"take{take_index + 1}.wav")
    if "duration_s" not in take:
        take["duration_s"] = float(take.get("duration") or 0.0)

    raw_provider = take.get("provider")
    if isinstance(raw_provider, dict):
        provider = dict(raw_provider)
    elif isinstance(raw_provider, str):
        provider = {"name": raw_provider}
    else:
        provider = {}
    provider.setdefault("name", defaults.get("provider") or "")
    provider.setdefault("model", defaults.get("model") or "")
    provider.setdefault("voice", defaults.get("voice") or "")
    provider.setdefault("style", defaults.get("style"))
    provider["request_id"] = provider.get("request_id") or take.get("request_id") or ""
    provider["cached"] = bool(provider.get("cached", take.get("cached", False)))
    take["provider"] = provider

    take.setdefault("cached", provider["cached"])
    take.setdefault("request_id", provider["request_id"])
    take.setdefault("attempts", [])
    transcript = take.get("transcript")
    if not isinstance(transcript, dict):
        transcript = None
        take["transcript"] = None
    take.setdefault("score", None)
    take.setdefault("cost_usd", 0.0)
    take.setdefault("attempt_cost_usd", take.get("cost_usd", 0.0))

    # ASR trên Take: transcript đi kèm status/cost để UI và lần chấm sau không phải suy đoán.
    # Take chưa chấm (chưa gọi ASR) không được gắn "unscored" oan.
    status = take.get("asr_status")
    if status not in ("ok", "unscored", "error"):
        status = "ok" if transcript else None
        score = take.get("score")
        if (
            status is None
            and isinstance(score, dict)
            and score.get("unscored")
        ):
            status = "unscored"
    if status is None:
        take.pop("asr_status", None)
    else:
        take["asr_status"] = status

    transcript_cost = (transcript or {}).get("cost")
    transcript_usd = (
        _as_float(transcript_cost.get("usd"), 0.0)
        if isinstance(transcript_cost, dict)
        else 0.0
    )
    take["asr_cost_usd"] = _as_float(
        take.get("asr_cost_usd", transcript_usd), transcript_usd
    )
    take["asr_attempt_cost_usd"] = _as_float(
        take.get("asr_attempt_cost_usd", 0.0), 0.0
    )

    take["selected"] = bool(take.get("selected", False))
    return take


def _normalize_cost(
    raw: Any,
    *,
    manifest: dict[str, Any],
    takes: list[dict[str, Any]],
) -> dict[str, float]:
    cost = dict(raw) if isinstance(raw, dict) else {}

    def pick(name: str, fallback: float) -> float:
        return _as_float(cost.get(name, fallback), fallback)

    tts_fallback = manifest.get("cost_usd")
    if tts_fallback is None:
        tts_fallback = sum(float(t.get("cost_usd") or 0.0) for t in takes)
    attempt_tts_fallback = sum(float(t.get("attempt_cost_usd") or 0.0) for t in takes)

    tts = pick("tts", float(tts_fallback or 0.0))
    asr = pick("asr", float(manifest.get("asr_cost_usd") or 0.0))
    text = pick("text", 0.0)
    attempt_tts = pick("attempt_tts", attempt_tts_fallback)
    attempt_asr = pick("attempt_asr", float(manifest.get("asr_attempt_cost_usd") or 0.0))
    attempt_text = pick("attempt_text", 0.0)
    total = pick("total", tts + asr + text)
    attempt_total = pick(
        "attempt_cost_usd", attempt_tts + attempt_asr + attempt_text
    )
    return {
        "tts": tts,
        "asr": asr,
        "text": text,
        "total": total,
        "attempt_tts": attempt_tts,
        "attempt_asr": attempt_asr,
        "attempt_text": attempt_text,
        "cost_usd": total,
        "attempt_cost_usd": attempt_total,
    }


def _normalize_errors(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    errors: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, str):
            errors.append({"stage": "", "message": item})
        elif isinstance(item, dict):
            error = dict(item)
            error.setdefault("stage", "")
            error["message"] = str(
                error.get("message") or error.get("error") or ""
            )
            errors.append(error)
    return errors


def infer_state(manifest: dict[str, Any]) -> str:
    """State suy ra từ stages/takes; dùng chung cho mọi stage sau render.

    Dẫn thơ lỗi -> Job `failed` dù đã có **Take** (spec §Failure/retry); các stage
    khác lỗi mà còn **Take** -> `partial`.
    """
    failed = [
        name
        for name, stage in manifest["stages"].items()
        if stage.get("status") == "failed"
    ]
    if failed:
        if "intro" in failed or not manifest["takes"]:
            return "failed"
        return "partial"
    if any(stage.get("status") == "running" for stage in manifest["stages"].values()):
        return "running"
    return "done" if manifest["takes"] else "queued"


def normalize_manifest(raw: Any, *, job_dir: Path | str) -> dict[str, Any]:
    """Trả manifest v2 đầy đủ từ manifest cũ/thiếu field, giữ field lạ."""
    if not isinstance(raw, dict):
        raise ManifestError(f"{MANIFEST_NAME} phải là object JSON: {job_dir}")
    job_dir = Path(job_dir)
    manifest = dict(raw)
    manifest["schema_version"] = SCHEMA_VERSION
    manifest["job_id"] = str(manifest.get("job_id") or job_dir.name)

    fallback_created = mtime_iso(job_dir / MANIFEST_NAME) or utc_now()
    created = str(manifest.get("created_at") or fallback_created)
    manifest["created_at"] = created
    manifest["updated_at"] = str(manifest.get("updated_at") or created)

    raw_stages = manifest.get("stages")
    stages = dict(raw_stages) if isinstance(raw_stages, dict) else {}
    manifest["stages"] = {
        name: _normalize_stage(stages.get(name)) for name in STAGES
    }

    raw_takes = manifest.get("takes")
    takes_raw = raw_takes if isinstance(raw_takes, list) else []
    defaults = {
        "provider": manifest.get("provider", ""),
        "model": manifest.get("model", ""),
        "voice": manifest.get("voice", ""),
        "style": manifest.get("style"),
    }
    manifest["takes"] = [
        _normalize_take(take, index, defaults=defaults)
        for index, take in enumerate(takes_raw)
    ]

    manifest["cost"] = _normalize_cost(
        manifest.get("cost"), manifest=manifest, takes=manifest["takes"]
    )
    # Giữ field top-level cũ cho CLI/test/backward compatibility.
    manifest["cost_usd"] = manifest["cost"]["cost_usd"]
    manifest["attempt_cost_usd"] = manifest["cost"]["attempt_cost_usd"]

    selected = manifest.get("selected_take")
    if selected is not None:
        try:
            selected = int(selected)
        except (TypeError, ValueError):
            selected = None
    manifest["selected_take"] = selected
    mode = manifest.get("selected_mode")
    if mode not in SELECTED_MODES:
        mode = "auto" if selected is not None else None
    manifest["selected_mode"] = mode
    reason = manifest.get("selected_reason")
    manifest["selected_reason"] = reason if isinstance(reason, str) else ""
    for take in manifest["takes"]:
        take["selected"] = selected is not None and take["index"] == selected

    raw_intro = manifest.get("intro")
    intro = dict(raw_intro) if isinstance(raw_intro, dict) else {}
    intro.setdefault("enabled", bool(manifest.get("intro_enabled", False)))
    intro.setdefault("text", manifest.get("intro_text", "") or "")
    intro.setdefault("audio", manifest.get("intro_audio"))
    if "cost_usd" not in intro and "cost" in intro:
        intro["cost_usd"] = intro["cost"]
    intro.setdefault("cost_usd", float(manifest.get("intro_cost_usd") or 0.0))
    intro.setdefault("cost", intro["cost_usd"])
    manifest["intro"] = intro

    raw_final = manifest.get("final")
    if isinstance(raw_final, dict):
        final = dict(raw_final)
        final.setdefault("wav", None)
        final.setdefault("mp3", None)
        final.setdefault("preset", None)
        manifest["final"] = final
    else:
        manifest["final"] = None

    manifest["cost_log"] = str(manifest.get("cost_log") or COST_LOG_NAME)
    manifest["errors"] = _normalize_errors(manifest.get("errors"))
    if manifest.get("state") not in JOB_STATES:
        manifest["state"] = infer_state(manifest)
    return manifest


def atomic_write_text(path: Path | str, text: str) -> None:
    """Ghi temp file cùng thư mục rồi `os.replace` — reader không thấy file dở."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def atomic_write_json(path: Path | str, data: Any) -> None:
    atomic_write_text(
        path, json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    )


_THREAD_LOCKS: dict[str, threading.Lock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()


def _thread_lock(key: str) -> threading.Lock:
    with _THREAD_LOCKS_GUARD:
        return _THREAD_LOCKS.setdefault(key, threading.Lock())


@contextmanager
def _file_lock(path: Path):
    if fcntl is None:  # pragma: no cover - Windows
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class JobStore:
    """Đọc/ghi manifest của một Job; mọi write đều atomic và có lock theo job."""

    def __init__(self, job_dir: Path | str):
        self.job_dir = Path(job_dir)
        self.manifest_path = self.job_dir / MANIFEST_NAME
        self.cost_log_path = self.job_dir / COST_LOG_NAME
        self._async_lock: asyncio.Lock | None = None

    @property
    def exists(self) -> bool:
        return self.manifest_path.exists()

    @contextmanager
    def _locked(self):
        self.job_dir.mkdir(parents=True, exist_ok=True)
        key = str(self.job_dir.resolve())
        with _thread_lock(key):
            with _file_lock(self.job_dir / LOCK_NAME):
                yield

    def read(self) -> dict[str, Any]:
        if not self.manifest_path.exists():
            raise ManifestError(f"không tìm thấy {MANIFEST_NAME}: {self.manifest_path}")
        try:
            raw = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ManifestError(
                f"{MANIFEST_NAME} không phải JSON hợp lệ: {self.manifest_path}: {exc}"
            ) from exc
        except OSError as exc:
            raise ManifestError(
                f"không đọc được {MANIFEST_NAME}: {self.manifest_path}: {exc}"
            ) from exc
        try:
            return normalize_manifest(raw, job_dir=self.job_dir)
        except ManifestError:
            raise
        except Exception as exc:  # noqa: BLE001 - bọc lỗi normalize thành lỗi rõ ràng
            raise ManifestError(
                f"{MANIFEST_NAME} thiếu field không đọc được: {self.manifest_path}: {exc}"
            ) from exc

    def _write_unlocked(self, manifest: dict[str, Any]) -> dict[str, Any]:
        manifest = normalize_manifest(manifest, job_dir=self.job_dir)
        manifest["updated_at"] = utc_now()
        atomic_write_json(self.manifest_path, manifest)
        return manifest

    def create(self, **fields: Any) -> dict[str, Any]:
        job_id = str(fields.pop("job_id", self.job_dir.name))
        manifest = new_manifest(job_id, **fields)
        with self._locked():
            return self._write_unlocked(manifest)

    def write(self, manifest: dict[str, Any]) -> dict[str, Any]:
        with self._locked():
            return self._write_unlocked(manifest)

    def update(
        self, mutate: Callable[[dict[str, Any]], dict[str, Any] | None]
    ) -> dict[str, Any]:
        """Đọc → mutate → ghi trong cùng lock; không stage nào ghi đè field khác."""
        with self._locked():
            manifest = self.read()
            result = mutate(manifest)
            if isinstance(result, dict):
                manifest = result
            return self._write_unlocked(manifest)

    async def aupdate(
        self, mutate: Callable[[dict[str, Any]], dict[str, Any] | None]
    ) -> dict[str, Any]:
        if self._async_lock is None:
            self._async_lock = asyncio.Lock()
        async with self._async_lock:
            return await asyncio.to_thread(self.update, mutate)

    def append_cost_log(self, entries: list[Any]) -> None:
        if not entries:
            return
        lines = []
        for entry in entries:
            data = entry.as_dict() if hasattr(entry, "as_dict") else entry
            lines.append(json.dumps(data, ensure_ascii=False) + "\n")
        with self._locked():
            with self.cost_log_path.open("a", encoding="utf-8") as handle:
                handle.writelines(lines)
                handle.flush()
                os.fsync(handle.fileno())

    def write_json(self, name: str, data: Any) -> None:
        with self._locked():
            atomic_write_json(self.job_dir / name, data)

    def write_text(self, name: str, text: str) -> None:
        with self._locked():
            atomic_write_text(self.job_dir / name, text)


def stage_running(manifest: dict[str, Any], name: str) -> None:
    stages = manifest.setdefault("stages", {})
    stages[name] = new_stage("running", started=utc_now())


def make_error_entry(
    stage: str,
    error: Any,
    *,
    error_type: str = "",
    take_index: int | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "stage": stage,
        "message": str(error),
        "type": error_type or type(error).__name__,
    }
    if take_index is not None:
        entry["take_index"] = take_index
    return entry


def record_error(
    manifest: dict[str, Any],
    stage: str,
    error: Any,
    *,
    error_type: str = "",
    take_index: int | None = None,
) -> dict[str, Any]:
    entry = make_error_entry(
        stage, error, error_type=error_type, take_index=take_index
    )
    manifest.setdefault("errors", []).append(entry)
    return entry


def stage_finished(
    manifest: dict[str, Any],
    name: str,
    *,
    error: str | None = None,
    status: str | None = None,
) -> None:
    stages = manifest.setdefault("stages", {})
    stage = dict(stages.get(name) or new_stage())
    stage["status"] = status or ("failed" if error else "done")
    if not stage.get("started"):
        stage["started"] = utc_now()
    stage["finished"] = utc_now()
    stage["error"] = str(error) if error else None
    stages[name] = stage
