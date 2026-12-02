"""Retry/HTTP dùng chung cho các adapter (TTS/ASR).

Quy tắc theo spec §Failure và retry / ADR-0009:
- Transient (429, 500/502/503/504, timeout): retry tối đa 2 lần, chỉ stage đó.
- 429 quota ngày (`per day`/`quota_exceeded`, hoặc `retryDelay` > 8s): fail-fast.
- 429 ngắn: đọc `retryDelay`, clamp 1–8s.
- 400/402/403/404: fail-fast.
"""
from __future__ import annotations

import asyncio
import json
import random
import re
from collections.abc import Awaitable, Callable

import httpx

from .types import AttemptRecord

TRANSIENT_STATUS = {429, 500, 502, 503, 504}
FAIL_FAST_STATUS = {400, 402, 403, 404}
MAX_RETRIES = 2
MAX_RETRY_WAIT = 8.0  # giây; dài hơn = quota window, không phải lỗi tức thời


def jitter_delay(delay: float, *, low: float = 0.85, high: float = 1.25) -> float:
    """Thêm jitter ±20% để tránh các luồng song song đập lại 429 cùng thời điểm."""
    return max(0.5, float(delay) * random.uniform(low, high))


class SharedAsyncClientMixin:
    """Tái sử dụng `httpx.AsyncClient` trên cùng event loop (giữ TLS pool, an toàn qua nhiều `asyncio.run`)."""

    _shared_client: httpx.AsyncClient | None = None
    _shared_loop: asyncio.AbstractEventLoop | None = None

    def _get_client(
        self,
        *,
        timeout: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if (
            self._shared_client is None
            or self._shared_client.is_closed
            or self._shared_loop is not loop
        ):
            self._shared_client = httpx.AsyncClient(timeout=timeout, transport=transport)
            self._shared_loop = loop
        return self._shared_client

    async def aclose(self) -> None:
        if self._shared_client is not None and not self._shared_client.is_closed:
            await self._shared_client.aclose()
        self._shared_client = None
        self._shared_loop = None


class ProviderHTTPError(RuntimeError):
    def __init__(
        self,
        status: int,
        message: str,
        body: str | None = None,
        *,
        attempts: list[AttemptRecord] | None = None,
    ):
        super().__init__(message)
        self.status = status
        self.body = body
        self.attempts = attempts or []


def raw_retry_delay(resp: httpx.Response) -> float | None:
    """Đọc `retryDelay` gốc trong body 429, không clamp."""
    try:
        s = json.dumps(resp.json())
        m = re.search(r'"retryDelay"\s*:\s*"?([\d.]+)', s)
        if m:
            return float(m.group(1))
    except Exception:
        pass
    return None


def parse_retry_delay(resp: httpx.Response) -> float:
    """Đọc `retryDelay` trong body 429, clamp 1–8 giây (Gemini không cam kết Retry-After)."""
    delay = raw_retry_delay(resp)
    if delay is None:
        return 1.0
    return max(1.0, min(MAX_RETRY_WAIT, delay))


def quota_message(resp: httpx.Response) -> str | None:
    """Trả message nếu 429 là quota ngày (per day / quota_exceeded / retryDelay dài)."""
    body = resp.text or ""
    low = body.lower()
    if "per day" in low or "daily" in low or "quota_exceeded" in low:
        return body
    delay = raw_retry_delay(resp)
    if delay is not None and delay > MAX_RETRY_WAIT:
        return body
    return None


def _response_json(resp: httpx.Response) -> dict:
    try:
        data = resp.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _attempt_from_response(attempt: int, resp: httpx.Response) -> AttemptRecord:
    data = _response_json(resp)
    usage = data.get("usageMetadata") or data.get("usage") or {}
    request_id = data.get("responseId") or data.get("id") or ""
    return AttemptRecord(
        attempt=attempt,
        status=resp.status_code,
        request_id=str(request_id) if request_id else "",
        usage=usage if isinstance(usage, dict) else {},
        error="" if resp.status_code < 400 else (resp.text or ""),
    )


async def post_with_retry(
    client: httpx.AsyncClient,
    url: str,
    payload: dict,
    headers: dict,
    *,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    max_retries: int = MAX_RETRIES,
) -> tuple[httpx.Response, list[AttemptRecord]]:
    """Gọi provider, trả response + record của mọi attempt (kể cả fail)."""
    attempts: list[AttemptRecord] = []
    last: ProviderHTTPError | None = None
    for attempt in range(max_retries + 1):
        try:
            resp = await client.post(url, json=payload, headers=headers)
        except httpx.RequestError as exc:
            error = (
                "timeout"
                if isinstance(exc, httpx.TimeoutException)
                else f"{type(exc).__name__}: {exc}"
            )
            attempts.append(AttemptRecord(attempt=attempt, status=0, error=error))
            last = ProviderHTTPError(0, error, attempts=attempts)
            if attempt < max_retries:
                await sleep_fn(jitter_delay(1.0 * (2 ** attempt)))
                continue
            raise last

        record = _attempt_from_response(attempt, resp)
        attempts.append(record)

        if resp.status_code in TRANSIENT_STATUS:
            if resp.status_code == 429:
                raw_delay = raw_retry_delay(resp)
                if raw_delay is not None:
                    record.retry_delay_s = raw_delay
                quota = quota_message(resp)
                if quota is not None:
                    raise ProviderHTTPError(429, quota, quota, attempts=attempts)
            delay = parse_retry_delay(resp)
            record.retry_delay_s = delay
            last = ProviderHTTPError(resp.status_code, resp.text, resp.text, attempts=attempts)
            if attempt < max_retries:
                await sleep_fn(jitter_delay(delay))
                continue
            raise last

        if resp.status_code in FAIL_FAST_STATUS or resp.status_code >= 400:
            raise ProviderHTTPError(resp.status_code, resp.text, resp.text, attempts=attempts)

        return resp, attempts

    raise last if last else RuntimeError("retry exhausted")
