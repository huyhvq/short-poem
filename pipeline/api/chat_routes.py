"""API routes cho Trợ lý Gemini Chat (SSE streaming, session, job chat, confirmation)."""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from ..chat_store import (
    ChatStore,
    ChatStoreError,
    load_job_chat,
    load_session,
    update_confirmation_status,
    validate_session_id,
)
from ..chat_tools import ChatOrchestrator
from .paths import resolve_job_dir
from .schemas import ChatConfirmationUpdateRequest, ChatStreamRequest

router = APIRouter(prefix="/api")


def _state(request: Request):
    return request.app.state


def _format_sse(event: str, data: dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


@router.post("/chat/stream")
async def post_chat_stream(body: ChatStreamRequest, request: Request):
    state = _state(request)
    if not body.message or not body.message.strip():
        raise HTTPException(status_code=400, detail="message không được rỗng")

    if body.job_id is not None:
        try:
            resolve_job_dir(state.jobs_root, body.job_id, require_manifest=True)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    elif body.session_id is not None:
        try:
            validate_session_id(body.session_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    user = getattr(request.state, "user", None)
    user_owner = user.to_owner_dict() if user is not None else None

    orchestrator = ChatOrchestrator(
        config=state.config,
        chat_provider=state.chat_provider,
        jobs_root=state.jobs_root,
        mix_book=state.mix_book,
        rhythm_book=state.rhythm_book,
        music_path=state.music_path,
        music_dir=state.music_dir,
        respell_path=state.respell_path,
        voice_catalog_fetcher=state.voice_catalog_fetcher,
        chat_store=ChatStore(state.jobs_root),
        max_tool_rounds=getattr(state.config, "chat_max_tool_rounds", None),
    )

    async def stream():
        async for frame in orchestrator.stream_turn(
            message=body.message,
            session_id=body.session_id,
            job_id=body.job_id,
            form_state=body.form_state,
            user_owner=user_owner,
        ):
            yield _format_sse(frame["event"], frame["data"])

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/chat/sessions/{session_id}")
async def get_chat_session(session_id: str, request: Request):
    state = _state(request)
    try:
        return load_session(state.jobs_root, session_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ChatStoreError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/jobs/{job_id}/chat")
async def get_job_chat(job_id: str, request: Request):
    state = _state(request)
    try:
        return load_job_chat(state.jobs_root, job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ChatStoreError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/chat/confirmations/{confirmation_id}")
async def post_chat_confirmation(
    confirmation_id: str,
    body: ChatConfirmationUpdateRequest,
    request: Request,
):
    state = _state(request)
    try:
        doc = update_confirmation_status(
            state.jobs_root,
            confirmation_id,
            body.status,
            session_id=body.session_id,
            job_id=body.job_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ChatStoreError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "ok": True,
        "confirmation_id": confirmation_id,
        "status": body.status,
        "session_id": doc["session_id"],
        "job_id": doc.get("job_id"),
    }
