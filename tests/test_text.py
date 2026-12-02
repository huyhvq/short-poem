"""Gemini text provider — request shape, parse, cost và retry policy chung."""

import json

import httpx
import pytest

from pipeline.config import Config
from pipeline.fakes import FakeTextProvider
from pipeline.provider import available_text, make_text
from pipeline.retry import ProviderHTTPError
from pipeline.text import (
    GeminiTextProvider,
    TextConfigError,
    build_text_provider,
    estimate_text_cost,
)

PRICING = {"input_usd_per_1m": 0.30, "output_usd_per_1m": 2.50}


async def _noop_sleep(_: float) -> None:
    return None


def _provider(handler) -> GeminiTextProvider:
    return GeminiTextProvider(
        "test-key",
        pricing=PRICING,
        transport=httpx.MockTransport(handler),
        sleep_fn=_noop_sleep,
    )


def _response(text: str = "Dẫn thơ.") -> dict:
    return {
        "candidates": [
            {"content": {"role": "model", "parts": [{"text": text}]}}
        ],
        "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20},
        "responseId": "text-1",
    }


async def test_complete_request_shape_and_parse():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json=_response("Dẫn thơ đã sinh."))

    result = await _provider(handler).complete("Hãy viết dẫn thơ.")

    assert captured["path"] == "/v1beta/models/gemini-3.5-flash-lite:generateContent"
    assert captured["headers"]["x-goog-api-key"] == "test-key"
    body = captured["body"]
    assert body["contents"] == [
        {"role": "user", "parts": [{"text": "Hãy viết dẫn thơ."}]}
    ]
    assert body["generationConfig"]["maxOutputTokens"] == 65536

    assert result.text == "Dẫn thơ đã sinh."
    assert result.request_id == "text-1"
    assert result.cost.source == "estimated-from-usage"
    assert result.cost.input_tokens == 100
    assert result.cost.output_tokens == 20
    assert result.cost.usd == pytest.approx(100 / 1e6 * 0.30 + 20 / 1e6 * 2.50)


async def test_complete_records_successful_attempt():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_response())

    result = await _provider(handler).complete("prompt")

    assert len(result.attempts) == 1
    attempt = result.attempts[0]
    assert attempt.status == 200
    assert attempt.request_id == "text-1"
    assert attempt.cost is not None
    assert attempt.cost.usd == pytest.approx(result.cost.usd)


async def test_complete_failed_attempt_attached_to_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"code": 403}})

    with pytest.raises(ProviderHTTPError) as exc_info:
        await _provider(handler).complete("prompt")

    assert exc_info.value.status == 403
    assert len(exc_info.value.attempts) == 1
    assert exc_info.value.attempts[0].status == 403


async def test_complete_retries_short_429_then_succeeds():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                429,
                json={"error": {"details": [{"retryDelay": "2s"}]}},
            )
        return httpx.Response(200, json=_response())

    result = await _provider(handler).complete("prompt")

    assert calls["n"] == 2
    assert [attempt.status for attempt in result.attempts] == [429, 200]
    assert result.attempts[0].retry_delay_s == pytest.approx(2.0)


def test_estimate_text_cost_without_usage():
    cost = estimate_text_cost(None, PRICING)
    assert cost.usd == 0.0
    assert cost.source == "estimated-from-usage"


def test_make_text_registers_fake():
    assert "fake" in available_text()
    provider = make_text("fake", text="Một câu.")
    assert isinstance(provider, FakeTextProvider)
    assert provider.capabilities.max_output_tokens == 65536


def test_build_text_provider_unknown_provider():
    config = Config(text_provider="nope", gemini_api_key="key")
    with pytest.raises(TextConfigError) as exc_info:
        build_text_provider(config)
    assert "nope" in str(exc_info.value)


def test_build_text_provider_missing_key():
    config = Config(text_provider="gemini", gemini_api_key="")
    with pytest.raises(TextConfigError) as exc_info:
        build_text_provider(config)
    assert "GEMINI_API_KEY" in str(exc_info.value)


def test_config_loads_text_defaults_and_pricing(tmp_path):
    config = Config.load(env_path=tmp_path / "missing.env")
    assert config.text_provider == "gemini"
    assert config.text_model == "gemini-3.5-flash-lite"
    assert config.text_max_output_tokens == 65536
    assert config.text_temperature is None
    assert config.text_pricing()["input_usd_per_1m"] == pytest.approx(0.30)
    assert config.text_pricing()["output_usd_per_1m"] == pytest.approx(2.50)


async def test_build_text_provider_passes_model_max_tokens_and_temperature():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "Một câu dẫn."}]}}],
                "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5},
            },
        )

    config = Config(
        gemini_api_key="test-key",
        text_provider="gemini",
        text_model="gemini-2.5-flash",
        text_max_output_tokens=512,
        text_temperature=0.3,
    )
    provider = build_text_provider(config)
    provider.transport = httpx.MockTransport(handler)
    result = await provider.complete("Gợi ý dẫn thơ")

    assert "/models/gemini-2.5-flash:generateContent" in captured["url"]
    assert captured["body"]["generationConfig"] == {
        "maxOutputTokens": 512,
        "temperature": 0.3,
    }
    assert result.text == "Một câu dẫn."
