"""Đọc token usage từ response Gemini (nhiều shape qua các API/phiên bản)."""
from __future__ import annotations

from typing import Any

USAGE_TOKEN_KEYS = (
    "total_input_tokens",
    "total_output_tokens",
    "promptTokenCount",
    "candidatesTokenCount",
    "input_tokens",
    "output_tokens",
    "inputTokenCount",
    "outputTokenCount",
    "prompt_token_count",
    "candidates_token_count",
    "input_token_count",
    "output_token_count",
)


def usage_tokens(meta: Any) -> tuple[int, int]:
    """Trả (input_tokens, output_tokens); (0, 0) nếu không có usage."""
    if not meta:
        return 0, 0
    in_tok = (
        meta.get("total_input_tokens")
        or meta.get("promptTokenCount")
        or meta.get("input_tokens")
        or meta.get("inputTokenCount")
        or meta.get("prompt_token_count")
        or meta.get("input_token_count")
        or 0
    )
    out_tok = (
        meta.get("total_output_tokens")
        or meta.get("candidatesTokenCount")
        or meta.get("output_tokens")
        or meta.get("outputTokenCount")
        or meta.get("candidates_token_count")
        or meta.get("output_token_count")
        or 0
    )
    return int(in_tok), int(out_tok)


def has_usage_tokens(usage: dict) -> bool:
    return any(usage.get(key) for key in USAGE_TOKEN_KEYS)
