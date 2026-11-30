"""Provider adapters cho TTS/ASR/text (ADR-0008).

Pipeline nhận instance qua registry, không import SDK trực tiếp. Phase 1 chỉ có một
implementation là Gemini direct; interface giữ để thêm provider mới không đổi pipeline.
"""
from __future__ import annotations

import abc
from collections.abc import Callable

from .types import (
    ASRCapabilities,
    AudioResult,
    TextCapabilities,
    TextResult,
    TranscriptResult,
    TTSCapabilities,
)


class TTSProvider(abc.ABC):
    capabilities: TTSCapabilities

    @abc.abstractmethod
    async def synthesize(self, text: str, voice: str, style: str | None = None, **options) -> AudioResult:
        raise NotImplementedError


class ASRProvider(abc.ABC):
    capabilities: ASRCapabilities

    @abc.abstractmethod
    async def transcribe(self, audio: bytes, sample_rate: int, language: str | None = None, **options) -> TranscriptResult:
        raise NotImplementedError


class TextProvider(abc.ABC):
    capabilities: TextCapabilities

    @abc.abstractmethod
    async def complete(self, prompt: str, **options) -> TextResult:
        raise NotImplementedError


_TTS_FACTORIES: dict[str, Callable[..., TTSProvider]] = {}
_ASR_FACTORIES: dict[str, Callable[..., ASRProvider]] = {}
_TEXT_FACTORIES: dict[str, Callable[..., TextProvider]] = {}


def register_tts(name: str, factory: Callable[..., TTSProvider]) -> None:
    _TTS_FACTORIES[name] = factory


def make_tts(name: str, **kwargs) -> TTSProvider:
    try:
        factory = _TTS_FACTORIES[name]
    except KeyError:
        raise KeyError(f"unknown TTS provider: {name!r} (đã đăng ký: {sorted(_TTS_FACTORIES)})")
    return factory(**kwargs)


def register_asr(name: str, factory: Callable[..., ASRProvider]) -> None:
    _ASR_FACTORIES[name] = factory


def available_asr() -> list[str]:
    """Tên các ASR provider đã đăng ký (dùng cho thông báo cấu hình)."""
    return sorted(_ASR_FACTORIES)


def make_asr(name: str, **kwargs) -> ASRProvider:
    try:
        factory = _ASR_FACTORIES[name]
    except KeyError:
        raise KeyError(f"unknown ASR provider: {name!r} (đã đăng ký: {sorted(_ASR_FACTORIES)})")
    return factory(**kwargs)


def register_text(name: str, factory: Callable[..., TextProvider]) -> None:
    _TEXT_FACTORIES[name] = factory


def available_text() -> list[str]:
    """Tên các text provider đã đăng ký (dùng cho thông báo cấu hình)."""
    return sorted(_TEXT_FACTORIES)


def make_text(name: str, **kwargs) -> TextProvider:
    try:
        factory = _TEXT_FACTORIES[name]
    except KeyError:
        raise KeyError(f"unknown text provider: {name!r} (đã đăng ký: {sorted(_TEXT_FACTORIES)})")
    return factory(**kwargs)
