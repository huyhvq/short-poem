"""Lưu trữ hội thoại Gemini Chat (draft sessions và lịch sử theo từng Job).

- Draft session (chưa tạo Job): `jobs/_chat_sessions/<session_id>.json`
- Job chat (đã gắn với Job): `jobs/<job_id>/chat.json`

Mọi thao tác đọc/ghi đều dùng lock theo từng file đích và ghi atomic
(`tempfile.mkstemp` cùng thư mục + `os.replace`) giống `JobStore`.
"""
from __future__ import annotations

import copy
import json
import re
import secrets
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .api.paths import resolve_job_dir
from .jobstore import atomic_write_json, utc_now

SCHEMA_VERSION = 1
CHAT_SESSIONS_DIR = "_chat_sessions"
JOB_CHAT_FILENAME = "chat.json"
CONFIRMATION_STATUSES = frozenset({"pending", "executed", "dismissed"})
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}\Z")

_TARGET_LOCKS: dict[str, threading.Lock] = {}
_TARGET_LOCKS_GUARD = threading.Lock()


class ChatStoreError(RuntimeError):
    """File chat hỏng hoặc không đúng định dạng JSON."""


def validate_session_id(session_id: str) -> str:
    """Kiểm tra `session_id` khớp `^[A-Za-z0-9_-]{4,64}$`, chặn path traversal."""
    if not isinstance(session_id, str) or not _SESSION_ID_RE.match(session_id):
        raise ValueError("session_id không hợp lệ")
    return session_id


def new_session_id() -> str:
    """Sinh mã draft session ngẫu nhiên an toàn."""
    return f"chat-{secrets.token_hex(6)}"


def resolve_session_path(jobs_root: Path | str, session_id: str) -> Path:
    """Trả đường dẫn `jobs_root/_chat_sessions/<session_id>.json` sau khi validate."""
    sid = validate_session_id(session_id)
    return Path(jobs_root) / CHAT_SESSIONS_DIR / f"{sid}.json"


def resolve_job_chat_path(jobs_root: Path | str, job_id: str) -> Path:
    """Trả đường dẫn `jobs_root/<job_id>/chat.json` sau khi kiểm tra manifest."""
    job_dir = resolve_job_dir(jobs_root, job_id, require_manifest=True)
    return job_dir / JOB_CHAT_FILENAME


@contextmanager
def _lock_targets(*paths: Path):
    """Khoá thread-safe theo đường dẫn đích (sắp xếp thứ tự để tránh deadlock)."""
    ordered_keys = sorted({str(path.resolve()) for path in paths})
    locks: list[threading.Lock] = []
    with _TARGET_LOCKS_GUARD:
        for key in ordered_keys:
            locks.append(_TARGET_LOCKS.setdefault(key, threading.Lock()))
    for lock in locks:
        lock.acquire()
    try:
        yield
    finally:
        for lock in reversed(locks):
            lock.release()


def _normalize_owner(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    owner = {str(k): str(v) for k, v in raw.items() if v is not None and v != ""}
    return owner or None


def _normalize_usage(raw: Any) -> dict[str, int]:
    usage = raw if isinstance(raw, dict) else {}
    return {
        "input_tokens": int(usage.get("input_tokens") or 0),
        "output_tokens": int(usage.get("output_tokens") or 0),
    }


def _normalize_message(
    raw: dict[str, Any], *, expected_role: str | None = None
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("message phải là dict")
    role = raw.get("role")
    if role is None:
        role = expected_role or "user"
    role = str(role)
    if role not in ("user", "assistant"):
        raise ValueError(f"role không hợp lệ: {role!r}")
    if expected_role is not None and role != expected_role:
        raise ValueError(f"cần role={expected_role!r}, nhận được {role!r}")

    raw_pending = raw.get("pending_confirmation")
    pending_confirmation = (
        copy.deepcopy(raw_pending) if isinstance(raw_pending, dict) else None
    )

    raw_gemini = raw.get("gemini_contents")
    gemini_contents = (
        [copy.deepcopy(entry) for entry in raw_gemini if isinstance(entry, dict)]
        if isinstance(raw_gemini, list)
        else []
    )

    raw_tools = raw.get("tool_calls")
    tool_calls = (
        [copy.deepcopy(item) for item in raw_tools if isinstance(item, dict)]
        if isinstance(raw_tools, list)
        else []
    )

    raw_actions = raw.get("ui_actions")
    ui_actions = (
        [copy.deepcopy(item) for item in raw_actions if isinstance(item, dict)]
        if isinstance(raw_actions, list)
        else []
    )

    return {
        "id": str(raw.get("id") or f"msg-{secrets.token_hex(6)}"),
        "role": role,
        "text": str(raw.get("text") or ""),
        "created_at": str(raw.get("created_at") or utc_now()),
        "model": str(raw["model"]) if raw.get("model") is not None else None,
        "cost_usd": float(raw.get("cost_usd") or 0.0),
        "usage": _normalize_usage(raw.get("usage")),
        "tool_calls": tool_calls,
        "ui_actions": ui_actions,
        "pending_confirmation": pending_confirmation,
        "gemini_contents": gemini_contents,
    }


def new_chat_document(
    *,
    session_id: str,
    job_id: str | None = None,
    created_by: dict[str, Any] | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """Khởi tạo tài liệu chat schema v1 rỗng."""
    now = created_at or utc_now()
    return {
        "schema_version": SCHEMA_VERSION,
        "session_id": session_id,
        "job_id": job_id,
        "created_at": now,
        "updated_at": now,
        "created_by": _normalize_owner(created_by),
        "total_cost_usd": 0.0,
        "messages": [],
    }


def _normalize_document(
    raw: Any, *, fallback_session_id: str, fallback_job_id: str | None
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ChatStoreError("dữ liệu chat phải là object JSON")
    now = utc_now()
    created_at = str(raw.get("created_at") or now)
    updated_at = str(raw.get("updated_at") or created_at)
    raw_messages = raw.get("messages")
    messages = (
        [_normalize_message(msg) for msg in raw_messages if isinstance(msg, dict)]
        if isinstance(raw_messages, list)
        else []
    )
    computed_cost = sum(float(msg["cost_usd"]) for msg in messages)
    total_cost = (
        float(raw["total_cost_usd"])
        if raw.get("total_cost_usd") is not None and not messages
        else computed_cost
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "session_id": str(raw.get("session_id") or fallback_session_id),
        "job_id": (
            str(raw["job_id"])
            if raw.get("job_id") is not None
            else fallback_job_id
        ),
        "created_at": created_at,
        "updated_at": updated_at,
        "created_by": _normalize_owner(raw.get("created_by")),
        "total_cost_usd": float(total_cost),
        "messages": messages,
    }


def _read_json_doc(
    path: Path, *, fallback_session_id: str, fallback_job_id: str | None
) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ChatStoreError(f"chat JSON không hợp lệ: {path}: {exc}") from exc
    except OSError as exc:
        raise ChatStoreError(f"không đọc được file chat: {path}: {exc}") from exc
    return _normalize_document(
        raw,
        fallback_session_id=fallback_session_id,
        fallback_job_id=fallback_job_id,
    )


def load_session(jobs_root: Path | str, session_id: str) -> dict[str, Any]:
    """Đọc draft session theo `session_id`; ném `FileNotFoundError` nếu chưa có."""
    path = resolve_session_path(jobs_root, session_id)
    with _lock_targets(path):
        if not path.exists():
            raise FileNotFoundError(f"không tìm thấy chat session {session_id!r}")
        return _read_json_doc(
            path, fallback_session_id=session_id, fallback_job_id=None
        )


def load_or_create_session(
    jobs_root: Path | str,
    session_id: str | None = None,
    *,
    created_by: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Tải draft session sẵn có hoặc tạo mới và ghi atomic xuống đĩa."""
    sid = new_session_id() if session_id is None else validate_session_id(session_id)
    path = resolve_session_path(jobs_root, sid)
    with _lock_targets(path):
        if path.exists():
            return _read_json_doc(
                path, fallback_session_id=sid, fallback_job_id=None
            )
        doc = new_chat_document(session_id=sid, job_id=None, created_by=created_by)
        atomic_write_json(path, doc)
        return doc


def load_job_chat(jobs_root: Path | str, job_id: str) -> dict[str, Any]:
    """Đọc `jobs/<job_id>/chat.json`, hoặc trả bản rỗng (không ghi đĩa) nếu chưa có."""
    path = resolve_job_chat_path(jobs_root, job_id)
    with _lock_targets(path):
        if path.exists():
            return _read_json_doc(
                path,
                fallback_session_id=f"job-{job_id}",
                fallback_job_id=job_id,
            )
        return new_chat_document(session_id=f"job-{job_id}", job_id=job_id)


def _resolve_target(
    jobs_root: Path | str,
    *,
    session_id: str | None,
    job_id: str | None,
    allow_new_session: bool = False,
) -> tuple[Path, str, str | None]:
    if job_id is not None:
        return resolve_job_chat_path(jobs_root, job_id), f"job-{job_id}", job_id
    if session_id is not None:
        sid = validate_session_id(session_id)
        return resolve_session_path(jobs_root, sid), sid, None
    if allow_new_session:
        sid = new_session_id()
        return resolve_session_path(jobs_root, sid), sid, None
    raise ValueError("cần session_id hoặc job_id")


def append_turn(
    jobs_root: Path | str,
    *,
    session_id: str | None = None,
    job_id: str | None = None,
    user_message: dict[str, Any],
    assistant_message: dict[str, Any],
    created_by: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ghi nối thêm một lượt (user + assistant) vào draft session hoặc job chat."""
    target, fallback_sid, resolved_job_id = _resolve_target(
        jobs_root,
        session_id=session_id,
        job_id=job_id,
        allow_new_session=True,
    )
    user_entry = _normalize_message(user_message, expected_role="user")
    assistant_entry = _normalize_message(assistant_message, expected_role="assistant")

    with _lock_targets(target):
        if target.exists():
            doc = _read_json_doc(
                target,
                fallback_session_id=fallback_sid,
                fallback_job_id=resolved_job_id,
            )
            if doc["created_by"] is None and created_by is not None:
                doc["created_by"] = _normalize_owner(created_by)
        else:
            doc = new_chat_document(
                session_id=fallback_sid,
                job_id=resolved_job_id,
                created_by=created_by,
            )
        doc["messages"].extend([user_entry, assistant_entry])
        doc["total_cost_usd"] = sum(float(msg["cost_usd"]) for msg in doc["messages"])
        doc["updated_at"] = utc_now()
        atomic_write_json(target, doc)
        return doc


def update_confirmation_status(
    jobs_root: Path | str,
    confirmation_id: str,
    status: str,
    *,
    session_id: str | None = None,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Cập nhật trạng thái thẻ xác nhận (`pending` | `executed` | `dismissed`)."""
    if status not in CONFIRMATION_STATUSES:
        raise ValueError(f"trạng thái confirmation không hợp lệ: {status!r}")
    if not isinstance(confirmation_id, str) or not confirmation_id:
        raise ValueError("confirmation_id không hợp lệ")

    target, fallback_sid, resolved_job_id = _resolve_target(
        jobs_root, session_id=session_id, job_id=job_id
    )
    with _lock_targets(target):
        if not target.exists():
            raise FileNotFoundError(f"không tìm thấy file chat: {target}")
        doc = _read_json_doc(
            target,
            fallback_session_id=fallback_sid,
            fallback_job_id=resolved_job_id,
        )
        updated = False
        for msg in reversed(doc["messages"]):
            pending = msg.get("pending_confirmation")
            if isinstance(pending, dict) and pending.get("id") == confirmation_id:
                pending["status"] = status
                updated = True
                break
        if not updated:
            raise FileNotFoundError(
                f"không tìm thấy confirmation {confirmation_id!r}"
            )
        doc["updated_at"] = utc_now()
        atomic_write_json(target, doc)
        return doc


def attach_session_to_job(
    jobs_root: Path | str,
    session_id: str,
    job_id: str,
    *,
    expected_owner_sub: str | None = None,
) -> bool:
    """Chuyển draft session thành `jobs/<job_id>/chat.json` và xoá file nháp."""
    draft_path = resolve_session_path(jobs_root, session_id)
    job_chat_path = resolve_job_chat_path(jobs_root, job_id)

    with _lock_targets(draft_path, job_chat_path):
        if not draft_path.exists():
            return False
        doc = _read_json_doc(
            draft_path, fallback_session_id=session_id, fallback_job_id=None
        )
        owner = doc.get("created_by")
        owner_sub = owner.get("sub") if isinstance(owner, dict) else None
        if (
            expected_owner_sub is not None
            and owner_sub
            and owner_sub != expected_owner_sub
        ):
            raise PermissionError("chat session thuộc về người dùng khác")

        doc["job_id"] = job_id
        doc["updated_at"] = utc_now()
        atomic_write_json(job_chat_path, doc)
        draft_path.unlink(missing_ok=True)
        return True


def build_gemini_contents(
    messages: list[dict[str, Any]], new_user_text: str | None = None
) -> list[dict[str, Any]]:
    """Chuyển lịch sử message đã lưu thành mảng `contents` cho Gemini API."""
    contents: list[dict[str, Any]] = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        default_role = "model" if msg.get("role") == "assistant" else "user"
        raw_gemini = msg.get("gemini_contents")
        preserved = False
        if isinstance(raw_gemini, list) and raw_gemini:
            for entry in raw_gemini:
                if not isinstance(entry, dict):
                    continue
                parts = entry.get("parts")
                if not isinstance(parts, list) or not parts:
                    continue
                entry_role = str(entry.get("role") or default_role)
                if entry_role == "assistant":
                    entry_role = "model"
                contents.append(
                    {"role": entry_role, "parts": copy.deepcopy(parts)}
                )
                preserved = True
        if not preserved:
            contents.append(
                {
                    "role": default_role,
                    "parts": [{"text": str(msg.get("text") or "")}],
                }
            )
    if new_user_text:
        contents.append({"role": "user", "parts": [{"text": new_user_text}]})
    return contents


class ChatStore:
    """Wrapper theo `jobs_root` cho các thao tác lưu/đọc hội thoại."""

    def __init__(self, jobs_root: Path | str):
        self.jobs_root = Path(jobs_root)

    def load_session(self, session_id: str) -> dict[str, Any]:
        return load_session(self.jobs_root, session_id)

    def load_or_create_session(
        self,
        session_id: str | None = None,
        *,
        created_by: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return load_or_create_session(
            self.jobs_root, session_id, created_by=created_by
        )

    def load_job_chat(self, job_id: str) -> dict[str, Any]:
        return load_job_chat(self.jobs_root, job_id)

    def append_turn(
        self,
        *,
        session_id: str | None = None,
        job_id: str | None = None,
        user_message: dict[str, Any],
        assistant_message: dict[str, Any],
        created_by: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return append_turn(
            self.jobs_root,
            session_id=session_id,
            job_id=job_id,
            user_message=user_message,
            assistant_message=assistant_message,
            created_by=created_by,
        )

    def update_confirmation_status(
        self,
        confirmation_id: str,
        status: str,
        *,
        session_id: str | None = None,
        job_id: str | None = None,
    ) -> dict[str, Any]:
        return update_confirmation_status(
            self.jobs_root,
            confirmation_id,
            status,
            session_id=session_id,
            job_id=job_id,
        )

    def attach_session_to_job(
        self,
        session_id: str,
        job_id: str,
        *,
        expected_owner_sub: str | None = None,
    ) -> bool:
        return attach_session_to_job(
            self.jobs_root,
            session_id,
            job_id,
            expected_owner_sub=expected_owner_sub,
        )
