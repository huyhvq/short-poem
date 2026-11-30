"""Dẫn thơ — gợi ý, render và retry (spec §Dẫn thơ, ADR-0005).

- `suggest_intro` chỉ gọi TextProvider, không render, không gọi TTS.
- `render_intro` gọi TTS đúng nội dung người dùng đã sửa, cùng Giọng/Style.
- `join_intro_and_poem` ghép Dẫn thơ → 0,9 giây im lặng → Bài thơ trên PCM canonical.
- `retry_intro` đọc manifest qua `JobStore`, không render lại Take.

CLI:
    python -m pipeline.intro suggest <poem.txt> --title T --author A [--fake]
    python -m pipeline.intro render <job_dir> [--text TEXT | --text-file FILE] [--fake]
    python -m pipeline.intro retry <job_dir> [--fake]
"""
from __future__ import annotations

import argparse
import asyncio
import re
import sys
from dataclasses import replace
from pathlib import Path

from . import fakes, text as _text  # noqa: F401  (đăng ký provider "fake", "gemini")
from .audio import pcm_to_wav_bytes, wav_duration_s
from .config import Config
from .jobstore import (
    JobStore,
    cost_breakdown,
    record_error,
    stage_finished,
)
from .provider import TextProvider, TTSProvider
from .retry import ProviderHTTPError
from .text import TextConfigError, build_text_provider
from .types import (
    CostLogEntry,
    TextResult,
    attempt_cost_usd,
    make_attempt_entries,
)

MAX_INTRO_WORDS = 35
MIN_INTRO_SENTENCES = 1
MAX_INTRO_SENTENCES = 3
INTRO_GAP_S = 0.9
CANONICAL_SAMPLE_RATE = 24000
CANONICAL_CHANNELS = 1
CANONICAL_SAMPWIDTH = 2

_QUOTE_MAP = str.maketrans(
    {
        "“": '"',
        "”": '"',
        "‘": "'",
        "’": "'",
        "„": '"',
        "‟": '"',
    }
)
_SENTENCE_RE = re.compile(r"[.!?…]+")


class IntroSuggestionError(RuntimeError):
    """Model trả draft Dẫn thơ vi phạm ràng buộc (độ dài/câu).

    `result` giữ kết quả text đã bill để caller vẫn báo được cost dù draft bị từ chối.
    """

    def __init__(self, message: str, *, result: TextResult | None = None):
        super().__init__(message)
        self.result = result


class IntroJobError(RuntimeError):
    """Job không thể render/retry Dẫn thơ (thiếu Take, thiếu nội dung)."""


def build_intro_prompt(poem: str, title: str = "", author: str = "") -> str:
    """Prompt tiếng Việt khoá chặt: ≤35 từ, 1–3 câu, chỉ dùng title/author/Bài thơ."""
    return "\n".join(
        [
            "Bạn viết một đoạn Dẫn thơ tiếng Việt để đọc trước Bài thơ.",
            "Yêu cầu bắt buộc:",
            "- Tối đa 35 từ, 1–3 câu.",
            "- Chỉ dùng thông tin từ tiêu đề, tác giả và nội dung Bài thơ bên dưới.",
            "- Không bịa tiểu sử, năm sinh, giải thưởng hay chi tiết ngoài Bài thơ.",
            "- Không sáo rỗng, không lời khen chung chung; giọng trang trọng, chậm rãi.",
            "- Chỉ trả về đoạn Dẫn thơ, không thêm nhãn hay giải thích.",
            f"Tiêu đề: {title or '(không có)'}",
            f"Tác giả: {author or '(không có)'}",
            "Bài thơ:",
            poem.strip(),
        ]
    )


def normalize_intro_text(text: str) -> str:
    """Gộp whitespace, đổi quote cong sang thẳng và bỏ quote bọc ngoài."""
    normalized = (text or "").translate(_QUOTE_MAP)
    normalized = " ".join(normalized.split())
    if (
        len(normalized) >= 2
        and normalized[0] in "\"'"
        and normalized[-1] == normalized[0]
    ):
        normalized = normalized[1:-1].strip()
    return normalized


def count_sentences(text: str) -> int:
    parts = [part for part in _SENTENCE_RE.split(text) if part.strip()]
    return len(parts) if parts else (1 if text.strip() else 0)


def validate_intro(text: str) -> str:
    """Chuẩn hoá rồi kiểm tra ≤35 từ và 1–3 câu; trả text đã chuẩn hoá."""
    normalized = normalize_intro_text(text)
    if not normalized:
        raise IntroSuggestionError("Dẫn thơ rỗng.")
    word_count = len(normalized.split())
    if word_count > MAX_INTRO_WORDS:
        raise IntroSuggestionError(
            f"Dẫn thơ dài {word_count} từ, vượt giới hạn {MAX_INTRO_WORDS} từ."
        )
    sentence_count = count_sentences(normalized)
    if not (MIN_INTRO_SENTENCES <= sentence_count <= MAX_INTRO_SENTENCES):
        raise IntroSuggestionError(
            f"Dẫn thơ có {sentence_count} câu, cần 1–3 câu."
        )
    return normalized


async def suggest_intro(
    text_provider: TextProvider,
    poem: str,
    *,
    title: str = "",
    author: str = "",
    **options,
) -> TextResult:
    """Gọi duy nhất TextProvider; normalize + validate draft, không render/TTS."""
    prompt = build_intro_prompt(poem, title=title, author=author)
    result = await text_provider.complete(prompt, **options)
    try:
        normalized = validate_intro(result.text)
    except IntroSuggestionError as exc:
        # Lời gọi đã được bill: giữ result để CLI/API vẫn ghi nhận cost.
        raise IntroSuggestionError(str(exc), result=result) from None
    return replace(result, text=normalized)


async def render_intro(
    tts_provider: TTSProvider,
    text: str,
    *,
    voice: str,
    style: str | None,
):
    """Gọi TTS với đúng text đã sửa và cùng Giọng/Style của Bài thơ."""
    return await tts_provider.synthesize(text, voice, style)


def silence_bytes(
    gap_s: float = INTRO_GAP_S,
    *,
    sample_rate: int = CANONICAL_SAMPLE_RATE,
    channels: int = CANONICAL_CHANNELS,
    sampwidth: int = CANONICAL_SAMPWIDTH,
) -> bytes:
    if gap_s < 0:
        raise ValueError("gap_s phải >= 0")
    if sample_rate <= 0 or channels <= 0 or sampwidth <= 0:
        raise ValueError("sample_rate/channels/sampwidth phải > 0")
    frames = int(round(gap_s * sample_rate))
    return b"\x00" * (frames * channels * sampwidth)


def pcm_duration_s(
    pcm: bytes,
    sample_rate: int = CANONICAL_SAMPLE_RATE,
    channels: int = CANONICAL_CHANNELS,
    sampwidth: int = CANONICAL_SAMPWIDTH,
) -> float:
    return wav_duration_s(pcm, sample_rate, channels, sampwidth)


def join_intro_and_poem(
    intro_pcm: bytes,
    poem_pcm: bytes,
    gap_s: float = INTRO_GAP_S,
    *,
    sample_rate: int = CANONICAL_SAMPLE_RATE,
    channels: int = CANONICAL_CHANNELS,
    sampwidth: int = CANONICAL_SAMPWIDTH,
) -> bytes:
    """Dẫn thơ → đúng `gap_s` giây im lặng → Bài thơ (PCM canonical)."""
    return (
        bytes(intro_pcm)
        + silence_bytes(
            gap_s, sample_rate=sample_rate, channels=channels, sampwidth=sampwidth
        )
        + bytes(poem_pcm)
    )


def _job_intro_context(manifest: dict, voice: str | None, style: str | None):
    takes = manifest.get("takes") or []
    take_provider = takes[0].get("provider") or {} if takes else {}
    resolved_voice = (
        voice
        or take_provider.get("voice")
        or manifest.get("voice")
        or ""
    )
    if style is None:
        style = (
            take_provider.get("style")
            if "style" in take_provider
            else manifest.get("style")
        )
    provider_name = take_provider.get("name") or manifest.get("provider") or "gemini"
    return takes, resolved_voice, style, provider_name


def _state_from_stages(manifest: dict) -> str:
    failed = {
        name
        for name, stage in manifest.get("stages", {}).items()
        if stage.get("status") == "failed"
    }
    if not failed:
        return "done" if manifest.get("takes") else "queued"
    if "intro" in failed or not manifest.get("takes"):
        return "failed"
    return "partial"


async def retry_intro(
    job_dir: Path | str,
    *,
    tts_provider: TTSProvider,
    text: str | None = None,
    voice: str | None = None,
    style: str | None = None,
    provider_name: str | None = None,
    model: str | None = None,
) -> dict:
    """Render lại Dẫn thơ từ `intro.text` đã lưu (hoặc bản sửa), giữ nguyên Takes."""
    job_dir = Path(job_dir)
    store = JobStore(job_dir)
    manifest = store.read()
    takes, voice, style, inferred_provider = _job_intro_context(
        manifest, voice, style
    )
    if not takes:
        raise IntroJobError(
            f"Job {job_dir} chưa có Take nào; hãy render Bài thơ trước rồi retry Dẫn thơ."
        )
    intro = manifest.get("intro") or {}
    intro_text = (text if text is not None else intro.get("text") or "").strip()
    if not intro_text:
        raise IntroJobError(
            "Dẫn thơ chưa có nội dung; gợi ý/sửa text rồi lưu vào manifest trước khi retry."
        )

    provider_name = provider_name or inferred_provider
    model = model or getattr(tts_provider, "model", "") or manifest.get("model") or ""
    attempt_entries: list[CostLogEntry] = []
    try:
        result = await render_intro(
            tts_provider, intro_text, voice=voice, style=style
        )
    except Exception as exc:
        attempts = list(getattr(exc, "attempts", []) or [])
        failed_attempt_cost = attempt_cost_usd(attempts, 0.0)
        attempt_entries = make_attempt_entries(
            attempts,
            stage="tts",
            provider=provider_name,
            model=model,
            voice=voice,
            error=str(exc),
        )
        store.append_cost_log(attempt_entries)

        def fail_intro(current: dict) -> dict:
            stage_finished(current, "intro", error=str(exc))
            record_error(current, "intro", exc)
            cost = current.get("cost") or {}
            current["cost"] = cost_breakdown(
                tts=float(cost.get("tts") or 0.0),
                asr=float(cost.get("asr") or 0.0),
                text=float(cost.get("text") or 0.0),
                attempt_tts=float(cost.get("attempt_tts") or 0.0)
                + failed_attempt_cost,
                attempt_asr=float(cost.get("attempt_asr") or 0.0),
                attempt_text=float(cost.get("attempt_text") or 0.0),
            )
            current["cost_usd"] = current["cost"]["cost_usd"]
            current["attempt_cost_usd"] = current["cost"]["attempt_cost_usd"]
            current["state"] = _state_from_stages(current)
            return current

        store.update(fail_intro)
        raise

    wav = pcm_to_wav_bytes(
        result.audio, result.sample_rate, result.channels, result.sampwidth
    )
    (job_dir / "intro.wav").write_bytes(wav)

    billed = result.cost.usd
    attempt_cost = attempt_cost_usd(result.attempts, billed)
    attempt_entries = make_attempt_entries(
        result.attempts,
        stage="tts",
        provider=provider_name,
        model=model,
        voice=voice,
        fallback_cost=billed,
        fallback_request_id=result.request_id,
    )

    def finish_intro(current: dict) -> dict:
        intro = current.setdefault("intro", {})
        intro.update(
            {
                "enabled": True,
                "text": intro_text,
                "audio": "intro.wav",
                "cost": billed,
                "cost_usd": billed,
                "provider": {
                    "name": provider_name,
                    "model": model,
                    "voice": voice,
                    "style": style,
                    "request_id": result.request_id,
                },
            }
        )
        stage_finished(current, "intro")
        current["errors"] = [
            error
            for error in current.get("errors", [])
            if error.get("stage") != "intro"
        ]
        cost = current.get("cost") or {}
        tts = float(cost.get("tts") or 0.0) + billed
        attempt_tts = float(cost.get("attempt_tts") or 0.0) + attempt_cost
        current["cost"] = cost_breakdown(
            tts=tts,
            asr=float(cost.get("asr") or 0.0),
            text=float(cost.get("text") or 0.0),
            attempt_tts=attempt_tts,
            attempt_asr=float(cost.get("attempt_asr") or 0.0),
            attempt_text=float(cost.get("attempt_text") or 0.0),
        )
        current["cost_usd"] = current["cost"]["cost_usd"]
        current["attempt_cost_usd"] = current["cost"]["attempt_cost_usd"]
        current["state"] = _state_from_stages(current)
        return current

    updated = store.update(finish_intro)
    store.append_cost_log(attempt_entries)
    return updated


def _read_text_arg(args) -> str | None:
    if getattr(args, "text", None) is not None:
        return args.text
    if getattr(args, "text_file", None):
        return Path(args.text_file).read_text(encoding="utf-8")
    return None


def _build_tts_provider(config: Config, *, fake: bool):
    # Import muộn để tránh vòng import render -> intro -> render.
    from .render import build_provider

    return build_provider(config, fake=fake)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="short-poem-intro", description="Dẫn thơ: gợi ý, render, retry."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_suggest = sub.add_parser("suggest", help="gợi ý draft Dẫn thơ (chỉ text provider)")
    p_suggest.add_argument("poem_file")
    p_suggest.add_argument("--title", default="")
    p_suggest.add_argument("--author", default="")
    p_suggest.add_argument("--fake", action="store_true", help="dùng FakeTextProvider")

    p_render = sub.add_parser("render", help="render Dẫn thơ cho một Job đã có Take")
    p_render.add_argument("job_dir")
    text_group = p_render.add_mutually_exclusive_group()
    text_group.add_argument("--text", default=None)
    text_group.add_argument("--text-file", default=None)
    p_render.add_argument("--fake", action="store_true", help="dùng FakeTTSProvider")

    p_retry = sub.add_parser("retry", help="retry Dẫn thơ từ intro.text đã lưu")
    p_retry.add_argument("job_dir")
    p_retry.add_argument("--fake", action="store_true", help="dùng FakeTTSProvider")

    args = parser.parse_args(argv)
    config = Config.load()

    if args.command == "suggest":
        try:
            provider = build_text_provider(config, fake=args.fake)
        except (TextConfigError, ValueError) as exc:
            sys.exit(f"Không tạo được text provider: {exc}")
        poem = Path(args.poem_file).read_text(encoding="utf-8")
        try:
            result = asyncio.run(
                suggest_intro(
                    provider, poem, title=args.title, author=args.author
                )
            )
        except IntroSuggestionError as exc:
            cost = (
                exc.result.cost.usd
                if exc.result is not None and exc.result.cost is not None
                else 0.0
            )
            sys.exit(f"Dẫn thơ không hợp lệ: {exc}\ncost_usd={cost:.6f}")
        except ProviderHTTPError as exc:
            sys.exit(f"Provider error {exc.status}: {exc}")
        print(result.text)
        cost = result.cost.usd if result.cost else 0.0
        print(f"cost_usd={cost:.6f}")
        return 0

    text = _read_text_arg(args) if args.command == "render" else None
    try:
        tts_provider = _build_tts_provider(config, fake=args.fake)
        manifest = asyncio.run(
            retry_intro(Path(args.job_dir), tts_provider=tts_provider, text=text)
        )
    except (IntroJobError, ProviderHTTPError, TextConfigError, ValueError) as exc:
        sys.exit(f"Không render được Dẫn thơ: {exc}")
    print(f"Dẫn thơ đã render ({args.command}).")
    print(f"intro_audio={manifest['intro'].get('audio')}")
    print(f"intro_cost_usd={manifest['intro'].get('cost_usd', 0.0):.6f}")
    print(f"job_state={manifest.get('state')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
