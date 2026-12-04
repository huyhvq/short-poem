"""Chấm Score cho một Job đã render: ASR từng Take -> score -> auto-pick.

- ASR transcript lưu ở `asr/takeN.json`; rerun đọc lại, không gọi ASR lại (trừ --force-asr).
- Chi phí ASR ghi vào `cost_log.jsonl` và `manifest.json`.
- CLI: `python -m pipeline.score_job jobs/job-xxx [--fake-asr] [--force-asr]`
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import asdict
from pathlib import Path

from . import asr  # noqa: F401  (đăng ký provider "gemini")
from .audio import pcm_to_wav_bytes, wav_bytes_to_pcm, wav_duration_s
from .cache import TTSCache
from .config import REPO_ROOT, Config
from .jobstore import (
    JobStore,
    cost_breakdown,
    infer_state,
    make_error_entry,
    record_error,
    stage_finished,
    stage_running,
)
from .loudness import measure_lufs
from .provider import available_asr, make_asr
from .score import (
    ScoreContext,
    auto_pick,
    load_thresholds,
    repair_take_pauses,
    score_take,
)
from .types import (
    AudioResult,
    Cost,
    CostLogEntry,
    PauseEvent,
    TranscriptResult,
    make_cost_log_entry,
)


class ASRConfigError(RuntimeError):
    """Cấu hình ASR không hợp lệ; main thoát gọn, không in traceback."""


class ASRCapabilityError(RuntimeError):
    """ASR provider thiếu capability Score cần (ví dụ word timestamps)."""


def _provider_label(asr_provider) -> str:
    for attr in ("name", "model"):
        value = getattr(asr_provider, attr, "")
        if value:
            return str(value)
    return type(asr_provider).__name__


def require_score_capabilities(asr_provider, pause_plan: list[PauseEvent]) -> None:
    """Fail-fast khi Score cần word timestamps mà ASR provider không có."""
    has_boundaries = any(
        event.kind in ("nghi_dong", "nghi_kho") for event in pause_plan
    )
    capabilities = getattr(asr_provider, "capabilities", None)
    supports_words = bool(getattr(capabilities, "supports_word_timestamps", False))
    if has_boundaries and not supports_words:
        raise ASRCapabilityError(
            f"ASR provider {_provider_label(asr_provider)!r} không hỗ trợ word timestamps; "
            "Score cần word timestamps cho pause repair vì Pause plan có Nghỉ dòng/Nghỉ khổ. "
            "Dùng ASR provider hỗ trợ word timestamps."
        )


def _transcript_payload(transcript: TranscriptResult) -> dict:
    return {
        "text": transcript.text,
        "words": transcript.words,
        "cost": asdict(transcript.cost) if transcript.cost else None,
        "request_id": transcript.request_id,
    }


async def score_job(
    job_dir: Path | str,
    *,
    asr_provider,
    voice_entry: dict,
    thresholds: dict,
    compute_lufs: bool = True,
    force_asr: bool = False,
    cache: TTSCache | None = None,
):
    job_dir = Path(job_dir)
    store = JobStore(job_dir)

    def begin_score(current: dict) -> dict:
        stage_running(current, "score")
        current["state"] = "running"
        return current

    manifest = store.update(begin_score)
    cost_log: list[CostLogEntry] = []
    try:
        return await _score_job_impl(
            job_dir,
            manifest,
            store,
            asr_provider=asr_provider,
            voice_entry=voice_entry,
            thresholds=thresholds,
            compute_lufs=compute_lufs,
            force_asr=force_asr,
            cache=cache,
            cost_log=cost_log,
        )
    except Exception as exc:
        # Cost của attempt đã xảy ra trước lỗi vẫn phải vào cost log.
        store.append_cost_log(cost_log)
        cost_log.clear()

        def fail_score(current: dict) -> dict:
            stage_finished(current, "score", error=str(exc))
            record_error(current, "score", exc)
            current["state"] = infer_state(current)
            return current

        store.update(fail_score)
        raise


async def _score_job_impl(
    job_dir: Path,
    manifest: dict,
    store: JobStore,
    *,
    asr_provider,
    voice_entry: dict,
    thresholds: dict,
    compute_lufs: bool,
    force_asr: bool,
    cache: TTSCache | None,
    cost_log: list[CostLogEntry],
):
    speech_path = job_dir / "speech_text.txt"
    if speech_path.exists():
        speech_text = speech_path.read_text(encoding="utf-8")
    else:
        speech_text = manifest.get("speech_text") or ""
    plan_raw = json.loads((job_dir / "pause_plan.json").read_text(encoding="utf-8"))
    context = ScoreContext(
        speech_text=speech_text,
        pause_plan=[PauseEvent(**item) for item in plan_raw],
        syllable_counts=manifest.get("syllable_counts") or [],
    )
    require_score_capabilities(asr_provider, context.pause_plan)
    asr_dir = job_dir / "asr"
    asr_dir.mkdir(parents=True, exist_ok=True)

    scores = []
    take_updates: dict[int, dict] = {}
    errors: list[dict] = []
    asr_cost_by_take: dict[int, float] = {}
    asr_billed_by_take: dict[int, float] = {}
    asr_attempt_cost_by_take: dict[int, float] = {}
    for take in manifest.get("takes", []):
        index = take["index"]
        audio_rel = take.get("audio") or f"take{index + 1}.wav"
        wav_path = job_dir / audio_rel
        if not wav_path.exists():
            continue
        pcm, sample_rate, channels, sampwidth = wav_bytes_to_pcm(wav_path.read_bytes())
        duration = wav_duration_s(pcm, sample_rate, channels, sampwidth)
        # Take sửa tay: transcript cũ không còn khớp audio, pause repair có thể
        # ghi đè bản người dùng vừa upload, và audio không được vào cache dùng chung.
        manual_edit = bool(
            isinstance(take.get("manual_edit"), dict) and take.get("manual_edit")
        )

        asr_path = asr_dir / f"take{index + 1}.json"
        transcript = None
        attempts = []
        reused = False
        asr_error = ""
        if asr_path.exists() and not force_asr and not manual_edit:
            stored = json.loads(asr_path.read_text(encoding="utf-8"))
            transcript = TranscriptResult(
                text=stored.get("text", ""),
                words=stored.get("words", []),
                cost=Cost(**stored["cost"]) if stored.get("cost") else None,
                request_id=stored.get("request_id", ""),
            )
            reused = True
        else:
            try:
                transcript = await asr_provider.transcribe(
                    pcm, sample_rate, channels=channels, sampwidth=sampwidth
                )
            except Exception as exc:  # noqa: BLE001 - ASR lỗi -> Unscored, không fail Job
                transcript = None
                asr_error = str(exc)
                attempts = list(getattr(exc, "attempts", []))
            if transcript is not None:
                store.write_json(
                    f"asr/take{index + 1}.json", _transcript_payload(transcript)
                )
                attempts = transcript.attempts

        if reused or transcript is None:
            billed = 0.0
        else:
            billed = transcript.cost.usd if transcript.cost else 0.0
        attempt_cost = sum(
            attempt.cost.usd for attempt in attempts if attempt.cost is not None
        )
        if not attempts and not reused:
            attempt_cost = billed
        # cost.asr phản ánh chi phí thực gắn với Take (kể cả transcript đã reuse);
        # asr_billed_by_take chỉ là chi phí phát sinh trong lần chấm này.
        attributed = transcript.cost.usd if transcript is not None and transcript.cost else 0.0
        asr_cost_by_take[index] = attributed
        asr_billed_by_take[index] = billed
        asr_attempt_cost_by_take[index] = attempt_cost

        if transcript is not None:
            asr_status = "ok"
        elif asr_error:
            # ASR lỗi -> Take Unscored, Job vẫn giữ Take.
            asr_status = "unscored"
        else:
            asr_status = "error"

        if reused:
            cost_log.append(
                make_cost_log_entry(
                    stage="asr",
                    take_index=index,
                    reused=True,
                    attempt=-1,
                    status=0,
                    request_id=transcript.request_id if transcript is not None else "",
                )
            )
        elif attempts:
            for attempt in attempts:
                cost_log.append(
                    make_cost_log_entry(
                        stage="asr",
                        take_index=index,
                        attempt=attempt.attempt,
                        status=attempt.status,
                        request_id=attempt.request_id,
                        cost=attempt.cost,
                        error=attempt.error,
                        usage=attempt.usage,
                    )
                )
        else:
            cost_log.append(
                make_cost_log_entry(
                    stage="asr",
                    take_index=index,
                    attempt=0,
                    status=200 if transcript is not None else 0,
                    request_id=transcript.request_id if transcript is not None else "",
                    cost_usd=attempt_cost,
                    error=asr_error,
                )
            )

        repairs: list[dict] = []
        if transcript is not None and transcript.words and not manual_edit:
            repaired_pcm, repairs, repaired_words = repair_take_pauses(
                pcm,
                sample_rate,
                channels=channels,
                sampwidth=sampwidth,
                plan=context.pause_plan,
                words=transcript.words,
                syllable_counts=context.syllable_counts,
                thresholds=thresholds,
            )
            if repairs:
                # Repair ghi đè WAV gốc: không gọi lại TTS, chỉ chèn silence.
                pcm = repaired_pcm
                transcript.words = repaired_words
                duration = wav_duration_s(pcm, sample_rate, channels, sampwidth)
                wav_path.write_bytes(
                    pcm_to_wav_bytes(pcm, sample_rate, channels, sampwidth)
                )
                # Lưu word timestamps đã dịch để lần chấm lại không thấy gap cũ.
                store.write_json(
                    f"asr/take{index + 1}.json", _transcript_payload(transcript)
                )

        audio = AudioResult(
            audio=pcm,
            format="pcm",
            sample_rate=sample_rate,
            channels=channels,
            sampwidth=sampwidth,
            duration_s=duration,
            cost=Cost(usd=0.0, source="n/a"),
        )
        lufs = measure_lufs(pcm, sample_rate, channels, sampwidth) if compute_lufs else None
        score = score_take(
            take_index=index,
            audio=audio,
            transcript=transcript,
            context=context,
            voice_entry=voice_entry,
            thresholds=thresholds,
            lufs=lufs,
            pause_repair=repairs,
        )
        scores.append(score)

        # ADR-0001: chỉ promote Take đạt chuẩn (không Hard-fail / không Unscored) vào TTSCache,
        # lưu kèm PCM đã pause-repair + transcript ASR để tái sử dụng 0đ toàn phần.
        if (
            cache is not None
            and transcript is not None
            and not score.hard_fail
            and not score.unscored
            and not manual_edit
        ):
            tid = str(take.get("take_id") or "")
            if tid:
                cache_audio = AudioResult(
                    audio=pcm,
                    format="pcm",
                    sample_rate=sample_rate,
                    channels=channels,
                    sampwidth=sampwidth,
                    duration_s=duration,
                    cost=Cost(
                        usd=float(take.get("original_cost_usd", take.get("cost_usd", 0.0)) or 0.0),
                        source=str(take.get("cost_source") or "estimated-from-usage"),
                    ),
                    request_id=str(take.get("request_id") or ""),
                )
                cache.put(tid, cache_audio, transcript=_transcript_payload(transcript))

        if transcript is not None:
            transcript_payload = {
                **_transcript_payload(transcript),
                "attempts": [asdict(attempt) for attempt in transcript.attempts],
                "reused": reused,
            }
        else:
            transcript_payload = None
            errors.append(
                make_error_entry(
                    "score",
                    asr_error or "ASR lỗi",
                    error_type="ASR",
                    take_index=index,
                )
            )

        take_updates[index] = {
            "transcript": transcript_payload,
            "score": asdict(score),
            "asr_status": asr_status,
            "asr_cost_usd": attributed,
            "asr_attempt_cost_usd": attempt_cost,
            "duration_s": duration,
        }
        # Chấm lại thành công audio sửa tay thì score hết stale, nhưng `manual_edit`
        # vẫn ở lại để UI biết Take này không do TTS sinh ra.
        if manual_edit and transcript is not None:
            take_updates[index]["score_status"] = "ok"

    pick = auto_pick(scores)
    selected = pick.take_index
    selected_mode = pick.mode
    selected_reason = pick.reason
    total_asr = sum(asr_cost_by_take.values())
    run_asr = sum(asr_billed_by_take.values())
    attempt_asr = sum(asr_attempt_cost_by_take.values())

    payload = {
        "scores": [asdict(score) for score in scores],
        "selected_take": selected,
        "selected_mode": selected_mode,
        "selected_reason": selected_reason,
        "asr_cost_usd": run_asr,
        "asr_total_cost_usd": total_asr,
        "asr_attempt_cost_usd": attempt_asr,
        "asr_cost_by_take": asr_cost_by_take,
        "asr_attempt_cost_by_take": asr_attempt_cost_by_take,
    }
    store.append_cost_log(cost_log)
    cost_log.clear()
    store.write_json("scores.json", payload)

    def finish_score(current: dict) -> dict:
        for take in current.get("takes", []):
            update = take_updates.get(take["index"])
            if update:
                take.update(update)
            take["selected"] = selected is not None and take["index"] == selected

        current["scores"] = payload["scores"]
        current["selected_take"] = selected
        current["selected_mode"] = selected_mode
        current["selected_reason"] = selected_reason
        current["asr_cost_usd"] = total_asr
        current["asr_attempt_cost_usd"] = attempt_asr
        current["asr_cost_by_take"] = asr_cost_by_take
        current["asr_attempt_cost_by_take"] = asr_attempt_cost_by_take

        cost = current.setdefault("cost", {})
        current["cost"] = cost_breakdown(
            tts=float(cost.get("tts") or 0.0),
            asr=total_asr,
            text=float(cost.get("text") or 0.0),
            attempt_tts=float(cost.get("attempt_tts") or 0.0),
            attempt_asr=attempt_asr,
            attempt_text=float(cost.get("attempt_text") or 0.0),
        )
        current["cost_usd"] = current["cost"]["cost_usd"]
        current["attempt_cost_usd"] = current["cost"]["attempt_cost_usd"]

        current["errors"] = [
            error
            for error in current.get("errors", [])
            if error.get("stage") != "score"
        ]
        current["errors"].extend(errors)

        stage_finished(current, "score")
        current["state"] = infer_state(current)
        return current

    store.update(finish_score)
    return payload, scores


def _supported_asr_names() -> list[str]:
    names = [name for name in available_asr() if name != "fake"]
    return names or ["gemini"]


def build_asr_provider(config: Config, *, fake: bool = False):
    if fake:
        from . import fakes  # noqa: F401  (đăng ký provider "fake")

        return make_asr("fake")
    name = config.asr_provider
    if name != "gemini":
        supported = ", ".join(_supported_asr_names())
        raise ASRConfigError(
            f'ASR provider "{name}" chưa hỗ trợ. Hiện có: {supported}.'
        )
    model = (config.asr_model or "").strip()
    if not model:
        raise ASRConfigError(
            "ASR_MODEL chưa set; set ASR_MODEL trong .env hoặc biến môi trường."
        )
    if not model.startswith("models/"):
        model = f"models/{model}"
    try:
        return make_asr(
            "gemini",
            api_key=config.gemini_api_key,
            model=model,
            base_url=config.gemini_base_url(),
            pricing=config.gemini_pricing("asr"),
        )
    except KeyError as exc:  # pragma: no cover - "gemini" luôn được đăng ký khi import
        raise ASRConfigError(str(exc)) from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="short-poem-score", description="M2: ASR + chấm Score cho một Job."
    )
    parser.add_argument("job_dir")
    parser.add_argument("--fake-asr", action="store_true", help="dùng FakeASRProvider (không gọi mạng)")
    parser.add_argument("--force-asr", action="store_true", help="bỏ qua transcript đã lưu, gọi ASR lại")
    parser.add_argument("--cache", default="cache", help="thư mục TTSCache để commit Take đạt chuẩn")
    args = parser.parse_args(argv)

    config = Config.load()
    try:
        asr_provider = build_asr_provider(config, fake=args.fake_asr)
    except ASRConfigError as exc:
        sys.exit(str(exc))
    except ValueError as exc:
        sys.exit(f"Không tạo được ASR provider: {exc}. Set GEMINI_API_KEY trong .env hoặc biến môi trường.")

    thresholds = load_thresholds(REPO_ROOT / "presets" / "score.yaml")
    cache = TTSCache(Path(args.cache)) if args.cache else None
    try:
        payload, scores = asyncio.run(
            score_job(
                args.job_dir,
                asr_provider=asr_provider,
                voice_entry=config.voice_entry(),
                thresholds=thresholds,
                force_asr=args.force_asr,
                cache=cache,
            )
        )
    except RuntimeError as exc:
        sys.exit(str(exc))

    for score in scores:
        state = "UNSCORED" if score.unscored else ("HARD-FAIL" if score.hard_fail else "ok")
        print(f"take{score.take_index + 1}: total={score.total:.3f} {state} breakdown={score.breakdown}")
        for note in score.notes:
            print(f"  - {note}")
    print(
        f"selected_take={payload['selected_take']} mode={payload['selected_mode']} "
        f"asr_cost_usd={payload['asr_cost_usd']:.6f}"
    )
    if payload.get("selected_reason"):
        print(f"  lý do: {payload['selected_reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
