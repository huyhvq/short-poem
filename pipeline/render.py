"""M1 render — normalize → N Take qua TTS provider → take WAV + speech_text + manifest.

CLI: `python -m pipeline.render <poem.txt> --takes 3 [--fake] [--no-cache]`
"""
from __future__ import annotations

import argparse
import asyncio
import secrets
import sys
from collections.abc import Mapping
from dataclasses import asdict
from pathlib import Path

from . import fakes, tts  # noqa: F401  (đăng ký provider "fake", "gemini")
from .audio import pcm_to_wav_bytes, stitch_segments_pcm, wav_duration_s
from .cache import TTSCache, intro_cache_id, take_id
from .config import Config
from .constants import normalize_style_prompt
from .intro import (
    IntroJobError,
    normalize_intro_for_tts,
    render_intro,
    resolve_intro_style,
)
from .jobstore import (
    JobStore,
    cost_breakdown,
    infer_state,
    new_manifest,
    record_error,
    stage_finished,
    stage_running,
)
from .normalize import (
    apply_speech_text_override,
    normalize,
    split_speech_segments,
)
from .preview import parse_respell_args
from .provider import TTSProvider, make_tts
from .respell import load_global_respell, merge_respell_maps
from .rhythm import load_rhythm_preset
from .tts import ProviderHTTPError
from .types import (
    AudioResult,
    Cost,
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
        clean_style = normalize_style_prompt(config.tts_style)
        return make_tts(
            "gemini",
            api_key=config.gemini_api_key,
            model=config.tts_model,
            base_url=config.gemini_base_url(),
            pricing=config.tts_pricing(),
            style=clean_style,
        )
    raise KeyError(f"TTS provider chưa hỗ trợ: {name!r}")


async def _synthesize_segments(
    provider: TTSProvider,
    segments: list[str],
    *,
    voice: str,
    style: str | None,
    segment_gap_s: float,
) -> AudioResult:
    """Sinh 1 **Phân khúc** hoặc nhiều **Phân khúc** rồi ghép nối mượt thành 1 AudioResult."""
    if len(segments) <= 1:
        text = segments[0] if segments else ""
        return await provider.synthesize(text, voice, style)

    results: list[AudioResult] = []
    all_attempts = []
    for seg in segments:
        try:
            res = await provider.synthesize(seg, voice, style)
        except Exception as exc:
            seg_attempts = list(getattr(exc, "attempts", []) or [])
            if all_attempts:
                combined = all_attempts + seg_attempts
                if hasattr(exc, "attempts"):
                    exc.attempts = combined
            raise
        results.append(res)
        all_attempts.extend(res.attempts)

    base = results[0]
    if base.channels == 1 and base.sampwidth == 2:
        pcm = stitch_segments_pcm(
            [r.audio for r in results],
            [segment_gap_s] * (len(results) - 1),
            sample_rate=base.sample_rate,
            trim_silence=True,
            match_levels=True,
        )
    else:
        gap = b"\x00" * (
            int(round(segment_gap_s * base.sample_rate)) * base.channels * base.sampwidth
        )
        pcm = gap.join(r.audio for r in results)

    duration = wav_duration_s(pcm, base.sample_rate, base.channels, base.sampwidth)
    total_usd = sum(r.cost.usd for r in results)
    in_tok = sum(r.cost.input_tokens for r in results)
    out_tok = sum(r.cost.output_tokens for r in results)
    return AudioResult(
        audio=pcm,
        format="pcm",
        sample_rate=base.sample_rate,
        channels=base.channels,
        sampwidth=base.sampwidth,
        duration_s=duration,
        cost=Cost(
            usd=total_usd,
            source=base.cost.source,
            input_tokens=in_tok,
            output_tokens=out_tok,
            detail={"segments": len(results)},
        ),
        request_id=",".join(r.request_id for r in results if r.request_id),
        raw={"segments": len(results)},
        attempts=all_attempts,
    )


async def render_takes_batch(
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
    bypass_cache: bool = False,
    segment_gap_s: float = 0.65,
) -> tuple[list[TakeRecord], list[tuple[int, Exception]]]:
    """Render batch `takes` Take; đọc `TTSCache` nếu có (không ghi trước khi chấm Score), giữ Take thành công khi Take khác lỗi."""
    sem = asyncio.Semaphore(max(1, concurrency))
    segments = split_speech_segments(speech_text)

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
            if cache is not None and not bypass_cache:
                cached_entry = cache.get_entry(tid)
                if cached_entry is not None:
                    cached_audio, cached_transcript = cached_entry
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
                                request_id=cached_audio.request_id,
                            )
                        )
                    return TakeRecord(
                        index,
                        tid,
                        cached_audio,
                        cached=True,
                        transcript=cached_transcript,
                    )
            try:
                result = await _synthesize_segments(
                    provider,
                    segments,
                    voice=voice,
                    style=style,
                    segment_gap_s=segment_gap_s,
                )
            except Exception as exc:
                if cost_log is not None:
                    attempts = getattr(exc, "attempts", []) or []
                    cost_log.extend(
                        make_attempt_entries(attempts, error=str(exc), **common)
                    )
                raise
            # ADR-0001: Take chưa chấm Score chưa được commit vào TTSCache.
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
    failures: list[tuple[int, Exception]] = []
    for i, result in enumerate(results):
        if isinstance(result, BaseException):
            if not isinstance(result, Exception):
                raise result
            failures.append((start_index + i, result))
        else:
            records.append(result)
    return records, failures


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
    bypass_cache: bool = False,
    segment_gap_s: float = 0.65,
) -> list[TakeRecord]:
    """Wrapper chặt: raise exception đầu tiên nếu có Take lỗi."""
    records, failures = await render_takes_batch(
        provider,
        speech_text,
        voice=voice,
        style=style,
        takes=takes,
        concurrency=concurrency,
        cache=cache,
        run_nonce=run_nonce,
        provider_name=provider_name,
        model=model,
        cost_log=cost_log,
        start_index=start_index,
        bypass_cache=bypass_cache,
        segment_gap_s=segment_gap_s,
    )
    if failures:
        raise failures[0][1]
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
    """Ghi WAV export của Take tại đúng `index` (0-based) trong Job (và ASR transcript nếu cache hit)."""
    job_dir = Path(job_dir)
    wav = pcm_to_wav_bytes(
        record.result.audio,
        record.result.sample_rate,
        record.result.channels,
        record.result.sampwidth,
    )
    (job_dir / f"take{index + 1}.wav").write_bytes(wav)
    if record.transcript is not None:
        asr_dir = job_dir / "asr"
        asr_dir.mkdir(parents=True, exist_ok=True)
        import json

        (asr_dir / f"take{index + 1}.json").write_text(
            json.dumps(record.transcript, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )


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
    intro_style: str | None = None,
    provider_name: str,
    model: str,
    intro_state: dict,
    cache: TTSCache | None = None,
    bypass_cache: bool = False,
) -> None:
    """Sinh Dẫn thơ từ text người dùng đã sửa (dùng intro_style hoặc narration suy dẫn & cache theo nội dung)."""
    entries: list[CostLogEntry] = []
    text_value = intro_state["text"]
    resolved_intro_style = resolve_intro_style(intro_style, style)
    try:
        if not text_value:
            raise IntroJobError(
                "Dẫn thơ bật nhưng chưa có nội dung; hãy gợi ý hoặc nhập text."
            )
        intro_speech, _ = normalize_intro_for_tts(text_value)
        cid = intro_cache_id(
            provider_name, model, voice, resolved_intro_style, intro_speech
        )
        cached_hit = False
        if cache is not None and not bypass_cache:
            cached = cache.get(cid)
            if cached is not None:
                audio = cached
                cached_hit = True
        if not cached_hit:
            try:
                audio = await render_intro(
                    tts_provider, text_value, voice=voice, style=resolved_intro_style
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
            if cache is not None:
                cache.put(cid, audio)

        (job_dir / "intro.wav").write_bytes(
            pcm_to_wav_bytes(
                audio.audio, audio.sample_rate, audio.channels, audio.sampwidth
            )
        )
        billed = 0.0 if cached_hit else audio.cost.usd
        attempt_cost = 0.0 if cached_hit else attempt_cost_usd(audio.attempts, billed)
        intro_state["cost_tts"] += billed
        intro_state["attempt_tts"] += attempt_cost
        if cached_hit:
            entries.append(
                make_cost_log_entry(
                    stage="tts",
                    provider=provider_name,
                    model=model,
                    voice=voice,
                    cached=True,
                    attempt=-1,
                    status=0,
                    request_id=audio.request_id,
                )
            )
        else:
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
    intro_style: str | None = None,
    rhythm=None,
    respell_map: Mapping[str, str] | None = None,
    apply_global_respell: bool = True,
    global_respell_path: Path | str | None = None,
    speech_text_override: str | None = None,
    emphasis_spans=None,
    bypass_cache: bool = False,
    manifest_extra: dict | None = None,
):
    job_dir = Path(job_dir)
    store = JobStore(job_dir)
    run_nonce = run_nonce or secrets.token_hex(8)
    clean_style = normalize_style_prompt(style)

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
        style=clean_style,
        run_nonce=run_nonce,
        warnings=[],
    )
    if manifest_extra:
        manifest.update(manifest_extra)
        manifest["style"] = clean_style
    manifest["state"] = "running"
    stage_running(manifest, "normalize")
    store.write(manifest)

    try:
        global_respell = load_global_respell(global_respell_path)
        job_respell = dict(respell_map or {})
        applied_respell = merge_respell_maps(
            global_respell, job_respell, apply_global=apply_global_respell
        )
        norm = normalize(
            poem_text,
            title=title,
            author=author,
            capabilities=provider.capabilities,
            rhythm=rhythm,
            respell_map=applied_respell,
            emphasis_spans=emphasis_spans,
        )
        speech_text, speech_edited, override_warn = apply_speech_text_override(
            norm, speech_text_override
        )
    except Exception as exc:
        def fail_normalize(current: dict) -> dict:
            stage_finished(current, "normalize", error=str(exc))
            current["state"] = "failed"
            record_error(current, "normalize", exc)
            return current

        store.update(fail_normalize)
        raise

    warnings = list(dict.fromkeys(norm.warnings))
    if override_warn:
        warnings.append(override_warn)

    store.write_text("speech_text.txt", speech_text)
    store.write_json("pause_plan.json", [asdict(p) for p in norm.pause_plan])

    def finish_normalize(current: dict) -> dict:
        current.update(
            {
                "meter": norm.meter,
                "syllable_counts": norm.syllable_counts,
                "speech_text": speech_text,
                "speech_text_edited": speech_edited,
                "respell": job_respell,
                "apply_global_respell": bool(apply_global_respell),
                "respell_applied": applied_respell,
                "warnings": warnings,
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
            style=clean_style,
            intro_style=intro_style,
            provider_name=provider_name,
            model=model,
            intro_state=intro_state,
            cache=cache,
            bypass_cache=bypass_cache,
        )

    rhythm_obj = (
        rhythm
        if hasattr(rhythm, "pause_seconds")
        else load_rhythm_preset(rhythm if isinstance(rhythm, str) else None)
    )
    segment_gap_s = float(rhythm_obj.pause_seconds.get("nghi_kho", 0.65))

    cost_log: list[CostLogEntry] = []
    records, failures = await render_takes_batch(
        provider,
        speech_text,
        voice=voice,
        style=clean_style,
        takes=takes,
        concurrency=concurrency,
        cache=cache,
        run_nonce=run_nonce,
        provider_name=provider_name,
        model=model,
        cost_log=cost_log,
        bypass_cache=bypass_cache,
        segment_gap_s=segment_gap_s,
    )
    store.append_cost_log(cost_log)

    if not records and failures:
        first_exc = failures[0][1]

        def fail_takes(current: dict) -> dict:
            stage_finished(current, "takes", error=str(first_exc))
            current["state"] = "failed"
            record_error(current, "takes", first_exc)
            return current

        store.update(fail_takes)
        raise first_exc

    takes_meta = []
    for record in records:
        write_take_wav(job_dir, record.index, record)
        takes_meta.append(
            take_manifest_entry(
                record,
                index=record.index,
                provider_name=provider_name,
                model=model,
                voice=voice,
                style=clean_style,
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
        if failures:
            for failed_idx, exc in failures:
                record_error(current, "takes", exc, take_index=failed_idx)
            stage_finished(
                current,
                "takes",
                error=f"{len(failures)} Take lỗi: {failures[0][1]}",
            )
            current["state"] = infer_state(current)
        else:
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
    parser.add_argument("poem_file", help="file text bài thơ")
    parser.add_argument("--title", default="")
    parser.add_argument("--author", default="")
    parser.add_argument("--voice", default=None)
    parser.add_argument("--style", default=None)
    parser.add_argument("--takes", type=int, default=None)
    parser.add_argument("--respell", action="append", default=[], metavar="SOURCE=TARGET")
    parser.add_argument("--no-global-respell", action="store_true", help="bỏ qua presets/respell.yaml dùng chung")
    parser.add_argument("--no-cache", action="store_true", help="bỏ qua TTSCache (sinh mới)")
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

    respell_map = parse_respell_args(args.respell)
    applied_respell = merge_respell_maps(
        load_global_respell(), respell_map, apply_global=not args.no_global_respell
    )
    pricing = config.tts_pricing()
    preview = normalize(
        poem,
        title=args.title,
        author=args.author,
        capabilities=provider.capabilities,
        respell_map=applied_respell,
    )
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
                respell_map=respell_map,
                apply_global_respell=not args.no_global_respell,
                bypass_cache=bool(args.no_cache),
            )
        )
    except ProviderHTTPError as exc:
        sys.exit(provider_error_message(exc))
    print(f"meter={norm.meter} syllables={norm.syllable_counts}")
    print(f"speech_text={manifest['speech_text']}")
    print(f"takes={takes} cost_usd={manifest['cost_usd']:.6f}")
    print(f"state={manifest['state']}")
    print(f"job_dir={job_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
