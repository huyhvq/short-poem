"""FakeTTSProvider — TTS giả cho test, không gọi mạng.

Dùng ở test pipeline/CLI và có thể chạy `--fake` để thử luồng normalize → takes → manifest.
"""
from __future__ import annotations

from .provider import (
    ASRProvider,
    TextProvider,
    TTSProvider,
    register_asr,
    register_text,
    register_tts,
)
from .retry import ProviderHTTPError
from .types import (
    ASRCapabilities,
    AttemptRecord,
    AudioResult,
    Cost,
    TextCapabilities,
    TextResult,
    TranscriptResult,
    TTSCapabilities,
)


def _raise_failure(exc: Exception) -> None:
    """Raise một ProviderHTTPError mới, không mutate exception gốc trong fail_on."""
    status = int(getattr(exc, "status", 0) or 0)
    error = str(exc)
    attempts = list(getattr(exc, "attempts", []) or [])
    if not attempts:
        attempts = [AttemptRecord(attempt=0, status=status, error=error)]
    raised = ProviderHTTPError(status, error, getattr(exc, "body", None), attempts=attempts)
    raise raised


class FakeTTSProvider(TTSProvider):
    def __init__(
        self,
        *,
        duration_s: float = 2.0,
        sample_rate: int = 24000,
        cost_usd: float = 0.001,
        fail_on: dict[int, Exception] | None = None,
    ):
        self.duration_s = duration_s
        self.sample_rate = sample_rate
        self.cost_usd = cost_usd
        self.fail_on = fail_on or {}
        self.calls: list[tuple[str, str, str | None]] = []
        self.capabilities = TTSCapabilities(
            supports_angle_tags=True,
            supports_caps_emphasis=True,
            supports_style=True,
            supports_voice_catalog=True,
            output_formats=("wav",),
            sample_rates=(sample_rate,),
            max_prompt_tokens=8192,
            pricing={"output_usd_per_1m": 9.0, "audio_tokens_per_second": 25},
        )

    async def synthesize(self, text: str, voice: str, style: str | None = None, **options) -> AudioResult:
        self.calls.append((text, voice, style))
        call_no = len(self.calls)
        if call_no in self.fail_on:
            _raise_failure(self.fail_on[call_no])
        n_frames = int(self.duration_s * self.sample_rate)
        pcm = bytes(n_frames * 2)  # im lặng, mono 16-bit
        cost = Cost(
            usd=self.cost_usd,
            source="estimated-from-usage",
            output_tokens=int(self.duration_s * 25),
        )
        return AudioResult(
            audio=pcm,
            format="pcm",
            sample_rate=self.sample_rate,
            channels=1,
            sampwidth=2,
            duration_s=self.duration_s,
            cost=cost,
            request_id=f"fake-{call_no}",
            attempts=[
                AttemptRecord(
                    attempt=0,
                    status=200,
                    request_id=f"fake-{call_no}",
                    usage={"total_output_tokens": int(self.duration_s * 25)},
                    cost=cost,
                )
            ],
        )


class FakeASRProvider(ASRProvider):
    """ASR giả cho test: trả transcript/words cấu hình sẵn, không gọi mạng."""

    def __init__(
        self,
        *,
        transcript: str = "",
        words: list[dict] | None = None,
        cost_usd: float = 0.001,
        fail_on: dict[int, Exception] | None = None,
    ):
        self.transcript = transcript
        self.words = words or []
        self.cost_usd = cost_usd
        self.fail_on = fail_on or {}
        self.calls: list[tuple[int, int]] = []
        self.capabilities = ASRCapabilities(
            supports_word_timestamps=True,
            languages=("vi-VN",),
            pricing={"input_usd_per_1m": 2.0, "output_usd_per_1m": 12.0},
        )

    async def transcribe(self, audio: bytes, sample_rate: int, language: str | None = None, **options) -> TranscriptResult:
        self.calls.append((len(audio), sample_rate))
        call_no = len(self.calls)
        if call_no in self.fail_on:
            _raise_failure(self.fail_on[call_no])
        cost = Cost(usd=self.cost_usd, source="estimated-from-usage")
        return TranscriptResult(
            text=self.transcript,
            words=list(self.words),
            cost=cost,
            request_id=f"fake-asr-{call_no}",
            attempts=[
                AttemptRecord(
                    attempt=0,
                    status=200,
                    request_id=f"fake-asr-{call_no}",
                    cost=cost,
                )
            ],
        )


class FakeTextProvider(TextProvider):
    """Text giả cho test: trả draft cấu hình sẵn, không gọi mạng."""

    def __init__(
        self,
        *,
        text: str = "Dẫn thơ: một khoảnh khắc lặng lẽ trước khi bài thơ bắt đầu.",
        cost_usd: float = 0.0001,
        fail_on: dict[int, Exception] | None = None,
    ):
        self.text = text
        self.cost_usd = cost_usd
        self.fail_on = fail_on or {}
        self.calls: list[str] = []
        self.name = "fake"
        self.model = "fake-text-model"
        self.capabilities = TextCapabilities(
            pricing={"input_usd_per_1m": 0.30, "output_usd_per_1m": 2.50},
            max_output_tokens=65536,
        )

    async def complete(self, prompt: str, **options) -> TextResult:
        self.calls.append(prompt)
        call_no = len(self.calls)
        if call_no in self.fail_on:
            _raise_failure(self.fail_on[call_no])
        cost = Cost(usd=self.cost_usd, source="estimated-from-usage")
        return TextResult(
            text=self.text,
            cost=cost,
            request_id=f"fake-text-{call_no}",
            attempts=[
                AttemptRecord(
                    attempt=0,
                    status=200,
                    request_id=f"fake-text-{call_no}",
                    cost=cost,
                )
            ],
        )


register_tts("fake", lambda **kw: FakeTTSProvider(**kw))
register_asr("fake", lambda **kw: FakeASRProvider(**kw))
register_text("fake", lambda **kw: FakeTextProvider(**kw))
