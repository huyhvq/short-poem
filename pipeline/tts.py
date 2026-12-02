"""Gemini direct TTS provider — Interactions API (`POST /v1beta/interactions`).

Fact nguồn: docs/research/gemini-direct-api.md (verified 2026-11-29).
- Text verbatim ở `input[].content[].text`; style ở `annotations[type=speech_metadata]`.
- Voice ở `generation_config.speech_config[].voice`.
- Unary trả WAV 24 kHz mono 16-bit -> bỏ header thành PCM canonical.
- Retry/HTTP dùng chung ở `pipeline.retry`.
"""
from __future__ import annotations

import asyncio
import base64
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from .audio import wav_bytes_to_pcm, wav_duration_s
from .constants import DEFAULT_STYLE
from .provider import TTSProvider, register_tts
from .retry import (  # re-export để `pipeline.tts.ProviderHTTPError` vẫn dùng được
    FAIL_FAST_STATUS,
    MAX_RETRIES,
    MAX_RETRY_WAIT,
    TRANSIENT_STATUS,
    ProviderHTTPError,
    SharedAsyncClientMixin,
    parse_retry_delay,
    post_with_retry,
    quota_message,
)
from .types import AudioResult, Cost, TTSCapabilities
from .usage import has_usage_tokens, usage_tokens


def estimate_cost(usage: Any, duration_s: float, pricing: dict) -> Cost:
    """Cost = usage × bảng giá; fallback audio = 25 token/giây (verified)."""
    in_tok, out_tok = usage_tokens(usage)
    tok_per_s = pricing.get("audio_tokens_per_second", 25)
    fallback_audio = False
    if out_tok == 0 and duration_s > 0:
        out_tok = int(duration_s * tok_per_s)
        fallback_audio = True
    if in_tok or out_tok:
        usd = (
            in_tok / 1e6 * pricing.get("input_usd_per_1m", 0.0)
            + out_tok / 1e6 * pricing.get("output_usd_per_1m", 0.0)
        )
        detail = {"note": "audio 25 token/giây"} if fallback_audio else {}
        return Cost(
            usd=usd,
            source="estimated-from-usage",
            input_tokens=in_tok,
            output_tokens=out_tok,
            detail=detail,
        )

    return Cost(
        usd=0.0,
        source="estimated-from-usage",
        input_tokens=0,
        output_tokens=0,
        detail={"note": "không có usage và duration"},
    )


def _attach_attempt_costs(attempts, pricing: dict) -> None:
    """Gán cost cho attempt fail nếu response lỗi có usage (không có duration)."""
    for attempt in attempts:
        if attempt.cost is None and has_usage_tokens(attempt.usage):
            attempt.cost = estimate_cost(attempt.usage, 0.0, pricing)


def extract_audio_b64(data: dict) -> str:
    """Lấy base64 audio: ưu tiên steps[].content[].data, fallback output_audio.data."""
    for step in data.get("steps", []):
        for content in step.get("content", []):
            if content.get("type") == "audio" and content.get("data"):
                return content["data"]
            if isinstance(content.get("data"), str) and content.get("data"):
                return content["data"]
    output_audio = data.get("output_audio")
    if isinstance(output_audio, dict) and output_audio.get("data"):
        return output_audio["data"]
    raise ValueError("không tìm thấy audio trong response Gemini")


class GeminiTTSProvider(SharedAsyncClientMixin, TTSProvider):
    def __init__(
        self,
        api_key: str,
        *,
        model: str = "gemini-3.8-flash-tts",
        base_url: str = "https://generativelanguage.googleapis.com",
        pricing: dict | None = None,
        style: str | None = None,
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
        self.default_style = style or DEFAULT_STYLE
        self.timeout = timeout
        self.transport = transport
        self.sleep_fn = sleep_fn
        self.capabilities = TTSCapabilities(
            supports_angle_tags=True,
            supports_caps_emphasis=True,
            supports_style=True,
            supports_voice_catalog=True,
            output_formats=("wav", "l16", "mulaw", "alaw"),
            sample_rates=(24000, 16000, 8000),
            max_prompt_tokens=8192,
            pricing=self.pricing,
        )

    async def synthesize(self, text: str, voice: str, style: str | None = None, **options) -> AudioResult:
        payload = {
            "model": self.model,
            "input": [
                {
                    "type": "user_input",
                    "content": [
                        {
                            "type": "text",
                            "text": text,
                            "annotations": [
                                {"type": "speech_metadata", "style": style or self.default_style}
                            ],
                        }
                    ],
                }
            ],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"voice": voice}]},
        }
        url = f"{self.base_url}/v1beta/interactions"
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}
        client = self._get_client(timeout=self.timeout, transport=self.transport)
        try:
            resp, attempts = await post_with_retry(
                client, url, payload, headers, sleep_fn=self.sleep_fn
            )
        except ProviderHTTPError as exc:
            _attach_attempt_costs(exc.attempts, self.pricing)
            raise

        data = resp.json()
        wav = base64.b64decode(extract_audio_b64(data))
        pcm, sample_rate, channels, sampwidth = wav_bytes_to_pcm(wav)
        duration = wav_duration_s(pcm, sample_rate, channels, sampwidth)
        # Interactions API trả `usage`; docs cũ ghi `usageMetadata`. Hỗ trợ cả hai.
        usage = data.get("usageMetadata") or data.get("usage")
        cost = estimate_cost(usage, duration, self.pricing)
        request_id = data.get("responseId") or data.get("id") or ""
        if attempts:
            _attach_attempt_costs(attempts[:-1], self.pricing)
            attempts[-1].cost = cost
            attempts[-1].request_id = request_id or attempts[-1].request_id
        return AudioResult(
            audio=pcm,
            format="pcm",
            sample_rate=sample_rate,
            channels=channels,
            sampwidth=sampwidth,
            duration_s=duration,
            cost=cost,
            request_id=request_id,
            raw=data,
            attempts=attempts,
        )


register_tts("gemini", lambda **kw: GeminiTTSProvider(**kw))
