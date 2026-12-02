"""Gemini direct text provider — `gemini-3.5-flash-lite` qua generateContent.

Text dùng cho gợi ý **Dẫn thơ** (spec §Dẫn thơ). Endpoint chuẩn:

    POST {base_url}/v1beta/models/{model}:generateContent
    {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
     "generationConfig": {...}}

Cost = usage × bảng giá `gemini.text` trong `presets/providers.yaml`,
`source: "estimated-from-usage"` (Gemini không trả USD).
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import asyncio

import httpx

from .provider import TextProvider, available_text, make_text, register_text
from .retry import ProviderHTTPError, SharedAsyncClientMixin, post_with_retry
from .types import Cost, TextCapabilities, TextResult
from .usage import has_usage_tokens, usage_tokens


class TextConfigError(RuntimeError):
    """Cấu hình text provider không hợp lệ; CLI thoát gọn, không in traceback."""


def extract_text(data: dict) -> str:
    """Lấy text từ `candidates[0].content.parts[*].text`."""
    candidates = data.get("candidates") or []
    if not candidates:
        return ""
    content = candidates[0].get("content") or {}
    parts = content.get("parts") or []
    return "".join(
        part["text"] for part in parts if isinstance(part.get("text"), str)
    )


def estimate_text_cost(usage: dict | None, pricing: dict) -> Cost:
    """Cost text thuần token (không có audio fallback)."""
    in_tok, out_tok = usage_tokens(usage)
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
        )
    return Cost(
        usd=0.0,
        source="estimated-from-usage",
        input_tokens=0,
        output_tokens=0,
        detail={"note": "không có usage"},
    )


def _attach_attempt_costs(attempts, pricing: dict) -> None:
    for attempt in attempts:
        if attempt.cost is None and has_usage_tokens(attempt.usage):
            attempt.cost = estimate_text_cost(attempt.usage, pricing)


class GeminiTextProvider(SharedAsyncClientMixin, TextProvider):
    def __init__(
        self,
        api_key: str,
        *,
        model: str = "gemini-3.5-flash-lite",
        base_url: str = "https://generativelanguage.googleapis.com",
        pricing: dict | None = None,
        max_output_tokens: int = 65536,
        temperature: float | None = None,
        timeout: float = 60.0,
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
        self.capabilities = TextCapabilities(
            pricing=self.pricing,
            max_output_tokens=max_output_tokens,
        )

    async def complete(self, prompt: str, **options) -> TextResult:
        generation_config: dict[str, Any] = {
            "maxOutputTokens": int(
                options.get("max_output_tokens", self.max_output_tokens)
            )
        }
        temperature = options.get("temperature", self.temperature)
        if temperature is not None:
            generation_config["temperature"] = float(temperature)
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": generation_config,
        }
        url = f"{self.base_url}/v1beta/models/{self.model}:generateContent"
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
        usage = data.get("usageMetadata") or data.get("usage")
        cost = estimate_text_cost(usage, self.pricing)
        request_id = data.get("responseId") or data.get("id") or ""
        if attempts:
            _attach_attempt_costs(attempts[:-1], self.pricing)
            attempts[-1].cost = cost
            attempts[-1].request_id = request_id or attempts[-1].request_id
        return TextResult(
            text=extract_text(data),
            cost=cost,
            request_id=request_id,
            raw=data,
            attempts=attempts,
        )


def build_text_provider(config, *, fake: bool = False) -> TextProvider:
    """Tạo TextProvider từ Config; lỗi cấu hình thành `TextConfigError` thân thiện."""
    if fake:
        from . import fakes  # noqa: F401  (đăng ký provider "fake")

        return make_text("fake")
    name = (getattr(config, "text_provider", "") or "").strip()
    if name != "gemini":
        supported = ", ".join(available_text()) or "gemini"
        raise TextConfigError(
            f'Text provider "{name}" chưa hỗ trợ. Hiện có: {supported}.'
        )
    model = (getattr(config, "text_model", "") or "").strip()
    if not model:
        raise TextConfigError(
            "TEXT_MODEL chưa set; set TEXT_MODEL trong .env hoặc biến môi trường."
        )
    api_key = getattr(config, "gemini_api_key", "")
    if not api_key:
        raise TextConfigError(
            "GEMINI_API_KEY chưa set; set GEMINI_API_KEY trong .env hoặc biến môi trường."
        )
    try:
        return make_text(
            "gemini",
            api_key=api_key,
            model=model,
            base_url=config.gemini_base_url(),
            pricing=config.text_pricing(),
            max_output_tokens=int(getattr(config, "text_max_output_tokens", 65536)),
            temperature=getattr(config, "text_temperature", None),
        )
    except KeyError as exc:  # pragma: no cover - "gemini" luôn được đăng ký khi import
        raise TextConfigError(str(exc)) from None


register_text("gemini", lambda **kw: GeminiTextProvider(**kw))
