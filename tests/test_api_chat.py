"""API integration tests cho Gemini Chat endpoints + OIDC + render session attach (Phase 3)."""
from __future__ import annotations

import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from pipeline.api import create_app
from pipeline.api.auth import SESSION_COOKIE_NAME, SignedCookieCodec
from pipeline.config import Config
from pipeline.fakes import (
    FakeASRProvider,
    FakeChatProvider,
    FakeTextProvider,
    FakeTTSProvider,
)
from pipeline.jobstore import JobStore

POEM = (
    "Trăm năm trong cõi người ta\n"
    "Chữ tài chữ mệnh khéo là ghét nhau\n"
    "Trải qua một cuộc bể dâu\n"
    "Những điều trông thấy mà đau đớn lòng"
)


def _parse_sse(raw_text: str) -> list[dict]:
    events: list[dict] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        ev_name = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if ev_name or data_lines:
            payload = json.loads("\n".join(data_lines)) if data_lines else {}
            events.append({"event": ev_name, "data": payload})
    return events


def _make_app(
    tmp_path,
    *,
    chat=None,
    tts=None,
    config=None,
    voice_catalog_fetcher=None,
    start_worker=True,
):
    tts_prov = FakeTTSProvider() if tts is None else tts
    chat_prov = FakeChatProvider() if chat is None else chat
    return (
        create_app(
            config=config or Config(),
            tts_provider=tts_prov,
            asr_provider=FakeASRProvider(),
            text_provider=FakeTextProvider(),
            chat_provider=chat_prov,
            jobs_root=tmp_path / "jobs",
            cache_root=tmp_path / "cache",
            voice_catalog_fetcher=voice_catalog_fetcher,
            start_worker=start_worker,
        ),
        tts_prov,
        chat_prov,
    )


def test_chat_stream_session_render_attach_and_confirmation(tmp_path):
    chat = FakeChatProvider(
        responses=[
            {
                "tool_calls": [
                    {
                        "name": "update_composer_form",
                        "args": {
                            "poem": POEM,
                            "title": "Truyện Kiều",
                            "rhythm": "tu_nhien",
                            "mix_preset": "san_khau_kho",
                            "takes": 1,
                        },
                    },
                    {
                        "name": "request_render_confirmation",
                        "args": {
                            "summary": "Render 1 Take bài Truyện Kiều",
                            "estimated_cost_usd": 0.0012,
                        },
                    },
                ],
                "cost_usd": 0.0001,
            },
            {
                "chunks": ["Đã điền cấu hình xong. ", "Mời bạn bấm Render ngay."],
                "cost_usd": 0.0002,
            },
        ]
    )

    async def catalog_fetcher(*, gender=None, pitch=None):
        return [{"id": "vi-vn-male-1", "display_name": "Nam 1", "gender": "male", "pitch": "low"}]

    app, tts, _ = _make_app(
        tmp_path,
        chat=chat,
        voice_catalog_fetcher=catalog_fetcher,
        start_worker=False,
    )
    with TestClient(app) as client:
        resp = client.post(
            "/api/chat/stream",
            json={
                "message": "Chuẩn bị render đoạn Kiều giúp mình",
                "form_state": {"takes": 3},
            },
        )
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        assert resp.headers["cache-control"] == "no-cache"
        assert resp.headers["x-accel-buffering"] == "no"

        events = _parse_sse(resp.text)
        names = [e["event"] for e in events]
        assert names[0] == "session"
        assert "tool_status" in names
        assert "delta" in names
        assert "ui_actions" in names
        assert "confirmation" in names
        assert names[-1] == "done"

        session_id = events[0]["data"]["session_id"]
        confirmation_id = next(e for e in events if e["event"] == "confirmation")["data"]["confirmation"]["id"]
        assert tts.calls == []  # Tuyệt đối không gọi TTS trong chat!

        # Đọc lại draft session
        sess_resp = client.get(f"/api/chat/sessions/{session_id}")
        assert sess_resp.status_code == 200
        sess_doc = sess_resp.json()
        assert sess_doc["session_id"] == session_id
        assert len(sess_doc["messages"]) == 2
        assert sess_doc["total_cost_usd"] == pytest.approx(0.0003)

        # Cập nhật confirmation status trên draft session
        conf_resp = client.post(
            f"/api/chat/confirmations/{confirmation_id}",
            json={"status": "executed", "session_id": session_id},
        )
        assert conf_resp.status_code == 200
        assert conf_resp.json()["status"] == "executed"

        # Render kèm chat_session_id -> chuyển draft session sang jobs/<job_id>/chat.json
        render_resp = client.post(
            "/api/render",
            json={
                "poem": POEM,
                "takes": 1,
                "mix_preset": "san_khau_kho",
                "chat_session_id": session_id,
            },
        )
        assert render_resp.status_code == 202, render_resp.text
        render_body = render_resp.json()
        assert render_body["chat_session_attached"] is True
        job_id = render_body["job_id"]

        # Draft file đã bị xoá -> GET session 404
        assert client.get(f"/api/chat/sessions/{session_id}").status_code == 404

        # GET /api/jobs/{job_id}/chat trả về đầy đủ lịch sử đã gắn
        job_chat_resp = client.get(f"/api/jobs/{job_id}/chat")
        assert job_chat_resp.status_code == 200
        job_chat = job_chat_resp.json()
        assert job_chat["job_id"] == job_id
        assert len(job_chat["messages"]) == 2
        assert job_chat["messages"][1]["pending_confirmation"]["status"] == "executed"


def test_chat_on_existing_job_and_validation_errors(tmp_path):
    chat = FakeChatProvider(
        responses=[
            {
                "tool_calls": [
                    {
                        "name": "request_job_action_confirmation",
                        "args": {
                            "action": "remix",
                            "mix_preset": "thien_tram",
                            "summary": "Remix lại với Preset Thiền trầm",
                        },
                    }
                ]
            },
            {"text": "Bấm Remix ngay để áp dụng Preset Thiền trầm."},
        ]
    )
    app, _, _ = _make_app(tmp_path, chat=chat, start_worker=False)
    jobs_root = tmp_path / "jobs"
    job_id = "job-9999aaaa"
    JobStore(jobs_root / job_id).create(job_id=job_id, title="Bài test", state="done")

    with TestClient(app) as client:
        # Job cũ chưa có chat.json -> trả rỗng
        empty_chat = client.get(f"/api/jobs/{job_id}/chat")
        assert empty_chat.status_code == 200
        assert empty_chat.json()["messages"] == []
        assert empty_chat.json()["total_cost_usd"] == 0.0

        # Stream trực tiếp trên job_id
        stream_resp = client.post(
            "/api/chat/stream",
            json={"message": "Đổi mix sang Thiền trầm", "job_id": job_id},
        )
        assert stream_resp.status_code == 200
        events = _parse_sse(stream_resp.text)
        conf_id = next(e for e in events if e["event"] == "confirmation")["data"]["confirmation"]["id"]

        # Cập nhật confirmation trên job_id
        conf_resp = client.post(
            f"/api/chat/confirmations/{conf_id}",
            json={"status": "dismissed", "job_id": job_id},
        )
        assert conf_resp.status_code == 200
        assert conf_resp.json()["job_id"] == job_id

        # Validation 400 / 404
        assert client.post("/api/chat/stream", json={"message": "   "}).status_code == 400
        assert client.post("/api/chat/stream", json={"message": "hi", "session_id": "../bad"}).status_code == 400
        assert client.post("/api/chat/stream", json={"message": "hi", "job_id": "../bad"}).status_code == 400
        assert client.post("/api/chat/stream", json={"message": "hi", "job_id": "job-missing"}).status_code == 404

        assert client.get("/api/chat/sessions/..%2Fbad").status_code in (400, 404)
        assert client.get("/api/chat/sessions/bad!id").status_code == 400
        assert client.get("/api/chat/sessions/chat-missing").status_code == 404
        assert client.get("/api/jobs/..bad/chat").status_code == 400
        assert client.get("/api/jobs/job-missing/chat").status_code == 404

        assert (
            client.post(
                f"/api/chat/confirmations/{conf_id}",
                json={"status": "bogus", "job_id": job_id},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/chat/confirmations/conf-missing",
                json={"status": "executed", "job_id": job_id},
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/api/render",
                json={"poem": POEM, "chat_session_id": "../bad"},
            ).status_code
            == 400
        )
        missing_attach = client.post(
            "/api/render",
            json={"poem": POEM, "mix_preset": "san_khau_kho", "chat_session_id": "chat-absent"},
        )
        assert missing_attach.status_code == 202
        assert missing_attach.json()["chat_session_attached"] is False


def test_chat_endpoints_enforce_oidc_and_owner_on_attach(tmp_path):
    cfg = Config(
        oidc_issuer_url="https://id.example.com",
        oidc_client_id="client-1",
        oidc_session_secret="super-secret-hmac-key",
    )
    codec = SignedCookieCodec(cfg.oidc_session_secret)
    app, _, _ = _make_app(tmp_path, config=cfg, start_worker=False)

    with TestClient(app) as client:
        # Chưa đăng nhập -> 401
        assert client.post("/api/chat/stream", json={"message": "Xin chào"}).status_code == 401
        assert client.get("/api/chat/sessions/chat-1234").status_code == 401
        assert client.get("/api/jobs/job-1234/chat").status_code == 401
        assert (
            client.post(
                "/api/chat/confirmations/conf-1",
                json={"status": "executed", "session_id": "chat-1234"},
            ).status_code
            == 401
        )

        # User A tạo draft session
        cookie_a = codec.dumps(
            {"sub": "user-a", "name": "User A", "email": "a@example.com", "groups": []},
            ttl_sec=600,
        )
        client.cookies.set(SESSION_COOKIE_NAME, cookie_a)
        stream_a = client.post("/api/chat/stream", json={"message": "Chào trợ lý"})
        assert stream_a.status_code == 200
        sid = _parse_sse(stream_a.text)[0]["data"]["session_id"]

        # User B cố gắn session của User A vào render -> 403
        cookie_b = codec.dumps(
            {"sub": "user-b", "name": "User B", "email": "b@example.com", "groups": []},
            ttl_sec=600,
        )
        client.cookies.set(SESSION_COOKIE_NAME, cookie_b)
        forbidden = client.post(
            "/api/render",
            json={"poem": POEM, "mix_preset": "san_khau_kho", "chat_session_id": sid},
        )
        assert forbidden.status_code == 403

        # User A gắn session của chính mình -> 202
        client.cookies.set(SESSION_COOKIE_NAME, cookie_a)
        ok = client.post(
            "/api/render",
            json={"poem": POEM, "mix_preset": "san_khau_kho", "chat_session_id": sid},
        )
        assert ok.status_code == 202
        assert ok.json()["chat_session_attached"] is True


def test_chat_stream_respects_config_chat_max_tool_rounds_and_synthesizes(tmp_path):
    chat = FakeChatProvider(
        responses=[
            {"tool_calls": [{"name": "get_studio_context", "args": {}}], "text": ""},
            {"tool_calls": [{"name": "get_studio_context", "args": {}}], "text": ""},
            {"text": "Tổng hợp cuối sau khi chạm giới hạn cấu hình."},
        ]
    )
    app, _, _ = _make_app(
        tmp_path,
        chat=chat,
        config=Config(chat_max_tool_rounds=2),
        start_worker=False,
    )
    with TestClient(app) as client:
        resp = client.post("/api/chat/stream", json={"message": "Kiểm tra giúp mình"})
        assert resp.status_code == 200
        events = _parse_sse(resp.text)
        assert len(chat.calls) == 3
        assert chat.calls[0]["tools"] is not None
        assert chat.calls[1]["tools"] is not None
        assert chat.calls[2]["tools"] is None
        assert events[-1]["event"] == "done"
        assert events[-1]["data"]["text"] == "Tổng hợp cuối sau khi chạm giới hạn cấu hình."
