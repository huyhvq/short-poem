"""Chấm Score cho một Job đã render: ASR từng Take -> score -> auto-pick.

CLI: `python -m pipeline.score_job jobs/job-xxx [--fake-asr]`
"""
from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import asdict
from pathlib import Path

from . import asr  # noqa: F401  (đăng ký provider "gemini")
from .audio import wav_bytes_to_pcm, wav_duration_s
from .config import REPO_ROOT, Config
from .loudness import measure_lufs
from .provider import make_asr
from .score import ScoreContext, auto_pick, load_thresholds, score_take
from .types import AudioResult, Cost, PauseEvent


async def score_job(
    job_dir: Path | str,
    *,
    asr_provider,
    voice_entry: dict,
    thresholds: dict,
    compute_lufs: bool = True,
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

    scores = []
    asr_cost = 0.0
    for take in manifest.get("takes", []):
        index = take["index"]
        wav_path = job_dir / f"take{index + 1}.wav"
        if not wav_path.exists():
            continue
        pcm, sample_rate, channels, sampwidth = wav_bytes_to_pcm(wav_path.read_bytes())
        duration = wav_duration_s(pcm, sample_rate, channels, sampwidth)
        transcript = None
        try:
            transcript = await asr_provider.transcribe(
                pcm, sample_rate, channels=channels, sampwidth=sampwidth
            )
            if transcript.cost is not None:
                asr_cost += transcript.cost.usd
        except Exception:  # noqa: BLE001 - ASR lỗi -> Unscored, không fail Job
            transcript = None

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
        "asr_cost_usd": asr_cost,
    }
    (job_dir / "scores.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    manifest["scores"] = payload["scores"]
    manifest["selected_take"] = selected
    manifest["asr_cost_usd"] = asr_cost
    (job_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return payload, scores


def build_asr_provider(config: Config, *, fake: bool = False):
    if fake:
        return make_asr("fake")
    model = config.gemini("asr").get("model", "gemini-3.5-transcribe")
    if not model.startswith("models/"):
        model = f"models/{model}"
    return make_asr(
        "gemini",
        api_key=config.gemini_api_key,
        model=model,
        base_url=config.gemini_base_url(),
        pricing=config.gemini_pricing("asr"),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="short-poem-score", description="M2: ASR + chấm Score cho một Job."
    )
    parser.add_argument("job_dir")
    parser.add_argument("--fake-asr", action="store_true", help="dùng FakeASRProvider (không gọi mạng)")
    args = parser.parse_args(argv)

    config = Config.load()
    asr_provider = build_asr_provider(config, fake=args.fake_asr)
    thresholds = load_thresholds(REPO_ROOT / "presets" / "score.yaml")
    payload, scores = asyncio.run(
        score_job(
            args.job_dir,
            asr_provider=asr_provider,
            voice_entry=config.voice_entry(),
            thresholds=thresholds,
        )
    )
    for score in scores:
        state = "UNSCORED" if score.unscored else ("HARD-FAIL" if score.hard_fail else "ok")
        print(f"take{score.take_index + 1}: total={score.total:.3f} {state} breakdown={score.breakdown}")
        for note in score.notes:
            print(f"  - {note}")
    print(f"selected_take={payload['selected_take']} asr_cost_usd={payload['asr_cost_usd']:.6f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
