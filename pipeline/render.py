"""M1 render — normalize → N Take qua TTS provider → take WAV + speech_text + manifest.

CLI: `python -m pipeline.render <poem.txt> --takes 3 [--fake]`
"""
from __future__ import annotations

import argparse
import asyncio
import secrets
import sys
from dataclasses import asdict
from pathlib import Path

from . import fakes, tts  # noqa: F401  (đăng ký provider "fake", "gemini")
from .audio import pcm_to_wav_bytes
from .cache import TTSCache, take_id
from .config import Config
from .intro import IntroJobError, render_intro
from .jobstore import (
    JobStore,
    cost_breakdown,
    new_manifest,
    record_error,
    stage_finished,
    stage_running,
)
from .normalize import normalize
from .provider import TTSProvider, make_tts
from .tts import ProviderHTTPError
from .types import (
    CostLogEntry,
    TakeRecord,
    attempt_cost_usd,
    make_attempt_entries,
    make_cost_log_entry,
)


def provider_error_message(exc: ProviderHTTPError) -> str:
    """Thông báo thân thiện cho lỗi provider thay vì traceback thô."""
    if exc.status == 402:
        return (
            "402 payment_required: prepay credit đã cạn. "
            "Nạp thêm tại https://ai.studio/projects rồi chạy lại."
        )
    if exc.status == 403:
        return f"403 permission_denied: kiểm tra GEMINI_API_KEY/billing. {exc}"
    if exc.status == 404:
        return f"404 not_found: model/endpoint không tồn tại. {exc}"
    if exc.status == 429:
        return f"429 quota/rate limit: {exc}"
    if exc.status == 0:
        return f"Timeout: {exc}"
    return f"Provider error {exc.status}: {exc}"


def build_provider(config: Config, *, fake: bool = False) -> TTSProvider:
    if fake:
        return make_tts("fake")
    name = config.tts_provider
    if name == "gemini":
        return make_tts(
            "gemini",
            api_key=config.gemini_api_key,
            model=config.tts_model,
            base_url=config.gemini_base_url(),
            pricing=config.tts_pricing(),
            style=config.tts_style,
        )
    raise KeyError(f"TTS provider chưa hỗ trợ: {name!r}")


async def render_takes(
    provider: TTSProvider,
    speech_text: str,
    *,
    voice: str,
    style: str | None,
    takes: int,
    concurrency: int,
    cache: TTSCache | None,
    run_nonce: str,
    provider_name: str,
    model: str,
    cost_log: list[CostLogEntry] | None = None,
    start_index: int = 0,
) -> list[TakeRecord]:
    """Render `takes` Take; `start_index` giữ index/cache id khớp Job khi append.

    `TakeRecord.index` vẫn là index trong batch (0..takes-1); `start_index` chỉ
    dùng cho `take_id` và cost log để khớp vị trí Take thật trong manifest.
    """
    sem = asyncio.Semaphore(max(1, concurrency))

    async def one(index: int) -> TakeRecord:
        async with sem:
            manifest_index = start_index + index
            tid = take_id(
                provider_name, model, voice, style, speech_text, {}, manifest_index, run_nonce
            )
            common = {
                "stage": "tts",
                "provider": provider_name,
                "model": model,
                "voice": voice,
                "take_index": manifest_index,
                "take_id": tid,
            }
            if cache is not None:
                cached = cache.get(tid)
                if cached is not None:
                    if cost_log is not None:
                        cost_log.append(
                            make_cost_log_entry(
                                stage="tts",
                                provider=provider_name,
                                model=model,
                                voice=voice,
                                take_index=manifest_index,
                                take_id=tid,
                                cached=True,
                                attempt=-1,
                                status=0,
                                request_id=cached.request_id,
                            )
                        )
                    return TakeRecord(index, tid, cached, cached=True)
            try:
                result = await provider.synthesize(speech_text, voice, style)
            except Exception as exc:
                if cost_log is not None:
                    attempts = getattr(exc, "attempts", []) or []
                    cost_log.extend(
                        make_attempt_entries(attempts, error=str(exc), **common)
                    )
                raise
            if cache is not None:
                cache.put(tid, result)
            if cost_log is not None:
                cost_log.extend(
                    make_attempt_entries(
                        result.attempts,
                        fallback_cost=result.cost.usd,
                        fallback_request_id=result.request_id,
                        **common,
                    )
                )
            return TakeRecord(index, tid, result, cached=False)

    results = await asyncio.gather(*(one(i) for i in range(takes)), return_exceptions=True)
    records: list[TakeRecord] = []
    for result in results:
        if isinstance(result, BaseException):
            raise result
        records.append(result)
    return records


def take_costs(record: TakeRecord) -> tuple[float, float]:
    """(billed, attempt_cost) của một **Take**; cache hit không tính tiền lại (ADR-0001)."""
    if record.cached:
        return 0.0, 0.0
    billed = record.result.cost.usd
    attempt_cost = (
        sum(
            attempt.cost.usd
            for attempt in record.result.attempts
            if attempt.cost is not None
        )
        if record.result.attempts
        else billed
    )
    return billed, attempt_cost


def write_take_wav(job_dir: Path | str, index: int, record: TakeRecord) -> None:
    """Ghi WAV export của Take tại đúng `index` (0-based) trong Job."""
    job_dir = Path(job_dir)
    wav = pcm_to_wav_bytes(
        record.result.audio,
        record.result.sample_rate,
        record.result.channels,
        record.result.sampwidth,
    )
    (job_dir / f"take{index + 1}.wav").write_bytes(wav)


def take_manifest_entry(
    record: TakeRecord,
    *,
    index: int,
    provider_name: str,
    model: str,
    voice: str,
    style: str | None,
) -> dict:
    """Field manifest v2 cho một **Take**; dùng chung render và append."""
    billed, attempt_cost = take_costs(record)
    return {
        "index": index,
        "take_id": record.take_id,
        "audio": f"take{index + 1}.wav",
        "cached": record.cached,
        "duration_s": record.result.duration_s,
        "provider": {
            "name": provider_name,
            "model": model,
            "voice": voice,
            "style": style,
            "request_id": record.result.request_id,
            "cached": record.cached,
        },
        "cost_usd": billed,
        "attempt_cost_usd": attempt_cost,
        "original_cost_usd": record.result.cost.usd,
        "cost_source": record.result.cost.source,
        "request_id": record.result.request_id,
        "attempts": [asdict(attempt) for attempt in record.result.attempts],
        "transcript": None,
        "score": None,
        "selected": False,
    }


async def _run_intro_stage(
    *,
    store: JobStore,
    job_dir: Path,
    tts_provider: TTSProvider,
    voice: str,
    style: str | None,
    provider_name: str,
    model: str,
    intro_state: dict,
) -> None:
    """Sinh Dẫn thơ từ text người dùng đã sửa; lỗi ghi vào stage intro, không ném ra."""
    entries: list[CostLogEntry] = []
    text_value = intro_state["text"]
    try:
        if not text_value:
            raise IntroJobError(
                "Dẫn thơ bật nhưng chưa có nội dung; hãy gợi ý hoặc nhập text."
            )
        try:
            audio = await render_intro(
                tts_provider, text_value, voice=voice, style=style
            )
        except Exception as exc:  # noqa: BLE001 - ghi cost attempt rồi báo intro lỗi
            attempts = list(getattr(exc, "attempts", []) or [])
            entries.extend(
                make_attempt_entries(
                    attempts,
                    stage="tts",
                    provider=provider_name,
                    model=model,
                    voice=voice,
                    error=str(exc),
                )
            )
            intro_state["attempt_tts"] += attempt_cost_usd(attempts, 0.0)
            raise

        (job_dir / "intro.wav").write_bytes(
            pcm_to_wav_bytes(
                audio.audio, audio.sample_rate, audio.channels, audio.sampwidth
            )
        )
        billed = audio.cost.usd
        attempt_cost = attempt_cost_usd(audio.attempts, billed)
        intro_state["cost_tts"] += billed
        intro_state["attempt_tts"] += attempt_cost
        entries.extend(
            make_attempt_entries(
                audio.attempts,
                stage="tts",
                provider=provider_name,
                model=model,
                voice=voice,
                fallback_cost=billed,
                fallback_request_id=audio.request_id,
            )
        )
        intro_payload = {
            "enabled": True,
            "text": text_value,
            "audio": "intro.wav",
            "cost": billed,
            "cost_usd": billed,
            "provider": {
                "name": provider_name,
                "model": model,
                "voice": voice,
                "style": style,
                "request_id": audio.request_id,
            },
        }

        def finish_intro(current: dict) -> dict:
            stage_finished(current, "intro")
            current["intro"] = intro_payload
            stage_running(current, "takes")
            current["state"] = "running"
            return current

        store.update(finish_intro)
    except Exception as exc:  # noqa: BLE001 - Dẫn thơ lỗi: Job failed nhưng giữ Takes
        intro_state["failed"] = True

        def fail_intro(current: dict) -> dict:
            stage_finished(current, "intro", error=str(exc))
            record_error(current, "intro", exc)
            intro = dict(current.get("intro") or {})
            intro["enabled"] = True
            intro["text"] = intro_state["text"]
            current["intro"] = intro
            stage_running(current, "takes")
            current["state"] = "running"
            return current

        store.update(fail_intro)
        store.append_cost_log(entries)
    else:
        store.append_cost_log(entries)


async def run_job(
    poem_text: str,
    *,
    provider: TTSProvider,
    voice: str,
    style: str | None,
    takes: int,
    job_dir: Path,
    title: str = "",
    author: str = "",
    cache: TTSCache | None = None,
    run_nonce: str | None = None,
    provider_name: str = "gemini",
    model: str = "gemini-3.8-flash-tts",
    concurrency: int = 2,
    intro_enabled: bool = False,
    intro_text: str | None = None,
    rhythm=None,
    manifest_extra: dict | None = None,
):
    job_dir = Path(job_dir)
    store = JobStore(job_dir)
    run_nonce = run_nonce or secrets.token_hex(8)

    # Rerun cùng job_dir giữ created_at nhưng reset manifest của lần render mới.
    existing = store.read() if store.exists else None
    manifest = new_manifest(
        job_dir.name,
        title=title,
        author=author,
        created_at=existing["created_at"] if existing else None,
        provider=provider_name,
        model=model,
        voice=voice,
        style=style,
        run_nonce=run_nonce,
        warnings=[],
    )
    # Metadata do API truyền vào phải sống sót qua reset manifest của lần render mới.
    if manifest_extra:
        manifest.update(manifest_extra)
    manifest["state"] = "running"
    stage_running(manifest, "normalize")
    store.write(manifest)

    try:
        norm = normalize(
            poem_text,
            title=title,
            author=author,
            capabilities=provider.capabilities,
            rhythm=rhythm,
        )
    except Exception as exc:
        def fail_normalize(current: dict) -> dict:
            stage_finished(current, "normalize", error=str(exc))
            current["state"] = "failed"
            record_error(current, "normalize", exc)
            return current

        store.update(fail_normalize)
        raise

    store.write_text("speech_text.txt", norm.speech_text)
    store.write_json("pause_plan.json", [asdict(p) for p in norm.pause_plan])

    def finish_normalize(current: dict) -> dict:
        current.update(
            {
                "meter": norm.meter,
                "syllable_counts": norm.syllable_counts,
                "speech_text": norm.speech_text,
                "warnings": norm.warnings,
            }
        )
        stage_finished(current, "normalize")
        if intro_enabled:
            stage_running(current, "intro")
        else:
            stage_running(current, "takes")
        current["state"] = "running"
        return current

    store.update(finish_normalize)

    # Stage intro chạy trước Takes; lỗi intro KHÔNG chặn Takes (ADR-0005).
    intro_state = {
        "failed": False,
        "text": (intro_text or "").strip(),
        "cost_tts": 0.0,
        "attempt_tts": 0.0,
    }
    if intro_enabled:
        await _run_intro_stage(
            store=store,
            job_dir=job_dir,
            tts_provider=provider,
            voice=voice,
            style=style,
            provider_name=provider_name,
            model=model,
            intro_state=intro_state,
        )

    cost_log: list[CostLogEntry] = []
    try:
        records = await render_takes(
            provider,
            norm.speech_text,
            voice=voice,
            style=style,
            takes=takes,
            concurrency=concurrency,
            cache=cache,
            run_nonce=run_nonce,
            provider_name=provider_name,
            model=model,
            cost_log=cost_log,
        )
    except Exception as exc:
        # Attempt fail vẫn phải nằm trong cost log (spec §Cost meter).
        store.append_cost_log(cost_log)

        def fail_takes(current: dict) -> dict:
            stage_finished(current, "takes", error=str(exc))
            current["state"] = "failed"
            record_error(current, "takes", exc)
            return current

        store.update(fail_takes)
        raise

    store.append_cost_log(cost_log)

    takes_meta = []
    for record in records:
        write_take_wav(job_dir, record.index, record)
        # Cache hit không tính tiền lại (ADR-0001). Retry không làm tăng cost của Take;
        # cost thực của mọi attempt nằm ở attempt_cost_usd + cost_log.
        takes_meta.append(
            take_manifest_entry(
                record,
                index=record.index,
                provider_name=provider_name,
                model=model,
                voice=voice,
                style=style,
            )
        )

    total_cost = sum(take["cost_usd"] for take in takes_meta)
    attempt_cost = sum(take["attempt_cost_usd"] for take in takes_meta)
    cost = cost_breakdown(
        tts=total_cost + intro_state["cost_tts"],
        attempt_tts=attempt_cost + intro_state["attempt_tts"],
    )

    def finish_takes(current: dict) -> dict:
        current["takes"] = takes_meta
        current["cost"] = cost
        current["cost_usd"] = cost["cost_usd"]
        current["attempt_cost_usd"] = cost["attempt_cost_usd"]
        # Render-only Job: stage takes xong thì phần render đã done; score/mix
        # vẫn pending để các stage sau cập nhật tiếp trên cùng manifest.
        # Dẫn thơ lỗi thì Job vẫn `failed` dù Takes đã có (ADR-0005).
        current["state"] = "failed" if intro_state["failed"] else "done"
        stage_finished(current, "takes")
        return current

    manifest = store.update(finish_takes)
    return manifest, norm


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="short-poem",
        description="M1: render bài thơ thành N Take audio (normalize → TTS).",
    )
    parser.add_argument("poem_file", help="file text bài thơ (4–8 Dòng)")
    parser.add_argument("--title", default="")
    parser.add_argument("--author", default="")
    parser.add_argument("--voice", default=None)
    parser.add_argument("--style", default=None)
    parser.add_argument("--takes", type=int, default=None)
    parser.add_argument("--fake", action="store_true", help="dùng FakeTTSProvider (không gọi mạng)")
    intro_group = parser.add_mutually_exclusive_group()
    intro_group.add_argument("--intro-text", default=None, help="Dẫn thơ đã sửa (bật Dẫn thơ)")
    intro_group.add_argument("--intro-file", default=None, help="file chứa Dẫn thơ đã sửa")
    parser.add_argument("--out", default="jobs")
    parser.add_argument("--cache", default="cache")
    args = parser.parse_args(argv)

    config = Config.load()
    poem = Path(args.poem_file).read_text(encoding="utf-8")
    intro_text = args.intro_text
    if args.intro_file:
        intro_text = Path(args.intro_file).read_text(encoding="utf-8")
    takes = args.takes if args.takes is not None else config.takes_default
    takes = max(1, min(takes, config.takes_max))
    voice = args.voice or config.voice_id()
    if not voice and not args.fake:
        sys.exit("thiếu giọng: truyền --voice hoặc set TTS_VOICE (chạy `audition` trước)")
    if not voice:
        voice = "fake-voice"
    style = args.style or config.tts_style

    try:
        provider = build_provider(config, fake=args.fake)
    except ValueError as exc:
        sys.exit(f"Không tạo được provider: {exc}. Set GEMINI_API_KEY trong .env hoặc biến môi trường.")
    provider_name = "fake" if args.fake else config.tts_provider

    # Estimated cost trước render (spec §Cost meter).
    pricing = config.tts_pricing()
    preview = normalize(poem, title=args.title, author=args.author, capabilities=provider.capabilities)
    est_tokens = preview.estimated_duration_s * pricing.get("audio_tokens_per_second", 25)
    est_cost = est_tokens / 1e6 * pricing.get("output_usd_per_1m", 0.0) * takes
    print(
        f"estimated_cost_usd≈{est_cost:.6f} (takes={takes}, ~{preview.estimated_duration_s:.1f}s/take)"
    )

    job_dir = Path(args.out) / f"job-{secrets.token_hex(4)}"
    cache = TTSCache(Path(args.cache))

    try:
        manifest, norm = asyncio.run(
            run_job(
                poem,
                provider=provider,
                voice=voice,
                style=style,
                takes=takes,
                job_dir=job_dir,
                title=args.title,
                author=args.author,
                cache=cache,
                provider_name=provider_name,
                model=config.tts_model,
                concurrency=config.tts_concurrency,
                intro_enabled=bool(intro_text and intro_text.strip()),
                intro_text=intro_text,
            )
        )
    except ProviderHTTPError as exc:
        sys.exit(provider_error_message(exc))
    print(f"meter={norm.meter} syllables={norm.syllable_counts}")
    print(f"speech_text={norm.speech_text}")
    print(f"takes={takes} cost_usd={manifest['cost_usd']:.6f}")
    print(f"state={manifest['state']}")
    print(f"job_dir={job_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
