"""Domain result types dùng chung cho provider và pipeline.

Thuật ngữ theo GLOSSARY.md: Take, Văn bản đọc, Pause plan, Provider, Giọng, Style.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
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


@dataclass(frozen=True)
class ChatCapabilities:
    pricing: dict[str, Any]
    max_output_tokens: int
    supports_tools: bool = True
    supports_streaming: bool = True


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
    attempts: list[AttemptRecord] = field(default_factory=list)
    intro_style: str = ""


@dataclass
class ChatToolCall:
    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    thought_signature: str | None = None
    raw_part: dict[str, Any] | None = field(default=None, compare=False, repr=False)


@dataclass
class ChatStreamChunk:
    delta_text: str = ""
    tool_calls: list[ChatToolCall] = field(default_factory=list)
    usage: dict[str, Any] | None = None
    finish_reason: str = ""
    request_id: str = ""
    raw: dict[str, Any] = field(default_factory=dict)
    model_parts: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ChatResult:
    text: str
    tool_calls: list[ChatToolCall] = field(default_factory=list)
    cost: Cost | None = None
    request_id: str = ""
    raw: dict[str, Any] = field(default_factory=dict)
    attempts: list[AttemptRecord] = field(default_factory=list)


@dataclass
class PauseEvent:
    kind: str              # "ngat" | "nghi_dong" | "nghi_kho"
    line_index: int        # 0-based dòng trong Bài thơ
    syllable_position: int  # vị trí Tiếng sau đó có im lặng
    target_seconds: float


@dataclass(frozen=True)
class EmphasisSpan:
    """Một span **Nhấn** tường minh (ADR-0012).

    Quy ước (giữ khớp `PauseEvent`):
    - `line_index`: 0-based, đếm các **Dòng** không rỗng (dòng trống ngăn **Khổ** không tính).
    - `syllable_positions`: 1-based, vị trí **Tiếng** trong **Dòng** (Tiếng đầu = 1).
    """

    line_index: int
    syllable_positions: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        # Cho phép truyền list/set qua API cho tiện, nhưng lưu bất biến.
        object.__setattr__(self, "syllable_positions", tuple(int(p) for p in self.syllable_positions))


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
    original_text: str = ""
    emphasis_spans: tuple[EmphasisSpan, ...] = ()
    segments: tuple[str, ...] = ()


@dataclass
class TakeRecord:
    index: int
    take_id: str
    result: AudioResult
    cached: bool = False
    transcript: dict[str, Any] | None = None


@dataclass
class TakeScore:
    take_index: int
    total: float
    breakdown: dict[str, float]
    hard_fail: bool
    notes: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    unscored: bool = False


@dataclass
class CostLogEntry:
    """Một dòng trong `cost_log.jsonl` cho provider Attempt, cache hit hoặc ASR reuse.

    Dùng chung cho render (TTS) và score_job (ASR) để không mỗi nơi tự dựng dict.
    """

    stage: str
    attempt: int = 0
    status: int = 0
    request_id: str = ""
    cost_usd: float = 0.0
    cost_source: str = ""
    error: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    provider: str = ""
    model: str = ""
    voice: str = ""
    take_index: int | None = None
    take_id: str = ""
    cached: bool = False
    reused: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def make_cost_log_entry(
    stage: str,
    *,
    attempt: int = 0,
    status: int = 0,
    request_id: str = "",
    cost: Cost | None = None,
    cost_usd: float | None = None,
    error: str = "",
    usage: dict[str, Any] | None = None,
    provider: str = "",
    model: str = "",
    voice: str = "",
    take_index: int | None = None,
    take_id: str = "",
    cached: bool = False,
    reused: bool = False,
) -> CostLogEntry:
    """Factory chung: cost lấy từ `Cost` nếu có, hoặc `cost_usd` tường minh."""
    if cost_usd is None:
        cost_usd = cost.usd if cost is not None else 0.0
    return CostLogEntry(
        stage=stage,
        attempt=attempt,
        status=status,
        request_id=request_id,
        cost_usd=cost_usd,
        cost_source=cost.source if cost is not None else "",
        error=error,
        usage=dict(usage or {}),
        provider=provider,
        model=model,
        voice=voice,
        take_index=take_index,
        take_id=take_id,
        cached=cached,
        reused=reused,
    )


def make_attempt_entries(
    attempts,
    *,
    stage: str,
    provider: str,
    model: str,
    voice: str = "",
    take_index: int | None = None,
    take_id: str = "",
    fallback_cost: float = 0.0,
    fallback_request_id: str = "",
    error: str = "",
) -> list[CostLogEntry]:
    """Cost log cho mọi **Attempt**; dùng chung TTS/ASR/text (kể cả attempt fail)."""
    attempts = list(attempts or [])
    if attempts:
        return [
            make_cost_log_entry(
                stage=stage,
                provider=provider,
                model=model,
                voice=voice,
                take_index=take_index,
                take_id=take_id,
                attempt=attempt.attempt,
                status=attempt.status,
                request_id=attempt.request_id,
                cost=attempt.cost,
                error=attempt.error,
                usage=attempt.usage,
            )
            for attempt in attempts
        ]
    return [
        make_cost_log_entry(
            stage=stage,
            provider=provider,
            model=model,
            voice=voice,
            take_index=take_index,
            take_id=take_id,
            attempt=0,
            status=0 if error else 200,
            request_id=fallback_request_id,
            cost_usd=fallback_cost,
            error=error,
        )
    ]


def attempt_cost_usd(attempts, billed: float = 0.0) -> float:
    """Tổng cost của mọi Attempt; không có Attempt thì dùng cost đã bill của kết quả."""
    attempts = list(attempts or [])
    if not attempts:
        return billed
    return sum(
        attempt.cost.usd for attempt in attempts if attempt.cost is not None
    )
