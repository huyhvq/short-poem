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
from .cache import TTSCache, audition_cache_id
from .config import Config
from .constants import sanitize_style_prompt
from .f0 import estimate_f0_median
from .tts import GeminiTTSProvider

SAMPLE_LINE = "Trăm năm trong cõi người ta, chữ tài chữ mệnh khéo là ghét nhau."


def suggest_f0_band(f0_median: float | None) -> list[int] | None:
    """Gợi ý `[f0_min, f0_max]` quanh `f0_median` (cộng biên rộng cho đọc thơ biểu cảm)."""
    if f0_median is None or f0_median <= 0:
        return None
    return [max(60, int(round(f0_median)) - 30), int(round(f0_median)) + 45]


def filter_candidates(
    voices: list[dict],
    *,
    gender: str | None = "female",
    pitch: str | None = "low",
) -> list[dict]:
    """Lọc danh sách voice phía client; mặc định Phase 1 (`female`/`low`), truyền None/"" để mở rộng."""
    out = list(voices)
    if gender:
        g = gender.strip().casefold()
        out = [v for v in out if str(v.get("gender") or "").casefold() == g]
    if pitch:
        p = pitch.strip().casefold()
        out = [v for v in out if str(v.get("pitch") or "").casefold() == p]
    return out


async def list_voices(
    config: Config,
    *,
    language_code: str = "vi-VN",
    gender: str | None = None,
    pitch: str | None = None,
) -> list[dict]:
    url = f"{config.gemini_base_url()}/v1beta/voices"
    params: dict[str, str] = {"language_code": language_code}
    if gender:
        params["gender"] = gender
    if pitch:
        params["pitch"] = pitch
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
    gender: str | None = None,
    pitch: str | None = None,
    style: str | None = None,
    sample: str = SAMPLE_LINE,
) -> list[dict]:
    voices = filter_candidates(
        await list_voices(config, gender=gender, pitch=pitch),
        gender=gender,
        pitch=pitch,
    )
    if voice:
        voices = [v for v in voices if v.get("id") == voice or v.get("display_name") == voice]
    if not voices:
        print(
            "không có giọng vi-VN khớp bộ lọc — cân nhắc bỏ bớt filter hoặc dùng Voice design.",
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
    return await synthesize_audition_samples(
        provider,
        voices,
        out_dir,
        style=style or config.tts_style,
        sample=sample,
    )


async def synthesize_audition_samples(
    provider,
    voices: list[dict],
    out_dir: Path,
    *,
    style: str,
    sample: str = SAMPLE_LINE,
    cache: TTSCache | None = None,
    bypass_cache: bool = False,
) -> list[dict]:
    """Render câu mẫu cho từng candidate, lưu `<out_dir>/<voice_id>.wav`, đo F0 và gợi ý f0_band."""
    out_dir.mkdir(parents=True, exist_ok=True)
    clean_style, _ = sanitize_style_prompt(style)
    model_name = str(getattr(provider, "model", "") or "")
    results: list[dict] = []
    for candidate in voices:
        voice_id = str(candidate.get("id") or candidate.get("voice_id") or "unknown")
        cid = audition_cache_id("gemini", model_name, voice_id, clean_style, sample)
        cached_hit = False
        result = None
        if cache is not None and not bypass_cache:
            result = cache.get(cid)
            cached_hit = result is not None
        if result is None:
            try:
                result = await provider.synthesize(sample, voice_id, clean_style)
            except Exception as exc:  # noqa: BLE001 — báo từng voice, không chết cả lượt
                results.append({**candidate, "error": str(exc)})
                continue
            if cache is not None:
                cache.put(cid, result)
        wav = pcm_to_wav_bytes(
            result.audio, result.sample_rate, result.channels, result.sampwidth
        )
        (out_dir / f"{voice_id}.wav").write_bytes(wav)
        f0 = estimate_f0_median(result.audio, result.sample_rate)
        results.append(
            {
                **candidate,
                "id": voice_id,
                "duration_s": round(result.duration_s, 2),
                "f0_median_hz": round(f0, 1) if f0 else None,
                "suggested_f0_band": suggest_f0_band(f0),
                "cost_usd": 0.0 if cached_hit else round(result.cost.usd, 6),
                "cached": cached_hit,
            }
        )
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audition giọng vi-VN (Phase 2 đa giọng)")
    parser.add_argument("--voice", default=None, help="chỉ audition một voice (id/display_name)")
    parser.add_argument("--gender", default=None, help="lọc giới tính (female/male)")
    parser.add_argument("--pitch", default=None, help="lọc cao độ (low/medium/high)")
    parser.add_argument("--style", default=None)
    parser.add_argument("--sample", default=SAMPLE_LINE)
    parser.add_argument("--out", default="audition")
    args = parser.parse_args(argv)

    config = Config.load()
    if not config.gemini_api_key:
        sys.exit("thiếu GEMINI_API_KEY (set trong .env hoặc biến môi trường)")

    results = asyncio.run(
        audition(
            config,
            Path(args.out),
            voice=args.voice,
            gender=args.gender,
            pitch=args.pitch,
            style=args.style,
            sample=args.sample,
        )
    )
    print(json.dumps(results, ensure_ascii=False, indent=2))
    if results:
        print("\nChốt voice_id + f0_band vào presets/voices.yaml:")
        for item in results:
            if "error" in item:
                continue
            f0 = item.get("f0_median_hz")
            band = item.get("suggested_f0_band") or "?"
            print(f"  - voice_id: {item.get('id')}  f0_median: {f0}  f0_band: {band}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
