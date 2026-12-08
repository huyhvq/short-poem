"""Gemini direct chat provider — multi-turn, function calling & SSE streaming.

Endpoint chuẩn:
    POST {base_url}/v1beta/models/{model}:streamGenerateContent?alt=sse
    {"contents": [...], "generationConfig": {...}, "systemInstruction": ..., "tools": ...}

Cost = usage × bảng giá `gemini.chat` trong `presets/providers.yaml`,
`source: "estimated-from-usage"` (Gemini không trả USD).
"""
from __future__ import annotations

import asyncio
import copy
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx

from .provider import ChatProvider, available_chat, make_chat, register_chat
from .retry import (
    FAIL_FAST_STATUS,
    MAX_RETRIES,
    TRANSIENT_STATUS,
    ProviderHTTPError,
    SharedAsyncClientMixin,
    jitter_delay,
    parse_retry_delay,
    quota_message,
    raw_retry_delay,
)
from .text import estimate_text_cost
from .types import (
    AttemptRecord,
    ChatCapabilities,
    ChatStreamChunk,
    ChatToolCall,
    Cost,
)


class ChatConfigError(RuntimeError):
    """Cấu hình chat provider không hợp lệ."""


def estimate_chat_cost(usage: dict | None, pricing: dict) -> Cost:
    """Cost chat thuần token, dùng chung logic với text provider."""
    return estimate_text_cost(usage, pricing)


def _parse_sse_chunk(data: dict[str, Any], tool_idx: int) -> tuple[ChatStreamChunk, int]:
    """Trích text delta, functionCall, thoughtSignature, usageMetadata, finishReason, responseId từ một SSE event."""
    candidates = data.get("candidates") or []
    delta_texts: list[str] = []
    tool_calls: list[ChatToolCall] = []
    model_parts: list[dict[str, Any]] = []
    finish_reason = ""
    if candidates:
        cand0 = candidates[0] or {}
        finish_reason = str(cand0.get("finishReason") or "")
        content = cand0.get("content") or {}
        for part in content.get("parts") or []:
            if not isinstance(part, dict):
                continue
            raw_part = copy.deepcopy(part)
            model_parts.append(raw_part)
            if isinstance(part.get("text"), str) and not part.get("thought"):
                delta_texts.append(part["text"])
            fc = part.get("functionCall")
            if isinstance(fc, dict):
                args = fc.get("args")
                call_id = str(fc.get("id") or f"call_{tool_idx}")
                thought_sig = part.get("thoughtSignature") or part.get("thought_signature")
                tool_calls.append(
                    ChatToolCall(
                        id=call_id,
                        name=str(fc.get("name") or ""),
                        arguments=dict(args or {}),
                        thought_signature=str(thought_sig) if thought_sig else None,
                        raw_part=raw_part,
                    )
                )
                tool_idx += 1

    raw_usage = data.get("usageMetadata") or data.get("usage")
    usage = raw_usage if isinstance(raw_usage, dict) else None
    request_id = str(data.get("responseId") or data.get("id") or "")
    return (
        ChatStreamChunk(
            delta_text="".join(delta_texts),
            tool_calls=tool_calls,
            usage=usage,
            finish_reason=finish_reason,
            request_id=request_id,
            raw=data,
            model_parts=model_parts,
        ),
        tool_idx,
    )


def _build_payload(
    messages: list[dict[str, Any]],
    *,
    max_output_tokens: int,
    temperature: float | None,
    system_instruction: str | None,
    tools: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    generation_config: dict[str, Any] = {"maxOutputTokens": int(max_output_tokens)}
    if temperature is not None:
        generation_config["temperature"] = float(temperature)
    payload: dict[str, Any] = {
        "contents": messages,
        "generationConfig": generation_config,
    }
    if system_instruction:
        payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
    if tools:
        payload["tools"] = [{"functionDeclarations": tools}]
    return payload


class GeminiChatProvider(SharedAsyncClientMixin, ChatProvider):
    """Gemini direct chat adapter qua `:streamGenerateContent?alt=sse`."""

    def __init__(
        self,
        api_key: str,
        *,
        model: str = "gemini-3.5-flash",
        base_url: str = "https://generativelanguage.googleapis.com",
        pricing: dict | None = None,
        max_output_tokens: int = 65536,
        temperature: float | None = None,
        timeout: float = 120.0,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        if not api_key:
            raise ValueError("GEMINI_API_KEY chưa set")
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.pricing = pricing or {}
        self.max_output_tokens = max_output_tokens
        self.temperature = temperature
        self.timeout = timeout
        self.transport = transport
        self.sleep_fn = sleep_fn
        self.name = "gemini"
        self.last_attempts: list[AttemptRecord] = []
        self.capabilities = ChatCapabilities(
            pricing=self.pricing,
            max_output_tokens=max_output_tokens,
            supports_tools=True,
            supports_streaming=True,
        )

    async def stream_chat(
        self,
        messages: list[dict[str, Any]],
        *,
        system_instruction: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        **options,
    ) -> AsyncIterator[ChatStreamChunk]:
        model = str(options.get("model") or self.model)
        max_output_tokens = int(options.get("max_output_tokens", self.max_output_tokens))
        temperature = options.get("temperature", self.temperature)
        payload = _build_payload(
            messages,
            max_output_tokens=max_output_tokens,
            temperature=temperature,
            system_instruction=system_instruction,
            tools=tools,
        )
        url = f"{self.base_url}/v1beta/models/{model}:streamGenerateContent?alt=sse"
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}
        client = self._get_client(timeout=self.timeout, transport=self.transport)

        attempts: list[AttemptRecord] = []
        self.last_attempts = attempts
        last_err: ProviderHTTPError | None = None

        for attempt in range(MAX_RETRIES + 1):
            yielded_any = False
            try:
                async with client.stream("POST", url, json=payload, headers=headers) as resp:
                    if resp.status_code != 200:
                        await resp.aread()
                        error_body = resp.text or ""
                        record = AttemptRecord(
                            attempt=attempt,
                            status=resp.status_code,
                            error=error_body,
                        )
                        attempts.append(record)
                        if resp.status_code in TRANSIENT_STATUS:
                            if resp.status_code == 429:
                                raw_delay = raw_retry_delay(resp)
                                if raw_delay is not None:
                                    record.retry_delay_s = raw_delay
                                quota = quota_message(resp)
                                if quota is not None:
                                    raise ProviderHTTPError(
                                        429, quota, quota, attempts=attempts
                                    )
                            delay = parse_retry_delay(resp)
                            record.retry_delay_s = delay
                            last_err = ProviderHTTPError(
                                resp.status_code, error_body, error_body, attempts=attempts
                            )
                            if attempt < MAX_RETRIES:
                                await self.sleep_fn(jitter_delay(delay))
                                continue
                            raise last_err
                        if resp.status_code in FAIL_FAST_STATUS or resp.status_code >= 400:
                            raise ProviderHTTPError(
                                resp.status_code, error_body, error_body, attempts=attempts
                            )

                    tool_idx = 0
                    last_usage: dict[str, Any] | None = None
                    last_request_id = ""
                    async for raw_line in resp.aiter_lines():
                        line = raw_line.strip()
                        if not line or line.startswith(":"):
                            continue
                        if not line.startswith("data:"):
                            continue
                        payload_str = line[5:].strip()
                        if not payload_str or payload_str == "[DONE]":
                            continue
                        data = json.loads(payload_str)
                        chunk, tool_idx = _parse_sse_chunk(data, tool_idx)
                        if chunk.usage:
                            last_usage = chunk.usage
                        if chunk.request_id:
                            last_request_id = chunk.request_id
                        yielded_any = True
                        yield chunk

                    attempts.append(
                        AttemptRecord(
                            attempt=attempt,
                            status=200,
                            request_id=last_request_id,
                            usage=dict(last_usage or {}),
                            cost=estimate_chat_cost(last_usage, self.pricing)
                            if last_usage
                            else None,
                        )
                    )
                    return
            except ProviderHTTPError:
                raise
            except httpx.RequestError as exc:
                error = (
                    "timeout"
                    if isinstance(exc, httpx.TimeoutException)
                    else f"{type(exc).__name__}: {exc}"
                )
                attempts.append(AttemptRecord(attempt=attempt, status=0, error=error))
                last_err = ProviderHTTPError(0, error, attempts=attempts)
                if not yielded_any and attempt < MAX_RETRIES:
                    await self.sleep_fn(jitter_delay(1.0 * (2 ** attempt)))
                    continue
                raise last_err

        raise last_err if last_err else RuntimeError("retry exhausted")


def build_chat_provider(config, *, fake: bool = False) -> ChatProvider:
    """Tạo ChatProvider từ Config; lỗi cấu hình thành `ChatConfigError` thân thiện."""
    if fake:
        from . import fakes  # noqa: F401  (đăng ký provider "fake")

        return make_chat("fake")
    name = (getattr(config, "chat_provider", "") or "").strip()
    if name != "gemini":
        supported = ", ".join(available_chat()) or "gemini"
        raise ChatConfigError(
            f'Chat provider "{name}" chưa hỗ trợ. Hiện có: {supported}.'
        )
    model = (
        getattr(config, "chat_model", "") or getattr(config, "text_model", "") or ""
    ).strip()
    if not model:
        raise ChatConfigError(
            "CHAT_MODEL chưa set; set CHAT_MODEL hoặc TEXT_MODEL trong .env hoặc biến môi trường."
        )
    api_key = getattr(config, "gemini_api_key", "")
    if not api_key:
        raise ChatConfigError(
            "GEMINI_API_KEY chưa set; set GEMINI_API_KEY trong .env hoặc biến môi trường."
        )
    pricing = config.chat_pricing() if hasattr(config, "chat_pricing") else {}
    base_url = (
        config.gemini_base_url()
        if hasattr(config, "gemini_base_url")
        else "https://generativelanguage.googleapis.com"
    )
    try:
        return make_chat(
            "gemini",
            api_key=api_key,
            model=model,
            base_url=base_url,
            pricing=pricing,
            max_output_tokens=int(getattr(config, "chat_max_output_tokens", 65536)),
            temperature=getattr(config, "chat_temperature", None),
        )
    except KeyError as exc:  # pragma: no cover - "gemini" luôn được đăng ký khi import
        raise ChatConfigError(str(exc)) from None


register_chat("gemini", lambda **kw: GeminiChatProvider(**kw))
