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
import json
import re
import secrets
import sys
from dataclasses import replace
from pathlib import Path

from . import fakes, text as _text  # noqa: F401  (đăng ký provider "fake", "gemini")
from .audio import pcm_to_wav_bytes, wav_duration_s
from .cache import TTSCache, intro_cache_id
from .config import Config
from .constants import DEFAULT_STYLE, derive_intro_style, normalize_style_prompt
from .jobstore import (
    JobStore,
    cost_breakdown,
    infer_state,
    record_error,
    stage_finished,
)
from .provider import TextProvider, TTSProvider
from .retry import ProviderHTTPError
from .spell import clean_text_for_ear, spell_numbers
from .text import TextConfigError, build_text_provider
from .types import (
    CostLogEntry,
    TextResult,
    attempt_cost_usd,
    make_attempt_entries,
    make_cost_log_entry,
)

# Prompt yêu cầu khoảng 30–50 chữ/tiếng; giữ trần 60 từ để chừa biên nhỏ cho LLM.
MAX_INTRO_WORDS = 60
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
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


def resolve_intro_style(
    intro_style: str | None,
    poem_style: str | None,
) -> str:
    """Ưu tiên `intro_style` tường minh nếu không rỗng; ngược lại suy từ `poem_style`."""
    explicit = " ".join(str(intro_style or "").strip().split())
    if explicit:
        return explicit
    return derive_intro_style(poem_style)


def parse_intro_suggestion(
    raw_text: str,
    *,
    style: str = "",
) -> tuple[str, str]:
    """Tách `(draft, intro_style)` từ JSON trả về; fallback plain text cho mock/cũ."""
    fallback_style = derive_intro_style(style)
    cleaned = str(raw_text or "").strip()
    fence = _JSON_FENCE_RE.search(cleaned)
    candidate = fence.group(1).strip() if fence else cleaned
    if candidate.startswith("{"):
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            draft = payload.get("draft")
            if not isinstance(draft, str) or not draft.strip():
                draft = payload.get("text") or payload.get("intro") or ""
            raw_style = (
                payload.get("intro_style")
                or payload.get("style")
                or payload.get("tts_style")
                or ""
            )
            resolved_style = (
                normalize_style_prompt(str(raw_style), fallback=fallback_style)
                if isinstance(raw_style, str) and raw_style.strip()
                else fallback_style
            )
            return str(draft), resolved_style
    return raw_text, fallback_style


class IntroSuggestionError(RuntimeError):
    """Model trả draft Dẫn thơ vi phạm ràng buộc (độ dài/câu).

    `result` giữ kết quả text đã bill để caller vẫn báo được cost dù draft bị từ chối.
    """

    def __init__(self, message: str, *, result: TextResult | None = None):
        super().__init__(message)
        self.result = result


class IntroJobError(RuntimeError):
    """Job không thể render/retry Dẫn thơ (thiếu Take, thiếu nội dung)."""


INTRO_ANGLES: tuple[tuple[str, str], ...] = (
    (
        "giac_quan",
        "Mở thẳng bằng một hình ảnh, âm thanh hoặc thời khắc cụ thể gợi đúng không khí bài thơ "
        "(mưa, sương, chiều muộn, ánh đèn, khoảng lặng...), rồi dừng tự nhiên để câu thơ đầu nối tiếp. "
        "Lần này KHÔNG nhắc tên bài thơ và KHÔNG nhắc tên tác giả.",
    ),
    (
        "mot_cau_ngan",
        "Chỉ viết đúng 1 câu ngắn gọn, có độ lắng và dư âm để nối thẳng vào khoảng lặng trước bài thơ. "
        "Lần này KHÔNG nhắc tên bài thơ và KHÔNG nhắc tên tác giả.",
    ),
    (
        "cau_hoi_lung",
        "Mở bằng một câu hỏi khẽ hoặc một băn khoăn đời thường chạm đúng tứ thơ, rồi khép lại bằng một câu ngắn êm dịu "
        "mà không tự trả lời thay bài thơ. Lần này KHÔNG nhắc tên bài thơ và KHÔNG nhắc tên tác giả.",
    ),
    (
        "chi_tiet_dat",
        "Chạm nhẹ vào một hình ảnh hoặc một chữ đắt trong bài thơ mà không giải thích hay tóm tắt; "
        "nếu có Tác giả thì có thể lồng thoáng qua như một người kể chuyện thầm lặng, KHÔNG nhắc tiêu đề bài thơ.",
    ),
    (
        "tam_tinh_doi_thuong",
        "Viết như lời thì thầm với một người bạn ngồi cạnh — câu văn mộc mạc, gần gũi, không văn hoa sân khấu. "
        "Nếu có Tiêu đề thì có thể nhắc khéo ở đầu hoặc giữa câu (hoặc bỏ qua nếu thấy gượng), KHÔNG cần nhắc tác giả.",
    ),
    (
        "doi_lap_nhe",
        "Đặt cạnh nhau hai trạng thái nhỏ thật tiết chế (ồn và lặng, vội và chậm, nhớ và quên...) để tạo nền cảm xúc; "
        "chỉ giữ lại Tiêu đề hoặc Tác giả nếu lồng vào thật tự nhiên, không gượng ép.",
    ),
    (
        "nhip_ngan_dai",
        "Viết 2 câu có nhịp ngắn – dài đan xen (ví dụ một câu ngắn 5–8 chữ rồi đến một câu mềm hơn) tạo độ lắng tự nhiên. "
        "Ưu tiên không nêu cả tên bài thơ lẫn tác giả ở câu cuối; cùng lắm chỉ nhắc thoáng một thông tin ở giữa mạch văn.",
    ),
)


def build_intro_prompt(
    poem: str,
    title: str = "",
    author: str = "",
    *,
    style: str = "",
    angle: str | None = None,
) -> str:
    """Prompt tiếng Việt tạo đoạn Dẫn thơ + `intro_style` TTS tự sự tương ứng."""
    angle_map = dict(INTRO_ANGLES)
    if angle is None:
        _, angle_instruction = secrets.choice(INTRO_ANGLES)
    else:
        angle_instruction = angle_map.get(angle, angle)
    clean_poem_style = normalize_style_prompt(style, fallback=DEFAULT_STYLE)

    return "\n".join(
        [
            "Bạn là người dẫn giọng đọc thơ tinh tế, viết lời mở đầu bằng tiếng Việt mộc mạc và giàu chất văn học — "
            "nghe như lời tâm tình thật, tuyệt đối không giống văn mẫu hay giọng MC phát thanh.",
            "",
            "Bước 1 (Tư duy ngầm, không in ra):",
            "Nhận diện thể thơ, bối cảnh (cổ điển hay hiện đại), sắc thái cảm xúc và tứ thơ cốt lõi của bài thơ.",
            "",
            "Bước 2 (Viết đoạn Dẫn thơ):",
            f"- Hướng tiếp cận lần này (bắt buộc bám theo để tạo đa dạng): {angle_instruction}",
            "- Độ dài: 1 đến 3 câu ngắn gọn (giới hạn trong khoảng 30 – 50 chữ/tiếng; có thể ngắn hơn nếu hướng tiếp cận chỉ dùng 1 câu cô đọng).",
            "- Giọng điệu: Tự nhiên, đời thường mà tinh tế; điều chỉnh sắc thái linh hoạt theo tinh thần bài thơ (hoài niệm, lặng lẽ, lãng mạn hay hào sảng).",
            "- Chống rập khuôn & tránh mùi AI:",
            '  + KHÔNG khen ngợi sáo rỗng ("bài thơ tuyệt hay", "tác phẩm nổi tiếng", "những vần thơ da diết"), không tóm tắt hay giảng giải ý thơ.',
            '  + CẤM các khuôn mở đầu sáo mòn ("Có những khoảnh khắc...", "Giữa dòng đời hối hả...", "Có lẽ trong mỗi chúng ta...", "Cuộc sống đôi khi...", "Như một nốt lặng...").',
            '  + CẤM các câu kết kiểu MC radio ("Mời bạn cùng lắng nghe...", "Hãy cùng đến với...", "Sau đây là bài thơ...", "Đó là nỗi lòng...").',
            "- Xử lý Tiêu đề và Tác giả (chất liệu tuỳ chọn, KHÔNG bắt buộc nhắc):",
            "  + Không phải bài nào cũng cần đọc tên bài thơ hay tên tác giả — chỉ nhắc khi hướng tiếp cận cho phép và thật tự nhiên.",
            '  + Nếu Tiêu đề hoặc Tác giả là "(không có)": Bỏ qua tự nhiên, tuyệt đối không nhắc chữ "không có" hay tự bịa thêm.',
            "- Ràng buộc sự thật: Được phép dùng chiêm nghiệm phổ quát, nhưng tuyệt đối không bịa đặt tiểu sử, năm sáng tác, hoàn cảnh ra đời hay giải thưởng ngoài dữ liệu cung cấp.",
            "- Tối ưu cho giọng đọc: Câu văn mượt mà, ngắt nhịp tự nhiên; không dùng dấu ngoặc đơn, dấu ngoặc kép, gạch đầu dòng hay ký hiệu lạ.",
            "",
            "Bước 3 (Viết `intro_style` cho TTS đọc đoạn Dẫn thơ):",
            "- Viết bằng tiếng Anh ngắn gọn (12–25 từ) để truyền vào `speech_metadata.style` cho TTS đọc lời dẫn.",
            "- Giữ nguyên các mô tả chất giọng / vùng miền / không gian thu từ `Style đọc thơ hiện tại` (nếu có), nhưng chuyển sang lối kể chuyện/tự sự tự nhiên, gần gũi (literary narration), không dùng `recitation` hay `long pauses between lines`, đồng điệu với cảm xúc đoạn dẫn vừa viết.",
            "",
            'Đầu ra: Chỉ trả về duy nhất một JSON object hợp lệ (không markdown fence, không thêm lời giải thích) với đúng 2 key:',
            '{"draft": "<đoạn Dẫn thơ hoàn chỉnh>", "intro_style": "<TTS style tiếng Anh cho Dẫn thơ>"}',
            "",
            "Dữ liệu đầu vào:",
            f"Tiêu đề: {title or '(không có)'}",
            f"Tác giả: {author or '(không có)'}",
            f"Style đọc thơ hiện tại: {clean_poem_style}",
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
    """Chuẩn hoá rồi kiểm tra trần từ (`MAX_INTRO_WORDS`) và 1–3 câu; trả text đã chuẩn hoá."""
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


def normalize_intro_for_tts(text: str) -> tuple[str, list[str]]:
    """Chuẩn hoá Dẫn thơ cho tai nghe (lọc nhãn/tag lỗi, bung số/ngày, giữ dấu kết câu)."""
    s = normalize_intro_text(text)
    cleaned, warns = clean_text_for_ear(s)
    spelled, num_warns = spell_numbers(cleaned)
    warns.extend(num_warns)
    out = " ".join(spelled.split())
    if out and out[-1] not in ".!?…":
        out += "."
    return out, warns


async def suggest_intro(
    text_provider: TextProvider,
    poem: str,
    *,
    title: str = "",
    author: str = "",
    style: str = "",
    **options,
) -> TextResult:
    """Gọi duy nhất TextProvider; normalize + validate draft và tách `intro_style`, không render/TTS."""
    prompt = build_intro_prompt(poem, title=title, author=author, style=style)
    call_options = {"max_output_tokens": 4096, **options}
    result = await text_provider.complete(prompt, **call_options)
    raw_draft, intro_style = parse_intro_suggestion(result.text, style=style)
    try:
        normalized = validate_intro(raw_draft)
    except IntroSuggestionError as exc:
        # Lời gọi đã được bill: giữ result để CLI/API vẫn ghi nhận cost.
        raise IntroSuggestionError(str(exc), result=result) from None
    return replace(result, text=normalized, intro_style=intro_style)


async def render_intro(
    tts_provider: TTSProvider,
    text: str,
    *,
    voice: str,
    style: str | None,
):
    """Chuẩn hoá Dẫn thơ cho tai nghe rồi gọi TTS với Giọng/Style tương ứng."""
    speech, _ = normalize_intro_for_tts(text)
    return await tts_provider.synthesize(speech, voice, style)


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


async def retry_intro(
    job_dir: Path | str,
    *,
    tts_provider: TTSProvider,
    text: str | None = None,
    voice: str | None = None,
    style: str | None = None,
    intro_style: str | None = None,
    provider_name: str | None = None,
    model: str | None = None,
    cache: TTSCache | None = None,
    bypass_cache: bool = True,
) -> dict:
    """Render lại Dẫn thơ từ `intro.text` đã lưu (hoặc bản sửa), giữ nguyên Takes."""
    job_dir = Path(job_dir)
    store = JobStore(job_dir)
    manifest = store.read()
    takes, voice, poem_style, inferred_provider = _job_intro_context(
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
    clean_style = normalize_style_prompt(poem_style)
    saved_intro_style = (
        intro.get("style")
        or (intro.get("provider") or {}).get("style")
        or ""
    )
    if intro_style is not None and str(intro_style).strip():
        resolved_intro_style = resolve_intro_style(intro_style, clean_style)
    elif style is not None:
        resolved_intro_style = derive_intro_style(clean_style)
    else:
        resolved_intro_style = resolve_intro_style(saved_intro_style, clean_style)
    intro_speech, _ = normalize_intro_for_tts(intro_text)
    cid = intro_cache_id(provider_name, model, voice, resolved_intro_style, intro_speech)

    cached_hit = False
    attempt_entries: list[CostLogEntry] = []
    if cache is not None and not bypass_cache:
        cached = cache.get(cid)
        if cached is not None:
            result = cached
            cached_hit = True

    if not cached_hit:
        try:
            result = await render_intro(
                tts_provider, intro_text, voice=voice, style=resolved_intro_style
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
                current["state"] = infer_state(current)
                return current

            store.update(fail_intro)
            raise
        if cache is not None:
            cache.put(cid, result)

    wav = pcm_to_wav_bytes(
        result.audio, result.sample_rate, result.channels, result.sampwidth
    )
    (job_dir / "intro.wav").write_bytes(wav)

    billed = 0.0 if cached_hit else result.cost.usd
    attempt_cost = 0.0 if cached_hit else attempt_cost_usd(result.attempts, billed)
    if cached_hit:
        attempt_entries = [
            make_cost_log_entry(
                stage="tts",
                provider=provider_name,
                model=model,
                voice=voice,
                cached=True,
                attempt=-1,
                status=0,
                request_id=result.request_id,
            )
        ]
    else:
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
        # TTS mới ghi đè intro.wav nên xoá dấu sửa tay cũ (nếu có).
        intro.pop("manual_edit", None)
        intro.pop("duration_s", None)
        intro.update(
            {
                "enabled": True,
                "text": intro_text,
                "style": resolved_intro_style,
                "audio": "intro.wav",
                "cached": cached_hit,
                "cost": billed,
                "cost_usd": billed,
                "provider": {
                    "name": provider_name,
                    "model": model,
                    "voice": voice,
                    "style": resolved_intro_style,
                    "cached": cached_hit,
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
        current["state"] = infer_state(current)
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
