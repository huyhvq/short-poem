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
from .audio import wav_bytes_to_pcm, wav_duration_s
from .config import REPO_ROOT, Config
from .loudness import measure_lufs
from .provider import make_asr
from .score import ScoreContext, auto_pick, load_thresholds, score_take
from .types import AudioResult, Cost, PauseEvent, TranscriptResult


async def score_job(
    job_dir: Path | str,
    *,
    asr_provider,
    voice_entry: dict,
    thresholds: dict,
    compute_lufs: bool = True,
    force_asr: bool = False,
):
    job_dir = Path(job_dir)
    manifest = json.loads((job_dir / "manifest.json").read_text(encoding="utf-8"))
    speech_text = (job_dir / "speech_text.txt").read_text(encoding="utf-8")
    plan_raw = json.loads((job_dir / "pause_plan.json").read_text(encoding="utf-8"))
    context = ScoreContext(
        speech_text=speech_text,
        pause_plan=[PauseEvent(**item) for item in plan_raw],
        syllable_counts=manifest.get("syllable_counts") or [],
    )
    asr_dir = job_dir / "asr"
    asr_dir.mkdir(parents=True, exist_ok=True)

    scores = []
    asr_cost_by_take: dict[int, float] = {}
    asr_attempt_cost_by_take: dict[int, float] = {}
    cost_log: list[dict] = []
    for take in manifest.get("takes", []):
        index = take["index"]
        wav_path = job_dir / f"take{index + 1}.wav"
        if not wav_path.exists():
            continue
        pcm, sample_rate, channels, sampwidth = wav_bytes_to_pcm(wav_path.read_bytes())
        duration = wav_duration_s(pcm, sample_rate, channels, sampwidth)

        asr_path = asr_dir / f"take{index + 1}.json"
        transcript = None
        attempts = []
        reused = False
        asr_error = ""
        if asr_path.exists() and not force_asr:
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
                asr_path.write_text(
                    json.dumps(
                        {
                            "text": transcript.text,
                            "words": transcript.words,
                            "cost": asdict(transcript.cost) if transcript.cost else None,
                            "request_id": transcript.request_id,
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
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
        asr_cost_by_take[index] = billed
        asr_attempt_cost_by_take[index] = attempt_cost

        if reused:
            cost_log.append(
                {
                    "stage": "asr",
                    "take_index": index,
                    "reused": True,
                    "attempt": -1,
                    "status": 0,
                    "request_id": transcript.request_id if transcript is not None else "",
                    "cost_usd": 0.0,
                    "cost_source": "",
                    "error": "",
                    "usage": {},
                }
            )
        elif attempts:
            for attempt in attempts:
                cost = attempt.cost
                cost_log.append(
                    {
                        "stage": "asr",
                        "take_index": index,
                        "reused": False,
                        "attempt": attempt.attempt,
                        "status": attempt.status,
                        "request_id": attempt.request_id,
                        "cost_usd": cost.usd if cost else 0.0,
                        "cost_source": cost.source if cost else "",
                        "error": attempt.error,
                        "usage": attempt.usage,
                    }
                )
        else:
            cost_log.append(
                {
                    "stage": "asr",
                    "take_index": index,
                    "reused": False,
                    "attempt": 0,
                    "status": 200 if transcript is not None else 0,
                    "request_id": transcript.request_id if transcript is not None else "",
                    "cost_usd": attempt_cost,
                    "cost_source": "",
                    "error": asr_error,
                    "usage": {},
                }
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
        scores.append(
            score_take(
                take_index=index,
                audio=audio,
                transcript=transcript,
                context=context,
                voice_entry=voice_entry,
                thresholds=thresholds,
                lufs=lufs,
            )
        )

    selected = auto_pick(scores)
    payload = {
        "scores": [asdict(score) for score in scores],
        "selected_take": selected,
        "asr_cost_usd": sum(asr_cost_by_take.values()),
        "asr_attempt_cost_usd": sum(asr_attempt_cost_by_take.values()),
        "asr_cost_by_take": asr_cost_by_take,
        "asr_attempt_cost_by_take": asr_attempt_cost_by_take,
    }
    with (job_dir / "cost_log.jsonl").open("a", encoding="utf-8") as log:
        for entry in cost_log:
            log.write(json.dumps(entry, ensure_ascii=False) + "\n")
    (job_dir / "scores.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    manifest["scores"] = payload["scores"]
    manifest["selected_take"] = selected
    manifest["asr_cost_usd"] = payload["asr_cost_usd"]
    manifest["asr_attempt_cost_usd"] = payload["asr_attempt_cost_usd"]
    manifest["asr_cost_by_take"] = asr_cost_by_take
    manifest["asr_attempt_cost_by_take"] = asr_attempt_cost_by_take
    (job_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return payload, scores


def build_asr_provider(config: Config, *, fake: bool = False):
    if fake:
        return make_asr("fake")
    name = config.asr_provider
    if name == "gemini":
        model = config.asr_model
        if not model.startswith("models/"):
            model = f"models/{model}"
        return make_asr(
            "gemini",
            api_key=config.gemini_api_key,
            model=model,
            base_url=config.gemini_base_url(),
            pricing=config.gemini_pricing("asr"),
        )
    raise KeyError(f"ASR provider chưa hỗ trợ: {name!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="short-poem-score", description="M2: ASR + chấm Score cho một Job."
    )
    parser.add_argument("job_dir")
    parser.add_argument("--fake-asr", action="store_true", help="dùng FakeASRProvider (không gọi mạng)")
    parser.add_argument("--force-asr", action="store_true", help="bỏ qua transcript đã lưu, gọi ASR lại")
    args = parser.parse_args(argv)

    config = Config.load()
    try:
        asr_provider = build_asr_provider(config, fake=args.fake_asr)
    except ValueError as exc:
        sys.exit(f"Không tạo được ASR provider: {exc}. Set GEMINI_API_KEY trong .env hoặc biến môi trường.")

    thresholds = load_thresholds(REPO_ROOT / "presets" / "score.yaml")
    try:
        payload, scores = asyncio.run(
            score_job(
                args.job_dir,
                asr_provider=asr_provider,
                voice_entry=config.voice_entry(),
                thresholds=thresholds,
                force_asr=args.force_asr,
            )
        )
    except RuntimeError as exc:
        sys.exit(str(exc))

    for score in scores:
        state = "UNSCORED" if score.unscored else ("HARD-FAIL" if score.hard_fail else "ok")
        print(f"take{score.take_index + 1}: total={score.total:.3f} {state} breakdown={score.breakdown}")
        for note in score.notes:
            print(f"  - {note}")
    print(f"selected_take={payload['selected_take']} asr_cost_usd={payload['asr_cost_usd']:.6f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
