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
import re
from collections.abc import Awaitable, Callable

import httpx

TRANSIENT_STATUS = {429, 500, 502, 503, 504}
FAIL_FAST_STATUS = {400, 402, 403, 404}
MAX_RETRIES = 2
MAX_RETRY_WAIT = 8.0  # giây; dài hơn = quota window, không phải lỗi tức thời


class ProviderHTTPError(RuntimeError):
    def __init__(self, status: int, message: str, body: str | None = None):
        super().__init__(message)
        self.status = status
        self.body = body


def parse_retry_delay(resp: httpx.Response) -> float:
    """Đọc `retryDelay` trong body 429, clamp 1–8 giây (Gemini không cam kết Retry-After)."""
    delay: float | None = None
    try:
        s = json.dumps(resp.json())
        m = re.search(r'"retryDelay"\s*:\s*"?([\d.]+)', s)
        if m:
            delay = float(m.group(1))
    except Exception:
        delay = None
    if delay is None:
        return 1.0
    return max(1.0, min(MAX_RETRY_WAIT, delay))


def quota_message(resp: httpx.Response) -> str | None:
    """Trả message nếu 429 là quota ngày (per day / quota_exceeded / retryDelay dài)."""
    body = resp.text or ""
    low = body.lower()
    if "per day" in low or "daily" in low or "quota_exceeded" in low:
        return body
    try:
        m = re.search(r'"retryDelay"\s*:\s*"?([\d.]+)', json.dumps(resp.json()))
        if m and float(m.group(1)) > MAX_RETRY_WAIT:
            return body
    except Exception:
        pass
    return None


async def post_with_retry(
    client: httpx.AsyncClient,
    url: str,
    payload: dict,
    headers: dict,
    *,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    max_retries: int = MAX_RETRIES,
) -> httpx.Response:
    last: ProviderHTTPError | None = None
    for attempt in range(max_retries + 1):
        try:
            resp = await client.post(url, json=payload, headers=headers)
        except httpx.TimeoutException:
            last = ProviderHTTPError(0, "timeout")
            if attempt < max_retries:
                await sleep_fn(1.0 * (2 ** attempt))
                continue
            raise last

        if resp.status_code in TRANSIENT_STATUS:
            if resp.status_code == 429:
                quota = quota_message(resp)
                if quota is not None:
                    raise ProviderHTTPError(429, quota, quota)
            last = ProviderHTTPError(resp.status_code, resp.text, resp.text)
            if attempt < max_retries:
                await sleep_fn(parse_retry_delay(resp))
                continue
            raise last

        if resp.status_code in FAIL_FAST_STATUS or resp.status_code >= 400:
            raise ProviderHTTPError(resp.status_code, resp.text, resp.text)

        return resp

    raise last if last else RuntimeError("retry exhausted")
