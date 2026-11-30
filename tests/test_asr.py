import base64
import json

import httpx
import pytest

from pipeline.asr import GeminiASRProvider
from pipeline.retry import ProviderHTTPError

SAMPLE_RATE = 24000
PRICING = {"input_usd_per_1m": 2.0, "output_usd_per_1m": 12.0, "audio_tokens_per_second": 25}


async def _noop_sleep(_: float) -> None:
    return None


def _provider(handler) -> GeminiASRProvider:
    return GeminiASRProvider(
        "test-key",
        pricing=PRICING,
        transport=httpx.MockTransport(handler),
        sleep_fn=_noop_sleep,
    )


async def test_transcribe_request_shape_and_parse():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "steps": [
                    {
                        "content": [
                            {
                                "text": "trăm năm trong cõi người ta",
                                "annotations": [
                                    {
                                        "type": "word_info",
                                        "text": "trăm",
                                        "start_offset": "0s",
                                        "end_offset": "0.400s",
                                    },
                                    {
                                        "type": "word_info",
                                        "text": "năm",
                                        "start_offset": "0.400s",
                                        "end_offset": "0.800s",
                                    },
                                ],
                            }
                        ]
                    }
                ],
                "usage": {"total_input_tokens": 515, "total_output_tokens": 42},
                "id": "asr-1",
            },
        )

    # 0.5s PCM im lặng
    pcm = bytes(int(0.5 * SAMPLE_RATE) * 2)
    result = await _provider(handler).transcribe(pcm, SAMPLE_RATE)

    assert captured["path"] == "/v1beta/interactions"
    body = captured["body"]
    assert body["model"] == "models/gemini-3.5-transcribe"
    audio = body["input"][0]["content"][0]
    assert audio["type"] == "audio"
    assert audio["mime_type"] == "audio/wav"
    # data là WAV hợp lệ
    assert base64.b64decode(audio["data"])[:4] == b"RIFF"
    tc = body["generation_config"]["transcription_config"]
    assert tc["language_codes"] == ["vi-VN"]
    assert tc["mode"]["type"] == "verbatim"
    assert tc["mode"]["timestamp_granularities"] == ["word"]

    assert result.text == "trăm năm trong cõi người ta"
    assert result.words == [
        {"text": "trăm", "start": 0.0, "end": 0.4},
        {"text": "năm", "start": 0.4, "end": 0.8},
    ]
    assert result.request_id == "asr-1"
    assert result.cost.input_tokens == 515
    assert result.cost.output_tokens == 42


async def test_transcribe_records_successful_attempt():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "steps": [{"content": [{"text": "trăm năm", "annotations": []}]}],
                "usage": {"total_input_tokens": 515, "total_output_tokens": 42},
                "id": "asr-1",
            },
        )

    result = await _provider(handler).transcribe(bytes(1000), SAMPLE_RATE)

    assert len(result.attempts) == 1
    attempt = result.attempts[0]
    assert attempt.status == 200
    assert attempt.request_id == "asr-1"
    assert attempt.usage["total_input_tokens"] == 515
    assert attempt.cost is not None
    assert attempt.cost.usd == pytest.approx(result.cost.usd)


async def test_transcribe_failed_attempt_attached_to_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"code": 403}})

    with pytest.raises(ProviderHTTPError) as exc_info:
        await _provider(handler).transcribe(bytes(1000), SAMPLE_RATE)

    assert len(exc_info.value.attempts) == 1
    assert exc_info.value.attempts[0].status == 403
    assert exc_info.value.attempts[0].error


async def test_transcribe_fail_fast_on_403():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(403, json={"error": {"code": 403}})

    with pytest.raises(ProviderHTTPError) as exc_info:
        await _provider(handler).transcribe(bytes(1000), SAMPLE_RATE)
    assert exc_info.value.status == 403
    assert calls["n"] == 1


async def test_transcribe_retries_short_429_then_succeeds():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                429,
                json={
                    "error": {
                        "code": 429,
                        "status": "RESOURCE_EXHAUSTED",
                        "message": "rate limit",
                        "details": [{"retryDelay": "2s"}],
                    }
                },
            )
        return httpx.Response(
            200,
            json={"steps": [{"content": [{"text": "trăm năm", "annotations": []}]}]},
        )

    result = await _provider(handler).transcribe(bytes(1000), SAMPLE_RATE)

    assert calls["n"] == 2
    assert result.text == "trăm năm"
    assert [attempt.status for attempt in result.attempts] == [429, 200]
    assert result.attempts[0].retry_delay_s == pytest.approx(2.0)


async def test_transcribe_fail_fast_on_daily_quota_429():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(
            429,
            json={
                "error": {
                    "code": 429,
                    "status": "RESOURCE_EXHAUSTED",
                    "message": "Quota exceeded for quota metric 'Generate requests per day'.",
                }
            },
        )

    with pytest.raises(ProviderHTTPError) as exc_info:
        await _provider(handler).transcribe(bytes(1000), SAMPLE_RATE)

    assert exc_info.value.status == 429
    assert "per day" in str(exc_info.value).lower()
    assert calls["n"] == 1


async def test_transcribe_fail_fast_on_429_with_long_retry_delay():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(
            429,
            json={
                "error": {
                    "code": 429,
                    "status": "RESOURCE_EXHAUSTED",
                    "details": [{"retryDelay": "60s"}],
                }
            },
        )

    with pytest.raises(ProviderHTTPError) as exc_info:
        await _provider(handler).transcribe(bytes(1000), SAMPLE_RATE)

    assert exc_info.value.status == 429
    assert calls["n"] == 1
