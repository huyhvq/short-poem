"""Pydantic request/response schemas cho API render (spec §API và UI)."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class RenderRequest(BaseModel):
    """Body của `POST /api/render` — một **Bài thơ** và tuỳ chọn render."""

    poem: str
    title: str = ""
    author: str = ""
    voice: str | None = None
    style: str | None = None
    rhythm: str | None = None
    rhythm_config: dict | None = None
    respell: dict[str, str] | None = None
    apply_global_respell: bool = True
    speech_text: str | None = None
    emphasis: list[dict] | None = None
    mix_preset: str | None = None
    takes: int | None = None
    # Spec §Dẫn thơ: UI mặc định bật checkbox. Ở API, bỏ trống = tắt vì chưa có
    # intro_text thì intro stage sẽ fail; UI gửi `intro=True` sau khi người dùng
    # gợi ý/sửa Dẫn thơ.
    intro: bool = False
    intro_text: str | None = None
    intro_style: str | None = None
    music: str | None = None
    intro_delay_sec: float | None = None
    outro_tail_sec: float | None = None
    bypass_cache: bool = False
    chat_session_id: str | None = None


class ChatStreamRequest(BaseModel):
    """Body của `POST /api/chat/stream`."""

    message: str
    session_id: str | None = None
    job_id: str | None = None
    form_state: dict[str, Any] = Field(default_factory=dict)


class ChatConfirmationUpdateRequest(BaseModel):
    """Body của `POST /api/chat/confirmations/{confirmation_id}`."""

    status: str
    session_id: str | None = None
    job_id: str | None = None
