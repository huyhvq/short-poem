"""Domain result types dùng chung cho provider và pipeline.

Thuật ngữ theo GLOSSARY.md: Take, Văn bản đọc, Pause plan, Provider, Giọng, Style.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class TTSCapabilities:
    supports_angle_tags: bool
    supports_caps_emphasis: bool
    supports_style: bool
    supports_voice_catalog: bool
    output_formats: tuple[str, ...]
    sample_rates: tuple[int, ...]
    max_prompt_tokens: int
    pricing: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ASRCapabilities:
    supports_word_timestamps: bool
    languages: tuple[str, ...]
    pricing: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TextCapabilities:
    pricing: dict[str, Any]
    max_output_tokens: int


@dataclass
class Cost:
    usd: float
    source: str  # "estimated-from-usage" (Gemini không trả USD)
    input_tokens: int = 0
    output_tokens: int = 0
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class AttemptRecord:
    """Một lần gọi provider (kể cả fail), dùng cho cost log của Job."""

    attempt: int
    status: int  # HTTP status; 0 = timeout
    request_id: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    cost: Cost | None = None
    error: str = ""
    retry_delay_s: float | None = None


@dataclass
class AudioResult:
    audio: bytes          # PCM canonical 24 kHz mono s16le (đã bỏ header WAV)
    format: str           # "pcm"
    sample_rate: int
    channels: int
    sampwidth: int
    duration_s: float
    cost: Cost
    request_id: str = ""
    raw: dict[str, Any] = field(default_factory=dict)
    attempts: list[AttemptRecord] = field(default_factory=list)


@dataclass
class TranscriptResult:
    text: str
    cost: Cost | None = None
    request_id: str = ""
    words: list[dict] = field(default_factory=list)  # {text, start, end}
    raw: dict[str, Any] = field(default_factory=dict)
    attempts: list[AttemptRecord] = field(default_factory=list)


@dataclass
class TextResult:
    text: str
    cost: Cost | None = None
    request_id: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class PauseEvent:
    kind: str              # "ngat" | "nghi_dong" | "nghi_kho"
    line_index: int        # 0-based dòng trong Bài thơ
    syllable_position: int  # vị trí Tiếng sau đó có im lặng
    target_seconds: float


@dataclass
class LineInfo:
    original: str
    syllables: int
    stanza_index: int


@dataclass
class NormalizeResult:
    speech_text: str
    pause_plan: list[PauseEvent]
    lines: list[LineInfo]
    meter: str              # "luc_bat" | "that_ngon" | "tu_do"
    syllable_counts: list[int]
    estimated_duration_s: float
    warnings: list[str] = field(default_factory=list)
    required_capabilities: tuple[str, ...] = ("angle_tags", "caps_emphasis")


@dataclass
class TakeRecord:
    index: int
    take_id: str
    result: AudioResult
    cached: bool = False


@dataclass
class TakeScore:
    take_index: int
    total: float
    breakdown: dict[str, float]
    hard_fail: bool
    notes: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    unscored: bool = False
