"""Audition — cổng quyết định Giọng trước M1 (HITL).

Lọc voice `vi-VN` nữ/trầm/Narrator, render 1 câu thơ mẫu qua từng voice, lưu
`audition/<voice_id>.wav`, đo F0 median, in bảng để người dùng nghe và chốt
1 `voice_id` + `f0_band` vào `presets/voices.yaml`.

Chạy trong Docker:
    docker compose run --rm app pipeline.audition --out audition
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

import httpx

from .audio import pcm_to_wav_bytes
from .config import Config
from .f0 import estimate_f0_median
from .tts import GeminiTTSProvider

SAMPLE_LINE = "Trăm năm trong cõi người ta, chữ tài chữ mệnh khéo là ghét nhau."


def filter_candidates(voices: list[dict]) -> list[dict]:
    """Lọc phía client (phòng khi server trả rộng hơn filter query).

    Lưu ý: catalog `vi-VN` thực tế không có persona "Narrator" (verified qua API),
    nên chỉ lọc nữ + pitch thấp; persona/description chỉ để người dùng tham khảo.
    """
    return [v for v in voices if v.get("gender") == "female" and v.get("pitch") == "low"]


async def list_voices(config: Config) -> list[dict]:
    url = f"{config.gemini_base_url()}/v1beta/voices"
    params = {
        "language_code": "vi-VN",
        "gender": "female",
        "pitch": "low",
    }
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.get(
            url, headers={"x-goog-api-key": config.gemini_api_key}, params=params
        )
        resp.raise_for_status()
        data = resp.json()
    return data.get("voices", [])


async def audition(
    config: Config,
    out_dir: Path,
    *,
    voice: str | None = None,
    style: str | None = None,
    sample: str = SAMPLE_LINE,
) -> list[dict]:
    voices = filter_candidates(await list_voices(config))
    if voice:
        voices = [v for v in voices if v.get("id") == voice or v.get("display_name") == voice]
    if not voices:
        print(
            "không có giọng vi-VN nữ/trầm/Narrator khớp filter — cân nhắc Voice design.",
            file=sys.stderr,
        )
        return []

    provider = GeminiTTSProvider(
        config.gemini_api_key,
        model=config.tts_model,
        base_url=config.gemini_base_url(),
        pricing=config.tts_pricing(),
        style=style or config.tts_style,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    for candidate in voices:
        voice_id = candidate.get("id", "unknown")
        try:
            result = await provider.synthesize(sample, voice_id, style or config.tts_style)
        except Exception as exc:  # noqa: BLE001 — báo từng voice, không chết cả lượt
            results.append({**candidate, "error": str(exc)})
            continue
        wav = pcm_to_wav_bytes(
            result.audio, result.sample_rate, result.channels, result.sampwidth
        )
        (out_dir / f"{voice_id}.wav").write_bytes(wav)
        f0 = estimate_f0_median(result.audio, result.sample_rate)
        results.append(
            {
                **candidate,
                "duration_s": round(result.duration_s, 2),
                "f0_median_hz": round(f0, 1) if f0 else None,
                "cost_usd": round(result.cost.usd, 6),
            }
        )
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audition giọng vi-VN trước M1")
    parser.add_argument("--voice", default=None, help="chỉ audition một voice (id/display_name)")
    parser.add_argument("--style", default=None)
    parser.add_argument("--sample", default=SAMPLE_LINE)
    parser.add_argument("--out", default="audition")
    args = parser.parse_args(argv)

    config = Config.load()
    if not config.gemini_api_key:
        sys.exit("thiếu GEMINI_API_KEY (set trong .env hoặc biến môi trường)")

    results = asyncio.run(
        audition(config, Path(args.out), voice=args.voice, style=args.style, sample=args.sample)
    )
    print(json.dumps(results, ensure_ascii=False, indent=2))
    if results:
        print("\nChốt 1 voice_id + f0_band vào presets/voices.yaml:")
        for item in results:
            if "error" in item:
                continue
            f0 = item.get("f0_median_hz")
            band = f"[{f0 - 20:.0f},{f0 + 20:.0f}]" if f0 else "?"
            print(f"  - voice_id: {item.get('id')}  f0_median: {f0}  f0_band: {band}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
