import base64
import json

import httpx
import pytest

from pipeline.audio import pcm_to_wav_bytes
from pipeline.tts import GeminiTTSProvider, ProviderHTTPError, estimate_cost

SAMPLE_RATE = 24000
PRICING = {"input_usd_per_1m": 0.5, "output_usd_per_1m": 9.0, "audio_tokens_per_second": 25}


def _wav_b64(duration_s: float = 0.2) -> str:
    pcm = bytes(int(duration_s * SAMPLE_RATE) * 2)
    return base64.b64encode(pcm_to_wav_bytes(pcm, SAMPLE_RATE, 1, 2)).decode()


async def _noop_sleep(_: float) -> None:
    return None


def _provider(handler) -> GeminiTTSProvider:
    return GeminiTTSProvider(
        "test-key",
        pricing=PRICING,
        transport=httpx.MockTransport(handler),
        sleep_fn=_noop_sleep,
    )


async def test_synthesize_request_shape_and_parse():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "steps": [{"content": [{"type": "audio", "data": _wav_b64(0.2)}]}],
                "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 500},
                "responseId": "req-1",
            },
        )

    result = await _provider(handler).synthesize("Xin chào", "Kore", "slow")

    assert captured["path"] == "/v1beta/interactions"
    body = captured["body"]
    assert body["model"] == "gemini-3.8-flash-tts"
    assert body["generation_config"]["speech_config"] == [{"voice": "Kore"}]
    assert body["input"][0]["content"][0]["annotations"][0]["style"] == "slow"
    assert body["input"][0]["content"][0]["text"] == "Xin chào"

    assert result.sample_rate == 24000
    assert result.channels == 1
    assert result.sampwidth == 2
    assert result.duration_s == pytest.approx(0.2, abs=0.01)
    assert result.request_id == "req-1"
    assert result.cost.source == "estimated-from-usage"
    assert result.cost.input_tokens == 10
    assert result.cost.output_tokens == 500


async def test_synthesize_parses_usage_key():
    # Interactions API thực tế trả `usage` (không phải `usageMetadata`).
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "steps": [{"content": [{"type": "audio", "data": _wav_b64(0.1)}]}],
                "usage": {"input_tokens": 10, "output_tokens": 200},
            },
        )

    result = await _provider(handler).synthesize("x", "Kore")
    assert result.cost.input_tokens == 10
    assert result.cost.output_tokens == 200


async def test_synthesize_records_successful_attempt():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "steps": [{"content": [{"type": "audio", "data": _wav_b64(0.2)}]}],
                "usage": {"total_input_tokens": 10, "total_output_tokens": 500},
                "responseId": "req-1",
            },
        )

    result = await _provider(handler).synthesize("Xin chào", "Kore")

    assert len(result.attempts) == 1
    attempt = result.attempts[0]
    assert attempt.attempt == 0
    assert attempt.status == 200
    assert attempt.request_id == "req-1"
    assert attempt.usage["total_output_tokens"] == 500
    assert attempt.cost is not None
    assert attempt.cost.usd == pytest.approx(result.cost.usd)
    assert attempt.error == ""


async def test_retry_on_429_then_success():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                429, json={"error": {"code": 429}, "details": [{"retryDelay": "2s"}]}
            )
        return httpx.Response(
            200, json={"steps": [{"content": [{"type": "audio", "data": _wav_b64(0.1)}]}]}
        )

    result = await _provider(handler).synthesize("x", "Kore")
    assert calls["n"] == 2
    assert result.duration_s == pytest.approx(0.1, abs=0.01)


async def test_attempts_include_retry_history():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                429, json={"error": {"code": 429}, "details": [{"retryDelay": "2s"}]}
            )
        return httpx.Response(
            200,
            json={
                "steps": [{"content": [{"type": "audio", "data": _wav_b64(0.1)}]}],
                "usage": {"total_input_tokens": 10, "total_output_tokens": 200},
                "responseId": "req-ok",
            },
        )

    result = await _provider(handler).synthesize("x", "Kore")

    assert [attempt.status for attempt in result.attempts] == [429, 200]
    assert result.attempts[0].error
    assert result.attempts[0].retry_delay_s == pytest.approx(2.0)
    assert result.attempts[1].request_id == "req-ok"
    assert result.attempts[1].cost is not None
    assert result.attempts[1].cost.usd == pytest.approx(result.cost.usd)


async def test_retry_applies_jitter_around_retry_delay():
    sleeps: list[float] = []
    calls = {"n": 0}

    async def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(
                429, json={"error": {"code": 429}, "details": [{"retryDelay": "2s"}]}
            )
        return httpx.Response(
            200, json={"steps": [{"content": [{"type": "audio", "data": _wav_b64(0.1)}]}]}
        )

    provider = GeminiTTSProvider(
        "test-key",
        pricing=PRICING,
        transport=httpx.MockTransport(handler),
        sleep_fn=record_sleep,
    )
    await provider.synthesize("x", "Kore")
    assert len(sleeps) == 2
    assert all(1.5 <= s <= 2.6 for s in sleeps)


async def test_failed_attempts_attached_to_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"code": 403}})

    with pytest.raises(ProviderHTTPError) as exc_info:
        await _provider(handler).synthesize("x", "Kore")

    attempts = exc_info.value.attempts
    assert len(attempts) == 1
    assert attempts[0].attempt == 0
    assert attempts[0].status == 403
    assert attempts[0].error
    assert attempts[0].cost is None


async def test_quota_attempt_keeps_raw_retry_delay():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(
            429,
            json={
                "error": {
                    "code": "quota_exceeded",
                    "details": [{"retryDelay": "120s"}],
                }
            },
        )

    with pytest.raises(ProviderHTTPError) as exc_info:
        await _provider(handler).synthesize("x", "Kore")

    assert calls["n"] == 1
    assert exc_info.value.attempts[0].retry_delay_s == pytest.approx(120.0)


async def test_failed_attempt_with_usage_gets_cost():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "error": {"code": 400},
                "usage": {"total_input_tokens": 10, "total_output_tokens": 100},
            },
        )

    with pytest.raises(ProviderHTTPError) as exc_info:
        await _provider(handler).synthesize("x", "Kore")

    attempt = exc_info.value.attempts[0]
    assert attempt.cost is not None
    assert attempt.cost.usd == pytest.approx(10 / 1e6 * 0.5 + 100 / 1e6 * 9.0)


async def test_timeout_attempts_are_recorded():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("timeout")

    with pytest.raises(ProviderHTTPError) as exc_info:
        await _provider(handler).synthesize("x", "Kore")

    assert [attempt.status for attempt in exc_info.value.attempts] == [0, 0, 0]
    assert all(attempt.error == "timeout" for attempt in exc_info.value.attempts)


async def test_retry_exhausted_attempts_are_recorded():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"code": 429}})

    with pytest.raises(ProviderHTTPError) as exc_info:
        await _provider(handler).synthesize("x", "Kore")

    assert [attempt.status for attempt in exc_info.value.attempts] == [429, 429, 429]
    assert [attempt.attempt for attempt in exc_info.value.attempts] == [0, 1, 2]


async def test_fail_fast_on_403():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(403, json={"error": {"code": 403}})

    with pytest.raises(ProviderHTTPError) as exc_info:
        await _provider(handler).synthesize("x", "Kore")
    assert exc_info.value.status == 403
    assert calls["n"] == 1


async def test_fail_fast_on_daily_quota_429():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(
            429,
            json={
                "error": {
                    "code": "too_many_requests",
                    "message": "Rate limit exceeded... 10 requests per day on Free Tier. retry in 2h",
                }
            },
        )

    with pytest.raises(ProviderHTTPError) as exc_info:
        await _provider(handler).synthesize("x", "Kore")
    assert exc_info.value.status == 429
    assert calls["n"] == 1  # quota ngày: không retry


async def test_retry_exhausted_on_repeated_429():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(429, json={"error": {"code": 429}})

    with pytest.raises(ProviderHTTPError) as exc_info:
        await _provider(handler).synthesize("x", "Kore")
    assert exc_info.value.status == 429
    assert calls["n"] == 3  # 1 lần đầu + 2 retry


def test_estimate_cost_from_usage():
    cost = estimate_cost({"promptTokenCount": 10, "candidatesTokenCount": 500}, 1.0, PRICING)
    assert cost.usd == pytest.approx(10 / 1e6 * 0.5 + 500 / 1e6 * 9.0)


def test_estimate_cost_from_live_usage_shape():
    # Interactions API thực tế trả `total_input_tokens`/`total_output_tokens`.
    cost = estimate_cost(
        {"total_input_tokens": 10, "total_output_tokens": 500},
        1.0,
        PRICING,
    )
    assert cost.input_tokens == 10
    assert cost.output_tokens == 500
    assert cost.usd == pytest.approx(10 / 1e6 * 0.5 + 500 / 1e6 * 9.0)


def test_estimate_cost_fallback_25_tokens_per_second():
    cost = estimate_cost(None, 10.0, PRICING)
    assert cost.output_tokens == 250
    assert cost.usd == pytest.approx(250 / 1e6 * 9.0)


def test_estimate_cost_falls_back_for_missing_audio_tokens():
    cost = estimate_cost({"total_input_tokens": 10}, 10.0, PRICING)
    assert cost.input_tokens == 10
    assert cost.output_tokens == 250
    assert cost.usd == pytest.approx(10 / 1e6 * 0.5 + 250 / 1e6 * 9.0)
    assert cost.detail["note"] == "audio 25 token/giây"
