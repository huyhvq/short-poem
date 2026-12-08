from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor

import pytest

from pipeline.chat_store import (
    ChatStore,
    ChatStoreError,
    SCHEMA_VERSION,
    append_turn,
    attach_session_to_job,
    build_gemini_contents,
    load_job_chat,
    load_or_create_session,
    load_session,
    new_session_id,
    update_confirmation_status,
    validate_session_id,
)
from pipeline.jobstore import JobStore
from pipeline.recent import load_recent


def _make_job(jobs_root, job_id: str = "job-1234abcd", **fields) -> JobStore:
    store = JobStore(jobs_root / job_id)
    store.create(job_id=job_id, title="Tây Tiến", **fields)
    return store


def test_new_session_id_and_validate_session_id():
    sids = {new_session_id() for _ in range(10)}
    assert len(sids) == 10
    for sid in sids:
        assert re.fullmatch(r"[A-Za-z0-9_-]{4,64}", sid)
        assert validate_session_id(sid) == sid

    assert validate_session_id("abcd") == "abcd"
    assert validate_session_id("A_b-9" + "x" * 59) == "A_b-9" + "x" * 59

    for bad in (
        "",
        "abc",
        "a" * 65,
        "../secret",
        "foo/bar",
        "foo\\bar",
        "chat 1234",
        "chat.1234",
        "chat-1234\n",
        None,
        1234,
    ):
        with pytest.raises(ValueError):
            validate_session_id(bad)  # type: ignore[arg-type]


def test_load_session_missing_and_invalid(tmp_path):
    jobs = tmp_path / "jobs"
    with pytest.raises(ValueError):
        load_session(jobs, "../bad")
    with pytest.raises(FileNotFoundError):
        load_session(jobs, "chat-missing")


def test_load_or_create_session_persists_and_preserves_existing(tmp_path):
    jobs = tmp_path / "jobs"
    owner = {"sub": "user-1", "name": "Huy"}

    created = load_or_create_session(jobs, created_by=owner)
    sid = created["session_id"]
    draft_path = jobs / "_chat_sessions" / f"{sid}.json"
    assert draft_path.is_file()
    assert created["schema_version"] == SCHEMA_VERSION
    assert created["job_id"] is None
    assert created["created_by"] == owner
    assert created["total_cost_usd"] == 0.0
    assert created["messages"] == []

    append_turn(
        jobs,
        session_id=sid,
        user_message={"text": "Xin chào"},
        assistant_message={"text": "Chào bạn", "cost_usd": 0.0015},
    )

    loaded = load_or_create_session(jobs, sid, created_by={"sub": "other"})
    assert loaded["session_id"] == sid
    assert loaded["created_at"] == created["created_at"]
    assert loaded["created_by"] == owner
    assert len(loaded["messages"]) == 2
    assert loaded["total_cost_usd"] == pytest.approx(0.0015)

    direct = load_session(jobs, sid)
    assert direct == loaded


def test_load_job_chat_validates_job_and_does_not_write_when_absent(tmp_path):
    jobs = tmp_path / "jobs"
    with pytest.raises(ValueError):
        load_job_chat(jobs, "../escape")
    with pytest.raises(FileNotFoundError):
        load_job_chat(jobs, "job-nope")

    # Thư mục tồn tại nhưng thiếu manifest.json cũng bị từ chối.
    (jobs / "job-nomanifest").mkdir(parents=True)
    with pytest.raises(FileNotFoundError):
        load_job_chat(jobs, "job-nomanifest")

    _make_job(jobs, "job-abc1")
    doc = load_job_chat(jobs, "job-abc1")
    assert doc["schema_version"] == SCHEMA_VERSION
    assert doc["job_id"] == "job-abc1"
    assert doc["session_id"] == "job-job-abc1"
    assert doc["messages"] == []
    assert doc["total_cost_usd"] == 0.0
    assert not (jobs / "job-abc1" / "chat.json").exists()


def test_append_turn_session_and_job_chat(tmp_path):
    jobs = tmp_path / "jobs"
    _make_job(jobs, "job-xyz9")

    user_msg = {"id": "u1", "text": "Đọc giọng nam trầm"}
    assistant_msg = {
        "id": "a1",
        "text": "Đã cập nhật cấu hình.",
        "model": "gemini-2.5-flash",
        "cost_usd": 0.002,
        "usage": {"input_tokens": 120, "output_tokens": 45},
        "tool_calls": [{"name": "update_composer_form", "status": "ok"}],
        "ui_actions": [{"type": "apply_form_patch", "patch": {"takes": 3}}],
        "pending_confirmation": {
            "id": "conf-1",
            "kind": "render",
            "summary": "Render 3 takes",
            "status": "pending",
        },
        "gemini_contents": [
            {"role": "model", "parts": [{"functionCall": {"name": "get_studio_context"}}]},
            {"role": "user", "parts": [{"functionResponse": {"name": "get_studio_context"}}]},
            {"role": "model", "parts": [{"text": "Đã cập nhật cấu hình."}]},
        ],
    }

    doc1 = append_turn(
        jobs,
        job_id="job-xyz9",
        user_message=user_msg,
        assistant_message=assistant_msg,
    )
    assert doc1["job_id"] == "job-xyz9"
    assert len(doc1["messages"]) == 2
    assert doc1["total_cost_usd"] == pytest.approx(0.002)
    assert (jobs / "job-xyz9" / "chat.json").is_file()

    # Input dicts must not be mutated
    assert "role" not in user_msg

    doc2 = append_turn(
        jobs,
        job_id="job-xyz9",
        user_message={"text": "Thêm dẫn thơ"},
        assistant_message={"text": "Đã thêm dẫn thơ.", "cost_usd": 0.003},
    )
    assert len(doc2["messages"]) == 4
    assert doc2["total_cost_usd"] == pytest.approx(0.005)

    loaded = load_job_chat(jobs, "job-xyz9")
    assert loaded["total_cost_usd"] == pytest.approx(0.005)
    assert [m["role"] for m in loaded["messages"]] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]

    with pytest.raises(ValueError):
        append_turn(
            jobs,
            job_id="job-xyz9",
            user_message={"role": "assistant", "text": "sai role"},
            assistant_message={"text": "ok"},
        )


def test_append_turn_auto_creates_session_when_ids_omitted(tmp_path):
    jobs = tmp_path / "jobs"
    doc = append_turn(
        jobs,
        user_message={"text": "Chào"},
        assistant_message={"text": "Chào bạn", "cost_usd": 0.001},
    )
    sid = doc["session_id"]
    assert re.fullmatch(r"[A-Za-z0-9_-]{4,64}", sid)
    assert (jobs / "_chat_sessions" / f"{sid}.json").is_file()
    assert load_session(jobs, sid)["total_cost_usd"] == pytest.approx(0.001)


def test_update_confirmation_status(tmp_path):
    jobs = tmp_path / "jobs"
    _make_job(jobs, "job-conf")

    sid = "chat-conf1"
    append_turn(
        jobs,
        session_id=sid,
        user_message={"text": "Render giúp"},
        assistant_message={
            "text": "Xác nhận nhé",
            "pending_confirmation": {
                "id": "cfm-101",
                "kind": "render",
                "status": "pending",
            },
        },
    )

    updated = update_confirmation_status(
        jobs, "cfm-101", "executed", session_id=sid
    )
    assert updated["messages"][1]["pending_confirmation"]["status"] == "executed"
    assert (
        load_session(jobs, sid)["messages"][1]["pending_confirmation"]["status"]
        == "executed"
    )

    with pytest.raises(ValueError):
        update_confirmation_status(jobs, "cfm-101", "approved", session_id=sid)
    with pytest.raises(ValueError):
        update_confirmation_status(jobs, "cfm-101", "dismissed")
    with pytest.raises(FileNotFoundError):
        update_confirmation_status(
            jobs, "cfm-missing", "dismissed", session_id=sid
        )
    with pytest.raises(FileNotFoundError):
        update_confirmation_status(
            jobs, "cfm-101", "dismissed", job_id="job-conf"
        )

    append_turn(
        jobs,
        job_id="job-conf",
        user_message={"text": "Remix"},
        assistant_message={
            "text": "Xác nhận remix",
            "pending_confirmation": {
                "id": "cfm-job-1",
                "kind": "job_action",
                "status": "pending",
            },
        },
    )
    job_updated = update_confirmation_status(
        jobs, "cfm-job-1", "dismissed", job_id="job-conf"
    )
    assert (
        job_updated["messages"][1]["pending_confirmation"]["status"] == "dismissed"
    )


def test_attach_session_to_job_and_owner_check(tmp_path):
    jobs = tmp_path / "jobs"
    _make_job(jobs, "job-target")

    # Draft không tồn tại -> False
    assert attach_session_to_job(jobs, "chat-absent", "job-target") is False

    # Draft thuộc user-1
    sid = "chat-owner1"
    load_or_create_session(jobs, sid, created_by={"sub": "user-1", "name": "An"})
    append_turn(
        jobs,
        session_id=sid,
        user_message={"text": "Tối ưu bài thơ"},
        assistant_message={"text": "Đã tối ưu", "cost_usd": 0.004},
    )

    # Sai owner -> PermissionError và giữ nguyên file draft
    with pytest.raises(PermissionError):
        attach_session_to_job(
            jobs, sid, "job-target", expected_owner_sub="user-2"
        )
    assert (jobs / "_chat_sessions" / f"{sid}.json").is_file()
    assert not (jobs / "job-target" / "chat.json").exists()

    # Đúng owner -> gắn sang job và xoá draft
    attached = attach_session_to_job(
        jobs, sid, "job-target", expected_owner_sub="user-1"
    )
    assert attached is True
    assert not (jobs / "_chat_sessions" / f"{sid}.json").exists()
    job_chat_path = jobs / "job-target" / "chat.json"
    assert job_chat_path.is_file()

    loaded = load_job_chat(jobs, "job-target")
    assert loaded["job_id"] == "job-target"
    assert loaded["session_id"] == sid
    assert loaded["total_cost_usd"] == pytest.approx(0.004)
    assert len(loaded["messages"]) == 2


def test_attach_session_without_owner_succeeds_even_with_expected_sub(tmp_path):
    jobs = tmp_path / "jobs"
    _make_job(jobs, "job-anon")
    append_turn(
        jobs,
        session_id="chat-anon",
        user_message={"text": "Hi"},
        assistant_message={"text": "Hello"},
    )
    assert attach_session_to_job(
        jobs, "chat-anon", "job-anon", expected_owner_sub="user-1"
    ) is True
    assert not (jobs / "_chat_sessions" / "chat-anon.json").exists()
    assert (jobs / "job-anon" / "chat.json").is_file()


def test_build_gemini_contents_preserves_tool_turns_and_fallback():
    messages = [
        {"role": "user", "text": "Chọn giọng nam trầm"},
        {
            "role": "assistant",
            "text": "Đã chọn giọng nam",
            "gemini_contents": [
                {
                    "role": "model",
                    "parts": [{"functionCall": {"name": "search_voice_catalog", "args": {"gender": "male"}}}],
                },
                {
                    "role": "user",
                    "parts": [{"functionResponse": {"name": "search_voice_catalog", "response": {"voices": []}}}],
                },
                {
                    "role": "model",
                    "parts": [{"text": "Đã chọn giọng nam"}],
                },
            ],
        },
        {"role": "user", "text": "Thêm nhạc nền"},
        {"role": "assistant", "text": "Đã chọn Thiền trầm", "gemini_contents": []},
    ]

    contents = build_gemini_contents(messages, new_user_text="Cho xem trước")
    assert contents == [
        {"role": "user", "parts": [{"text": "Chọn giọng nam trầm"}]},
        {
            "role": "model",
            "parts": [{"functionCall": {"name": "search_voice_catalog", "args": {"gender": "male"}}}],
        },
        {
            "role": "user",
            "parts": [{"functionResponse": {"name": "search_voice_catalog", "response": {"voices": []}}}],
        },
        {"role": "model", "parts": [{"text": "Đã chọn giọng nam"}]},
        {"role": "user", "parts": [{"text": "Thêm nhạc nền"}]},
        {"role": "model", "parts": [{"text": "Đã chọn Thiền trầm"}]},
        {"role": "user", "parts": [{"text": "Cho xem trước"}]},
    ]

    # Mutating returned parts must not mutate stored messages
    contents[1]["parts"][0]["functionCall"]["args"]["gender"] = "female"
    assert (
        messages[1]["gemini_contents"][0]["parts"][0]["functionCall"]["args"]["gender"]
        == "male"
    )

    without_new = build_gemini_contents(messages)
    assert len(without_new) == 6


def test_concurrent_append_turn_is_thread_safe(tmp_path):
    jobs = tmp_path / "jobs"
    sid = "chat-concurrent"
    load_or_create_session(jobs, sid)

    def _worker(i: int):
        append_turn(
            jobs,
            session_id=sid,
            user_message={"id": f"u-{i}", "text": f"user {i}"},
            assistant_message={"id": f"a-{i}", "text": f"bot {i}", "cost_usd": 0.001},
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_worker, range(20)))

    doc = load_session(jobs, sid)
    assert len(doc["messages"]) == 40
    assert doc["total_cost_usd"] == pytest.approx(0.02)
    user_ids = {m["id"] for m in doc["messages"] if m["role"] == "user"}
    assert user_ids == {f"u-{i}" for i in range(20)}


def test_load_recent_ignores_chat_sessions(tmp_path):
    jobs = tmp_path / "jobs"
    _make_job(jobs, "job-real", created_at="2026-12-01T10:00:00.000Z")
    load_or_create_session(jobs, "chat-draft1")
    append_turn(
        jobs,
        session_id="chat-draft2",
        user_message={"text": "Nháp"},
        assistant_message={"text": "Trả lời nháp"},
    )

    recent = load_recent(jobs)
    assert [entry.job_id for entry in recent] == ["job-real"]


def test_chat_store_class_and_corrupt_json_error(tmp_path):
    jobs = tmp_path / "jobs"
    _make_job(jobs, "job-cls")
    store = ChatStore(jobs)

    s = store.load_or_create_session("chat-cls1")
    assert s["session_id"] == "chat-cls1"
    store.append_turn(
        session_id="chat-cls1",
        user_message={"text": "u"},
        assistant_message={
            "text": "a",
            "pending_confirmation": {"id": "c1", "status": "pending"},
        },
    )
    store.update_confirmation_status("c1", "executed", session_id="chat-cls1")
    assert (
        store.load_session("chat-cls1")["messages"][1]["pending_confirmation"]["status"]
        == "executed"
    )
    assert store.attach_session_to_job("chat-cls1", "job-cls") is True
    assert len(store.load_job_chat("job-cls")["messages"]) == 2

    bad_path = jobs / "_chat_sessions" / "chat-corrupt.json"
    bad_path.parent.mkdir(parents=True, exist_ok=True)
    bad_path.write_text("{broken json", encoding="utf-8")
    with pytest.raises(ChatStoreError):
        store.load_session("chat-corrupt")

    # Non-dict JSON also raises ChatStoreError
    bad_path.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
    with pytest.raises(ChatStoreError):
        store.load_session("chat-corrupt")
