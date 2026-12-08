"""Gemini chat provider, FakeChatProvider & Config.load() chat fallback tests."""
from __future__ import annotations

import json

import httpx
import pytest

from pipeline.chat import (
    ChatConfigError,
    GeminiChatProvider,
    build_chat_provider,
    estimate_chat_cost,
)
from pipeline.config import Config
from pipeline.fakes import FakeChatProvider
from pipeline.provider import ChatProvider, available_chat, make_chat
from pipeline.retry import ProviderHTTPError
from pipeline.types import ChatStreamChunk, ChatToolCall

PRICING = {"input_usd_per_1m": 0.30, "output_usd_per_1m": 2.50}


async def _noop_sleep(_: float) -> None:
    return None


def _sse_body(events: list[dict | str]) -> bytes:
    lines: list[str] = [": keep-alive", ""]
    for ev in events:
        if isinstance(ev, str):
            lines.append(ev)
        else:
            lines.append(f"data: {json.dumps(ev, ensure_ascii=False)}")
        lines.append("")
    lines.append("data: [DONE]")
    lines.append("")
    return "\n".join(lines).encode("utf-8")


def _provider(handler, **kwargs) -> GeminiChatProvider:
    return GeminiChatProvider(
        "test-key",
        pricing=PRICING,
        transport=httpx.MockTransport(handler),
        sleep_fn=_noop_sleep,
        **kwargs,
    )


async def test_stream_chat_request_payload_and_multi_chunk_sse():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["query"] = request.url.query.decode("utf-8")
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        body = _sse_body(
            [
                {
                    "candidates": [
                        {"content": {"role": "model", "parts": [{"text": "Xin chào "}]}}
                    ],
                    "responseId": "chat-resp-1",
                },
                {
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [
                                    {"text": "bạn."},
                                    {
                                        "functionCall": {
                                            "name": "search_voice_catalog",
                                            "args": {"gender": "male", "pitch": "low"},
                                        }
                                    },
                                ],
                            },
                            "finishReason": "STOP",
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 250,
                        "candidatesTokenCount": 40,
                    },
                    "responseId": "chat-resp-1",
                },
            ]
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=body,
        )

    messages = [{"role": "user", "parts": [{"text": "Tìm giọng nam trầm"}]}]
    tools = [
        {
            "name": "search_voice_catalog",
            "description": "Tra cứu giọng",
            "parameters": {"type": "object", "properties": {}},
        }
    ]
    provider = _provider(handler, model="gemini-3.5-flash", max_output_tokens=4096, temperature=0.2)
    chunks: list[ChatStreamChunk] = []
    async for chunk in provider.stream_chat(
        messages,
        system_instruction="Bạn là trợ lý đọc thơ.",
        tools=tools,
    ):
        chunks.append(chunk)

    assert captured["path"] == "/v1beta/models/gemini-3.5-flash:streamGenerateContent"
    assert captured["query"] == "alt=sse"
    assert captured["headers"]["x-goog-api-key"] == "test-key"
    assert captured["headers"]["content-type"] == "application/json"

    req_body = captured["body"]
    assert req_body["contents"] == messages
    assert req_body["generationConfig"] == {"maxOutputTokens": 4096, "temperature": 0.2}
    assert req_body["systemInstruction"] == {
        "parts": [{"text": "Bạn là trợ lý đọc thơ."}]
    }
    assert req_body["tools"] == [{"functionDeclarations": tools}]

    assert len(chunks) == 2
    assert "".join(c.delta_text for c in chunks) == "Xin chào bạn."
    assert chunks[0].request_id == "chat-resp-1"
    assert chunks[0].tool_calls == []
    assert chunks[1].finish_reason == "STOP"
    assert chunks[1].tool_calls == [
        ChatToolCall(
            id="call_0",
            name="search_voice_catalog",
            arguments={"gender": "male", "pitch": "low"},
        )
    ]
    cost = estimate_chat_cost(chunks[1].usage, PRICING)
    assert cost.input_tokens == 250
    assert cost.output_tokens == 40
    assert cost.usd == pytest.approx(250 / 1e6 * 0.30 + 40 / 1e6 * 2.50)
    assert len(provider.last_attempts) == 1
    assert provider.last_attempts[0].status == 200


async def test_stream_chat_omits_optional_fields_when_unset():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_sse_body([{"candidates": [{"content": {"parts": [{"text": "Ok"}]}}]}]),
        )

    provider = _provider(handler, temperature=None)
    chunks = [c async for c in provider.stream_chat([{"role": "user", "parts": [{"text": "hi"}]}])]

    assert len(chunks) == 1
    assert "systemInstruction" not in captured["body"]
    assert "tools" not in captured["body"]
    assert captured["body"]["generationConfig"] == {"maxOutputTokens": 65536}


async def test_stream_chat_400_fails_fast_without_retry():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(400, json={"error": {"code": 400, "message": "bad request"}})

    provider = _provider(handler)
    with pytest.raises(ProviderHTTPError) as exc_info:
        async for _ in provider.stream_chat([{"role": "user", "parts": [{"text": "hi"}]}]):
            pass

    assert calls["n"] == 1
    assert exc_info.value.status == 400
    assert len(exc_info.value.attempts) == 1
    assert exc_info.value.attempts[0].status == 400


async def test_stream_chat_retries_short_429_then_succeeds():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                429,
                json={"error": {"details": [{"retryDelay": "2s"}]}},
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_sse_body(
                [
                    {
                        "candidates": [
                            {"content": {"parts": [{"text": "Đã thử lại thành công."}]}}
                        ],
                        "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5},
                    }
                ]
            ),
        )

    provider = _provider(handler)
    chunks = [c async for c in provider.stream_chat([{"role": "user", "parts": [{"text": "hi"}]}])]

    assert calls["n"] == 2
    assert "".join(c.delta_text for c in chunks) == "Đã thử lại thành công."
    assert [a.status for a in provider.last_attempts] == [429, 200]
    assert provider.last_attempts[0].retry_delay_s == pytest.approx(2.0)


async def test_stream_chat_daily_quota_429_fails_fast():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(
            429,
            json={"error": {"message": "Quota exceeded per day"}},
        )

    provider = _provider(handler)
    with pytest.raises(ProviderHTTPError) as exc_info:
        async for _ in provider.stream_chat([{"role": "user", "parts": [{"text": "hi"}]}]):
            pass

    assert calls["n"] == 1
    assert exc_info.value.status == 429


def test_estimate_chat_cost_without_usage():
    cost = estimate_chat_cost(None, PRICING)
    assert cost.usd == 0.0
    assert cost.source == "estimated-from-usage"


def test_config_loads_chat_defaults_and_env_overrides(tmp_path, monkeypatch):
    for var in (
        "CHAT_PROVIDER",
        "CHAT_MODEL",
        "CHAT_TEMPERATURE",
        "CHAT_MAX_OUTPUT_TOKENS",
        "CHAT_MAX_TOOL_ROUNDS",
        "TEXT_MODEL",
        "TEXT_TEMPERATURE",
        "TEXT_MAX_OUTPUT_TOKENS",
    ):
        monkeypatch.delenv(var, raising=False)

    default_cfg = Config.load(env_path=tmp_path / "missing.env")
    assert default_cfg.chat_provider == "gemini"
    assert default_cfg.chat_model == "gemini-3.5-flash"
    assert default_cfg.chat_max_output_tokens == 65536
    assert default_cfg.chat_temperature is None
    assert default_cfg.chat_max_tool_rounds == 12
    assert default_cfg.chat_pricing()["input_usd_per_1m"] == pytest.approx(0.30)
    assert default_cfg.chat_pricing()["output_usd_per_1m"] == pytest.approx(2.50)

    env_path = tmp_path / ".env"
    env_path.write_text(
        "CHAT_MODEL=gemini-2.5-pro\nCHAT_TEMPERATURE=0.3\nCHAT_MAX_OUTPUT_TOKENS=8192\nCHAT_MAX_TOOL_ROUNDS=18\n",
        encoding="utf-8",
    )
    override_cfg = Config.load(env_path=env_path)
    assert override_cfg.chat_model == "gemini-2.5-pro"
    assert override_cfg.chat_temperature == pytest.approx(0.3)
    assert override_cfg.chat_max_output_tokens == 8192
    assert override_cfg.chat_max_tool_rounds == 18


def test_config_chat_falls_back_to_text_when_chat_section_missing(tmp_path, monkeypatch):
    for var in (
        "CHAT_PROVIDER",
        "CHAT_MODEL",
        "CHAT_TEMPERATURE",
        "CHAT_MAX_OUTPUT_TOKENS",
        "CHAT_MAX_TOOL_ROUNDS",
        "TEXT_MODEL",
        "TEXT_TEMPERATURE",
        "TEXT_MAX_OUTPUT_TOKENS",
    ):
        monkeypatch.delenv(var, raising=False)

    providers_path = tmp_path / "providers.yaml"
    providers_path.write_text(
        """
gemini:
  text:
    model: gemini-text-fallback
    max_output_tokens: 2048
    temperature: 0.4
    pricing:
      input_usd_per_1m: 0.15
      output_usd_per_1m: 0.60
""".strip(),
        encoding="utf-8",
    )
    env_path = tmp_path / ".env"
    env_path.write_text("TEXT_MODEL=gemini-env-text\n", encoding="utf-8")

    cfg = Config.load(env_path=env_path, providers_path=providers_path)
    assert cfg.chat_model == "gemini-env-text"
    assert cfg.chat_max_output_tokens == 2048
    assert cfg.chat_temperature == pytest.approx(0.4)
    assert cfg.chat_pricing()["output_usd_per_1m"] == pytest.approx(0.60)


def test_build_chat_provider_and_registry():
    assert "gemini" in available_chat()
    assert "fake" in available_chat()

    fake_provider = build_chat_provider(Config(), fake=True)
    assert isinstance(fake_provider, FakeChatProvider)
    assert isinstance(fake_provider, ChatProvider)
    assert fake_provider.capabilities.supports_tools is True
    assert fake_provider.capabilities.supports_streaming is True

    cfg = Config(
        gemini_api_key="test-key",
        chat_provider="gemini",
        chat_model="gemini-3.5-flash",
        chat_max_output_tokens=4096,
        chat_temperature=0.5,
    )
    gemini_provider = build_chat_provider(cfg)
    assert isinstance(gemini_provider, GeminiChatProvider)
    assert gemini_provider.model == "gemini-3.5-flash"
    assert gemini_provider.max_output_tokens == 4096
    assert gemini_provider.temperature == pytest.approx(0.5)

    with pytest.raises(ChatConfigError):
        build_chat_provider(Config(chat_provider="unknown", gemini_api_key="k"))

    with pytest.raises(ChatConfigError):
        build_chat_provider(Config(chat_provider="gemini", chat_model="m", gemini_api_key=""))


async def test_fake_chat_provider_scripted_turns_and_fail_on():
    provider = make_chat(
        "fake",
        responses=[
            {
                "chunks": ["Đang ", "kiểm tra..."],
                "tool_calls": [
                    {"name": "preview_poem_settings", "arguments": {"poem": "Trăm năm"}}
                ],
                "input_tokens": 120,
                "output_tokens": 30,
                "cost_usd": 0.001,
            },
            {
                "text": "Đã tối ưu xong.",
                "input_tokens": 200,
                "output_tokens": 50,
            },
        ],
        fail_on={3: RuntimeError("boom")},
    )
    assert isinstance(provider, FakeChatProvider)

    turn1 = [
        c
        async for c in provider.stream_chat(
            [{"role": "user", "parts": [{"text": "Tối ưu bài thơ"}]}],
            system_instruction="sys",
            tools=[{"name": "preview_poem_settings"}],
        )
    ]
    assert "".join(c.delta_text for c in turn1) == "Đang kiểm tra..."
    assert turn1[0].tool_calls == []
    assert turn1[1].tool_calls == [
        ChatToolCall(
            id="call_0",
            name="preview_poem_settings",
            arguments={"poem": "Trăm năm"},
        )
    ]
    assert turn1[1].usage == {"promptTokenCount": 120, "candidatesTokenCount": 30}

    turn2 = [
        c
        async for c in provider.stream_chat(
            [{"role": "user", "parts": [{"text": "Tiếp"}]}]
        )
    ]
    assert "".join(c.delta_text for c in turn2) == "Đã tối ưu xong."
    assert turn2[0].usage == {"promptTokenCount": 200, "candidatesTokenCount": 50}
    assert len(provider.calls) == 2

    with pytest.raises(ProviderHTTPError):
        async for _ in provider.stream_chat([]):
            pass
    assert len(provider.calls) == 3


async def test_stream_chat_preserves_thought_signature_and_skips_thought_text():
    sse_lines = [
        "data: "
        + json.dumps(
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"thought": True, "text": "Internal reasoning"},
                                {
                                    "functionCall": {
                                        "id": "fc-1",
                                        "name": "get_studio_context",
                                        "args": {},
                                    },
                                    "thoughtSignature": "sig-abc-123",
                                },
                            ]
                        },
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 12},
            }
        ),
        "",
        "data: [DONE]",
        "",
    ]
    sse_body = "\n".join(sse_lines).encode("utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=sse_body,
        )

    provider = _provider(handler)
    chunks = [
        c
        async for c in provider.stream_chat(
            [{"role": "user", "parts": [{"text": "Kiểm tra giúp"}]}]
        )
    ]
    assert len(chunks) == 1
    assert chunks[0].delta_text == ""
    assert len(chunks[0].tool_calls) == 1
    tc = chunks[0].tool_calls[0]
    assert tc.id == "fc-1"
    assert tc.name == "get_studio_context"
    assert tc.thought_signature == "sig-abc-123"
    assert chunks[0].model_parts[0] == {"thought": True, "text": "Internal reasoning"}
    assert chunks[0].model_parts[1]["thoughtSignature"] == "sig-abc-123"
