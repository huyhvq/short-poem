"""Gemini direct ASR provider — `gemini-3.5-transcribe` qua Interactions API.

Shape đã verify live 2026-11-29 (docs/research/gemini-direct-api.md):
- `input[].content[] = {type: "audio", data: <base64 wav>, mime_type: "audio/wav"}`
- `generation_config.transcription_config = {language_codes, mode: {type: "verbatim",
  timestamp_granularities: ["word"]}}`
- text ở `steps[0].content[0].text`; word timestamps ở `annotations[type=word_info]`
  với `start_offset`/`end_offset` dạng `"0.400s"`.
"""
from __future__ import annotations

import asyncio
import base64
from collections.abc import Awaitable, Callable

import httpx

from .audio import pcm_to_wav_bytes, wav_duration_s
from .provider import ASRProvider, register_asr
from .retry import ProviderHTTPError, SharedAsyncClientMixin, post_with_retry
from .types import ASRCapabilities, Cost, TranscriptResult
from .usage import has_usage_tokens, usage_tokens


def _offset_seconds(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if text.endswith("s"):
        text = text[:-1]
    try:
        return float(text)
    except ValueError:
        return None


def extract_text(data: dict) -> str:
    for step in data.get("steps", []):
        for content in step.get("content", []):
            if isinstance(content.get("text"), str) and content["text"]:
                return content["text"]
    return data.get("output_text") or ""


def extract_words(data: dict) -> list[dict]:
    words: list[dict] = []
    for step in data.get("steps", []):
        for content in step.get("content", []):
            for annotation in content.get("annotations", []) or []:
                if annotation.get("type") == "word_info":
                    words.append(
                        {
                            "text": annotation.get("text", ""),
                            "start": _offset_seconds(annotation.get("start_offset")),
                            "end": _offset_seconds(annotation.get("end_offset")),
                        }
                    )
    return words


def estimate_asr_cost(usage: dict | None, duration_s: float, pricing: dict) -> Cost:
    in_tok, out_tok = usage_tokens(usage)
    fallback_audio = False
    if in_tok == 0 and duration_s > 0:
        in_tok = int(duration_s * pricing.get("audio_tokens_per_second", 25))
        fallback_audio = True
    if in_tok or out_tok:
        usd = (
            in_tok / 1e6 * pricing.get("input_usd_per_1m", 0.0)
            + out_tok / 1e6 * pricing.get("output_usd_per_1m", 0.0)
        )
        return Cost(
            usd=usd,
            source="estimated-from-usage",
            input_tokens=in_tok,
            output_tokens=out_tok,
            detail={"note": "audio 25 token/giây"} if fallback_audio else {},
        )

    return Cost(
        usd=0.0,
        source="estimated-from-usage",
        input_tokens=0,
        output_tokens=0,
        detail={"note": "không có usage và duration"},
    )


def _attach_attempt_costs(attempts, pricing: dict) -> None:
    for attempt in attempts:
        if attempt.cost is None and has_usage_tokens(attempt.usage):
            attempt.cost = estimate_asr_cost(attempt.usage, 0.0, pricing)


class GeminiASRProvider(SharedAsyncClientMixin, ASRProvider):
    def __init__(
        self,
        api_key: str,
        *,
        model: str = "models/gemini-3.5-transcribe",
        base_url: str = "https://generativelanguage.googleapis.com",
        pricing: dict | None = None,
        language: str = "vi-VN",
        timeout: float = 180.0,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
        word_timestamps: bool = True,
    ):
        if not api_key:
            raise ValueError("GEMINI_API_KEY chưa set")
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.pricing = pricing or {}
        self.language = language
        self.timeout = timeout
        self.transport = transport
        self.sleep_fn = sleep_fn
        self.word_timestamps = word_timestamps
        self.capabilities = ASRCapabilities(
            supports_word_timestamps=word_timestamps,
            languages=("vi-VN",),
            pricing=self.pricing,
        )

    async def transcribe(self, audio: bytes, sample_rate: int, language: str | None = None, **options) -> TranscriptResult:
        channels = int(options.get("channels", 1))
        sampwidth = int(options.get("sampwidth", 2))
        wav = pcm_to_wav_bytes(audio, sample_rate, channels, sampwidth)
        payload = {
            "model": self.model,
            "input": [
                {
                    "type": "user_input",
                    "content": [
                        {
                            "type": "audio",
                            "data": base64.b64encode(wav).decode(),
                            "mime_type": "audio/wav",
                        }
                    ],
                }
            ],
            "generation_config": {
                "transcription_config": {
                    "language_codes": [language or self.language],
                    "mode": {
                        "type": "verbatim",
                        "timestamp_granularities": ["word"] if self.word_timestamps else [],
                    },
                }
            },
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
        duration = wav_duration_s(audio, sample_rate, channels, sampwidth)
        usage = data.get("usageMetadata") or data.get("usage")
        cost = estimate_asr_cost(usage, duration, self.pricing)
        request_id = data.get("responseId") or data.get("id") or ""
        if attempts:
            _attach_attempt_costs(attempts[:-1], self.pricing)
            attempts[-1].cost = cost
            attempts[-1].request_id = request_id or attempts[-1].request_id
        return TranscriptResult(
            text=extract_text(data),
            words=extract_words(data),
            cost=cost,
            request_id=request_id,
            raw=data,
            attempts=attempts,
        )


register_asr("gemini", lambda **kw: GeminiASRProvider(**kw))
