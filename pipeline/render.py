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
from .types import CostLogEntry, TakeRecord, make_cost_log_entry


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


def _tts_attempt_entries(
    attempts,
    *,
    provider_name: str,
    model: str,
    voice: str,
    take_index: int,
    take_id: str,
) -> list[CostLogEntry]:
    return [
        make_cost_log_entry(
            stage="tts",
            provider=provider_name,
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
) -> list[TakeRecord]:
    sem = asyncio.Semaphore(max(1, concurrency))

    async def one(index: int) -> TakeRecord:
        async with sem:
            tid = take_id(provider_name, model, voice, style, speech_text, {}, index, run_nonce)
            common = {
                "provider_name": provider_name,
                "model": model,
                "voice": voice,
                "take_index": index,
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
                                take_index=index,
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
                    attempts = getattr(exc, "attempts", [])
                    if attempts:
                        cost_log.extend(_tts_attempt_entries(attempts, **common))
                    else:
                        cost_log.append(
                            make_cost_log_entry(
                                stage="tts",
                                provider=provider_name,
                                model=model,
                                voice=voice,
                                take_index=index,
                                take_id=tid,
                                attempt=0,
                                status=0,
                                error=str(exc),
                            )
                        )
                raise
            if cache is not None:
                cache.put(tid, result)
            if cost_log is not None:
                if result.attempts:
                    cost_log.extend(_tts_attempt_entries(result.attempts, **common))
                else:
                    cost_log.append(
                        make_cost_log_entry(
                            stage="tts",
                            provider=provider_name,
                            model=model,
                            voice=voice,
                            take_index=index,
                            take_id=tid,
                            attempt=0,
                            status=200,
                            request_id=result.request_id,
                            cost=result.cost,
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
    manifest["state"] = "running"
    stage_running(manifest, "normalize")
    store.write(manifest)

    try:
        norm = normalize(
            poem_text, title=title, author=author, capabilities=provider.capabilities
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
        stage_running(current, "takes")
        current["state"] = "running"
        return current

    store.update(finish_normalize)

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
        wav = pcm_to_wav_bytes(
            record.result.audio,
            record.result.sample_rate,
            record.result.channels,
            record.result.sampwidth,
        )
        (job_dir / f"take{record.index + 1}.wav").write_bytes(wav)
        # Cache hit không tính tiền lại (ADR-0001). Retry không làm tăng cost của Take;
        # cost thực của mọi attempt nằm ở attempt_cost_usd + cost_log.
        if record.cached:
            billed = 0.0
            attempt_cost = 0.0
        else:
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
        takes_meta.append(
            {
                "index": record.index,
                "take_id": record.take_id,
                "audio": f"take{record.index + 1}.wav",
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
        )

    total_cost = sum(take["cost_usd"] for take in takes_meta)
    attempt_cost = sum(take["attempt_cost_usd"] for take in takes_meta)
    cost = cost_breakdown(tts=total_cost, attempt_tts=attempt_cost)

    def finish_takes(current: dict) -> dict:
        current["takes"] = takes_meta
        current["cost"] = cost
        current["cost_usd"] = total_cost
        current["attempt_cost_usd"] = attempt_cost
        # Render-only Job: stage takes xong thì phần render đã done; score/mix
        # vẫn pending để các stage sau cập nhật tiếp trên cùng manifest.
        current["state"] = "done"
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
    parser.add_argument("--out", default="jobs")
    parser.add_argument("--cache", default="cache")
    args = parser.parse_args(argv)

    config = Config.load()
    poem = Path(args.poem_file).read_text(encoding="utf-8")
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
            )
        )
    except ProviderHTTPError as exc:
        sys.exit(provider_error_message(exc))
    print(f"meter={norm.meter} syllables={norm.syllable_counts}")
    print(f"speech_text={norm.speech_text}")
    print(f"takes={takes} cost_usd={manifest['cost_usd']:.6f}")
    print(f"job_dir={job_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
