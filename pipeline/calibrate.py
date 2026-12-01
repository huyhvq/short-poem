"""Calibration M5 — 3 fixture (lục bát, thất ngôn, tự do) + kiểm chứng ngưỡng Score.

CLI:
  python -m pipeline.calibrate --fake --takes 1
  python -m pipeline.calibrate --takes 1 --out jobs/calibration
  python -m pipeline.calibrate --rescore jobs/cal-* --evidence
"""
from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import statistics
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from . import fakes  # noqa: F401
from .audio import wav_bytes_to_pcm, wav_duration_s
from .cache import TTSCache
from .config import REPO_ROOT, Config
from .fakes import FakeASRProvider, FakeTTSProvider
from .jobstore import JobStore
from .loudness import measure_lufs
from .normalize import count_syllables, detect_meter, normalize
from .render import build_provider, provider_error_message, run_job
from .retry import ProviderHTTPError
from .score import ScoreContext, load_thresholds, score_take, strip_tags
from .score_job import ASRConfigError, build_asr_provider, score_job
from .types import AudioResult, Cost, PauseEvent, TranscriptResult

FIXTURE_METERS = ("luc_bat", "that_ngon", "tu_do")
MIN_LINES = 4
MAX_LINES = 8


@dataclass(frozen=True)
class FixtureSpec:
    name: str
    path: Path
    text: str
    line_count: int
    meter: str
    syllable_counts: list[int]


def load_fixtures(
    fixtures_dir: Path | str | None = None,
    *,
    names: Sequence[str] | None = None,
) -> list[FixtureSpec]:
    """Đọc 3 fixture chuẩn và xác nhận mỗi bài có 4–8 Dòng, đúng Thể thơ."""
    base = Path(fixtures_dir) if fixtures_dir is not None else REPO_ROOT / "fixtures"
    selected = list(names) if names is not None else list(FIXTURE_METERS)
    specs: list[FixtureSpec] = []
    for name in selected:
        path = base / f"{name}.txt"
        if not path.exists():
            raise FileNotFoundError(f"thiếu fixture: {path}")
        text = path.read_text(encoding="utf-8")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not (MIN_LINES <= len(lines) <= MAX_LINES):
            raise ValueError(
                f"Fixture {name!r} có {len(lines)} Dòng; yêu cầu {MIN_LINES}–{MAX_LINES} Dòng."
            )
        counts = [count_syllables(line) for line in lines]
        meter = detect_meter(counts)
        if name in FIXTURE_METERS and meter != name:
            raise ValueError(
                f"Fixture {name!r} nhận diện nhầm Thể thơ {meter!r} (counts={counts})."
            )
        specs.append(
            FixtureSpec(
                name=name,
                path=path,
                text=text,
                line_count=len(lines),
                meter=meter,
                syllable_counts=counts,
            )
        )
    return specs


def _sine_pcm(freq: float, duration_s: float, *, sample_rate: int = 24000, amp: float = 0.25) -> np.ndarray:
    t = np.arange(max(int(sample_rate * duration_s), 1)) / sample_rate
    return (amp * 32767 * np.sin(2 * np.pi * freq * t)).astype(np.int16)


def _silence_pcm(duration_s: float, *, sample_rate: int = 24000) -> np.ndarray:
    return np.zeros(max(int(sample_rate * duration_s), 0), dtype=np.int16)


def _build_fixture_audio_and_words(
    speech_text: str,
    syllable_counts: list[int],
    pause_plan: list[PauseEvent],
    *,
    syllable_s: float,
    pause_s: float,
    freq: float = 178.0,
    sample_rate: int = 24000,
) -> tuple[bytes, list[dict]]:
    """Tạo PCM 16-bit mono và word timestamps khớp Tiếng + Pause plan."""
    pause_after: dict[int, float] = {}
    cum: list[int] = []
    acc = 0
    for c in syllable_counts:
        cum.append(acc)
        acc += c
    for ev in pause_plan:
        if ev.line_index < len(cum):
            idx = cum[ev.line_index] + ev.syllable_position - 1
            pause_after[idx] = max(pause_after.get(idx, 0.0), pause_s)

    clean_words = strip_tags(speech_text).split()
    parts: list[np.ndarray] = []
    words: list[dict] = []
    cursor = 0.0
    for idx, word in enumerate(clean_words):
        seg = _sine_pcm(freq, syllable_s, sample_rate=sample_rate)
        parts.append(seg)
        dur = len(seg) / sample_rate
        words.append({"text": word, "start": round(cursor, 4), "end": round(cursor + dur, 4)})
        cursor += dur
        gap_s = pause_after.get(idx, 0.02)
        if idx < len(clean_words) - 1 and gap_s > 0:
            gap = _silence_pcm(gap_s, sample_rate=sample_rate)
            parts.append(gap)
            cursor += len(gap) / sample_rate

    pcm = np.concatenate(parts).tobytes() if parts else _sine_pcm(freq, 0.5, sample_rate=sample_rate).tobytes()
    return pcm, words


def evaluate_degraded_takes(
    *,
    thresholds: dict,
    voice_entry: dict,
    sample_rate: int = 24000,
) -> list[dict]:
    """So sánh take sạch vs take nuốt chữ / quá nhanh / thiếu pause trên fixture lục bát."""
    fixture = load_fixtures(names=["luc_bat"])[0]
    norm = normalize(fixture.text)
    ctx = ScoreContext(
        speech_text=norm.speech_text,
        pause_plan=norm.pause_plan,
        syllable_counts=norm.syllable_counts,
    )
    total_syllables = sum(norm.syllable_counts)
    default_band = tuple((thresholds.get("pitch") or {}).get("default_f0_band") or (0.0, 10000.0))
    band = tuple(voice_entry.get("f0_band") or default_band)
    mid_f0 = 0.5 * (float(band[0]) + float(band[1]))
    tempo_lo = float(thresholds["tempo"]["min_s_per_syllable"])
    tempo_hi = float(thresholds["tempo"]["max_s_per_syllable"])
    mid_tempo = 0.5 * (tempo_lo + tempo_hi)
    lufs_ok = 0.5 * (
        float(thresholds["clean"]["lufs_min"]) + float(thresholds["clean"]["lufs_max"])
    )
    pause_ok_s = max(float(thresholds["pause"]["min_pause_s"]) + 0.08, 0.30)

    # Phân bổ thời gian mỗi tiếng sao cho (syllable_s + trung bình pause) nằm trong [tempo_lo, tempo_hi].
    total_pause_ok = sum(pause_ok_s for _ in norm.pause_plan) + max(0, total_syllables - 1 - len(norm.pause_plan)) * 0.02
    clean_syll_s = max(0.15, (mid_tempo * total_syllables - total_pause_ok) / total_syllables)
    clean_pcm, clean_words = _build_fixture_audio_and_words(
        norm.speech_text,
        norm.syllable_counts,
        norm.pause_plan,
        syllable_s=clean_syll_s,
        pause_s=pause_ok_s,
        freq=mid_f0,
        sample_rate=sample_rate,
    )
    clean_text = " ".join(strip_tags(norm.speech_text).split())

    # 1) Take nuốt chữ: mất ~25% từ cuối bài -> CER > hard_fail.cer
    tokens = clean_text.split()
    swallowed_text = " ".join(tokens[: max(1, int(len(tokens) * 0.7))])

    # 2) Take quá nhanh: giữ pause đủ chuẩn nhưng đọc rất gấp -> tempo < tempo_lo
    fast_target_tempo = max(0.10, tempo_lo * 0.45)
    fast_syll_s = max(0.05, (fast_target_tempo * total_syllables - total_pause_ok) / total_syllables)
    fast_pcm, fast_words = _build_fixture_audio_and_words(
        norm.speech_text,
        norm.syllable_counts,
        norm.pause_plan,
        syllable_s=fast_syll_s,
        pause_s=pause_ok_s,
        freq=mid_f0,
        sample_rate=sample_rate,
    )

    # 3) Take thiếu pause: liên tục không khoảng lặng, words sát nhau -> missing >= missing_hard_fail
    no_pause_pcm, no_pause_words = _build_fixture_audio_and_words(
        norm.speech_text,
        norm.syllable_counts,
        [],
        syllable_s=clean_syll_s,
        pause_s=0.02,
        freq=mid_f0,
        sample_rate=sample_rate,
    )

    cases = [
        ("clean", clean_pcm, clean_text, clean_words),
        ("swallowed_word", clean_pcm, swallowed_text, clean_words),
        ("too_fast", fast_pcm, clean_text, fast_words),
        ("missing_pauses", no_pause_pcm, clean_text, no_pause_words),
    ]

    results: list[dict] = []
    for idx, (case_name, pcm, text_hyp, words) in enumerate(cases):
        audio = AudioResult(
            audio=pcm,
            format="pcm",
            sample_rate=sample_rate,
            channels=1,
            sampwidth=2,
            duration_s=len(pcm) / 2 / sample_rate,
            cost=Cost(usd=0.0, source="n/a"),
        )
        score = score_take(
            take_index=idx,
            audio=audio,
            transcript=TranscriptResult(text=text_hyp, words=words),
            context=ctx,
            voice_entry=voice_entry,
            thresholds=thresholds,
            lufs=lufs_ok,
        )
        results.append(
            {
                "case": case_name,
                "total": score.total,
                "hard_fail": score.hard_fail,
                "breakdown": score.breakdown,
                "metrics": score.metrics,
                "notes": score.notes,
            }
        )
    return results


def summarize_calibration(fixtures_data: list[dict]) -> dict:
    """Tổng hợp min/median/max các metric Score trên toàn bộ Take đã chấm."""
    metric_keys = (
        "cer",
        "tempo_s_per_syllable",
        "f0_median_hz",
        "f0_std_hz",
        "lufs",
        "peak_dbfs",
        "noise_floor_dbfs",
        "clip_ratio",
        "duration_s",
    )
    buckets: dict[str, list[float]] = {k: [] for k in (*metric_keys, "total", "pause_ratio")}
    take_count = 0
    hard_fail_count = 0
    unscored_count = 0

    for fixture in fixtures_data:
        for take in fixture.get("takes", []):
            take_count += 1
            if take.get("unscored"):
                unscored_count += 1
                continue
            if take.get("hard_fail"):
                hard_fail_count += 1
            if take.get("total") is not None:
                buckets["total"].append(float(take["total"]))
            metrics = take.get("metrics") or {}
            for key in metric_keys:
                val = metrics.get(key)
                if val is not None:
                    buckets[key].append(float(val))
            exp = metrics.get("pause_expected")
            act = metrics.get("pause_actual")
            if exp:
                buckets["pause_ratio"].append(min(float(act or 0), float(exp)) / float(exp))

    stats: dict[str, dict] = {}
    for key, values in buckets.items():
        if not values:
            continue
        stats[key] = {
            "count": len(values),
            "min": min(values),
            "median": statistics.median(values),
            "max": max(values),
        }

    return {
        "take_count": take_count,
        "hard_fail_count": hard_fail_count,
        "unscored_count": unscored_count,
        "metrics": stats,
    }


def _collect_fixture_entry(name: str, meter: str, job_dir: Path, manifest: dict) -> dict:
    takes_out: list[dict] = []
    for take in manifest.get("takes", []):
        score = take.get("score") or {}
        takes_out.append(
            {
                "take_index": take.get("index"),
                "duration_s": take.get("duration_s"),
                "tts_cost_usd": take.get("cost_usd", 0.0),
                "asr_cost_usd": take.get("asr_cost_usd", 0.0),
                "transcript_text": (take.get("transcript") or {}).get("text", ""),
                "total": score.get("total"),
                "hard_fail": score.get("hard_fail"),
                "unscored": score.get("unscored", False),
                "breakdown": score.get("breakdown") or {},
                "metrics": score.get("metrics") or {},
                "notes": score.get("notes") or [],
            }
        )
    return {
        "name": name,
        "meter": meter,
        "job_id": manifest.get("job_id", job_dir.name),
        "job_dir": str(job_dir),
        "syllable_counts": manifest.get("syllable_counts") or [],
        "selected_take": manifest.get("selected_take"),
        "selected_mode": manifest.get("selected_mode"),
        "cost": manifest.get("cost") or {},
        "takes": takes_out,
    }


async def run_calibration(
    *,
    fixtures: Sequence[FixtureSpec],
    tts_provider,
    asr_provider,
    voice: str,
    style: str | None,
    voice_entry: dict,
    thresholds: dict,
    takes: int = 1,
    out_dir: Path | str = "jobs/calibration",
    cache_dir: Path | str = "cache",
    provider_name: str = "gemini",
    model: str = "gemini-3.8-flash-tts",
    concurrency: int = 2,
    compute_lufs: bool = True,
) -> dict:
    """Chạy render + ASR + score_job trên bộ fixture và xuất calibration_report.json."""
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    cache = TTSCache(Path(cache_dir))

    fixture_entries: list[dict] = []
    for spec in fixtures:
        job_dir = out_path / f"cal-{spec.name}-{secrets.token_hex(3)}"
        await run_job(
            spec.text,
            provider=tts_provider,
            voice=voice,
            style=style,
            takes=takes,
            job_dir=job_dir,
            title=spec.name,
            cache=cache,
            provider_name=provider_name,
            model=model,
            concurrency=concurrency,
        )
        await score_job(
            job_dir,
            asr_provider=asr_provider,
            voice_entry=voice_entry,
            thresholds=thresholds,
            compute_lufs=compute_lufs,
        )
        manifest = JobStore(job_dir).read()
        fixture_entries.append(_collect_fixture_entry(spec.name, spec.meter, job_dir, manifest))

    report = {
        "fixtures": fixture_entries,
        "summary": summarize_calibration(fixture_entries),
        "degraded_evidence": evaluate_degraded_takes(
            thresholds=thresholds, voice_entry=voice_entry
        ),
    }
    (out_path / "calibration_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report


def evaluate_job_with_thresholds(
    job_dir: Path | str,
    *,
    voice_entry: dict,
    thresholds: dict,
    compute_lufs: bool = True,
) -> dict:
    """Chấm lại một Job có sẵn từ WAV + `asr/takeN.json` trên bộ ngưỡng mới (0đ, không sửa file)."""
    jdir = Path(job_dir)
    manifest = JobStore(jdir).read()
    speech_path = jdir / "speech_text.txt"
    speech_text = (
        speech_path.read_text(encoding="utf-8")
        if speech_path.exists()
        else manifest.get("speech_text") or ""
    )
    plan_raw = json.loads((jdir / "pause_plan.json").read_text(encoding="utf-8"))
    context = ScoreContext(
        speech_text=speech_text,
        pause_plan=[PauseEvent(**item) for item in plan_raw],
        syllable_counts=manifest.get("syllable_counts") or [],
    )
    takes_out: list[dict] = []
    for take in manifest.get("takes", []):
        index = int(take["index"])
        wav_path = jdir / (take.get("audio") or f"take{index + 1}.wav")
        pcm, sr, ch, sw = wav_bytes_to_pcm(wav_path.read_bytes())
        dur = wav_duration_s(pcm, sr, ch, sw)
        asr_path = jdir / "asr" / f"take{index + 1}.json"
        transcript = None
        if asr_path.exists():
            stored = json.loads(asr_path.read_text(encoding="utf-8"))
            transcript = TranscriptResult(
                text=stored.get("text", ""),
                words=stored.get("words", []),
                cost=Cost(**stored["cost"]) if stored.get("cost") else None,
                request_id=stored.get("request_id", ""),
            )
        elif take.get("transcript"):
            stored = take["transcript"]
            transcript = TranscriptResult(
                text=stored.get("text", ""),
                words=stored.get("words", []),
            )
        audio = AudioResult(
            audio=pcm,
            format="pcm",
            sample_rate=sr,
            channels=ch,
            sampwidth=sw,
            duration_s=dur,
            cost=Cost(usd=0.0, source="n/a"),
        )
        lufs = measure_lufs(pcm, sr, ch, sw) if compute_lufs else None
        score = score_take(
            take_index=index,
            audio=audio,
            transcript=transcript,
            context=context,
            voice_entry=voice_entry,
            thresholds=thresholds,
            lufs=lufs,
            pause_repair=(take.get("score") or {}).get("metrics", {}).get("pause_repair"),
        )
        takes_out.append(
            {
                "take_index": index,
                "duration_s": dur,
                "total": score.total,
                "hard_fail": score.hard_fail,
                "unscored": score.unscored,
                "breakdown": score.breakdown,
                "metrics": score.metrics,
                "notes": score.notes,
            }
        )
    return {
        "name": manifest.get("title") or jdir.name,
        "meter": manifest.get("meter") or detect_meter(context.syllable_counts),
        "job_id": manifest.get("job_id", jdir.name),
        "job_dir": str(jdir),
        "takes": takes_out,
    }


def _build_fake_providers(fixtures: Sequence[FixtureSpec], takes: int):
    """Tạo cặp fake TTS + fake ASR đồng bộ cho chạy thử `--fake` không tốn tiền."""
    expected_texts: list[str] = []
    for spec in fixtures:
        norm = normalize(spec.text)
        clean = " ".join(strip_tags(norm.speech_text).split())
        expected_texts.extend([clean] * takes)

    class _CalFakeTTS(FakeTTSProvider):
        def __init__(self):
            super().__init__(duration_s=1.0, sample_rate=24000, cost_usd=0.001)

        async def synthesize(self, text: str, voice: str, style: str | None = None, **options) -> AudioResult:
            self.calls.append((text, voice, style))
            parts = []
            tokens = text.replace("<short pause>", " <PAUSE> ").replace("<long pause>", " <LONG> ").split()
            for tok in tokens:
                if tok == "<PAUSE>":
                    parts.append(_silence_pcm(0.35))
                elif tok == "<LONG>":
                    parts.append(_silence_pcm(0.70))
                else:
                    parts.append(_sine_pcm(178.0, 0.55))
                    parts.append(_silence_pcm(0.02))
            pcm = np.concatenate(parts).tobytes() if parts else _sine_pcm(178.0, 1.0).tobytes()
            dur = len(pcm) / 2 / 24000
            return AudioResult(
                audio=pcm,
                format="pcm",
                sample_rate=24000,
                channels=1,
                sampwidth=2,
                duration_s=dur,
                cost=Cost(usd=self.cost_usd, source="estimated-from-usage", output_tokens=int(dur * 25)),
                request_id=f"fake-tts-{len(self.calls)}",
            )

    class _CalFakeASR(FakeASRProvider):
        async def transcribe(self, audio: bytes, sample_rate: int, language: str | None = None, **options) -> TranscriptResult:
            self.calls.append((len(audio), sample_rate))
            idx = len(self.calls) - 1
            text = expected_texts[idx] if idx < len(expected_texts) else ""
            return TranscriptResult(
                text=text,
                words=[],
                cost=Cost(usd=self.cost_usd, source="estimated-from-usage"),
                request_id=f"fake-asr-{idx + 1}",
            )

    return _CalFakeTTS(), _CalFakeASR()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="short-poem-calibrate",
        description="M5: hiệu chuẩn Score trên 3 fixture (lục bát, thất ngôn, tự do).",
    )
    parser.add_argument("--fixtures-dir", default=None)
    parser.add_argument("--fixtures", nargs="*", default=None, help="chọn subset fixture (luc_bat that_ngon tu_do)")
    parser.add_argument("--takes", type=int, default=1, help="số Take mỗi fixture (mặc định 1)")
    parser.add_argument("--out", default="jobs/calibration")
    parser.add_argument("--cache", default="cache")
    parser.add_argument("--fake", action="store_true", help="chạy thử bằng fake provider, không gọi mạng")
    parser.add_argument("--rescore", nargs="+", default=None, help="chấm lại job có sẵn từ WAV + ASR cache")
    parser.add_argument("--write-rescore", action="store_true", help="ghi đè scores.json/manifest.json khi --rescore")
    parser.add_argument("--evidence", action="store_true", help="chạy kiểm chứng take sạch vs degraded")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    config = Config.load()
    thresholds = load_thresholds()
    default_band = (thresholds.get("pitch") or {}).get("default_f0_band") or [0.0, 10000.0]
    voice_entry = config.voice_entry() or {
        "voice_id": config.voice_id() or "default",
        "f0_band": list(default_band),
    }

    if args.rescore:
        if args.write_rescore:
            fake_asr = FakeASRProvider()
            entries = []
            for jdir in args.rescore:
                asyncio.run(
                    score_job(
                        jdir,
                        asr_provider=fake_asr,
                        voice_entry=voice_entry,
                        thresholds=thresholds,
                        force_asr=False,
                    )
                )
                manifest = JobStore(Path(jdir)).read()
                entries.append(
                    _collect_fixture_entry(
                        manifest.get("title") or Path(jdir).name,
                        manifest.get("meter") or "",
                        Path(jdir),
                        manifest,
                    )
                )
        else:
            entries = [
                evaluate_job_with_thresholds(
                    jdir, voice_entry=voice_entry, thresholds=thresholds
                )
                for jdir in args.rescore
            ]
        report = {
            "fixtures": entries,
            "summary": summarize_calibration(entries),
        }
        if args.evidence:
            report["degraded_evidence"] = evaluate_degraded_takes(
                thresholds=thresholds, voice_entry=voice_entry
            )
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            for item in entries:
                for t in item["takes"]:
                    m = t["metrics"]
                    print(
                        f"{item['name']} take{t['take_index'] + 1}: total={t['total']:.3f} "
                        f"hf={t['hard_fail']} cer={m['cer']:.3f} tempo={m['tempo_s_per_syllable']:.2f} "
                        f"f0={m['f0_median_hz']}/{m['f0_std_hz']} lufs={m['lufs']} "
                        f"pause={m['pause_actual']}/{m['pause_expected']} notes={t['notes']}"
                    )
            print("summary:", json.dumps(report["summary"], ensure_ascii=False))
        return 0

    if args.evidence and not args.fake and args.fixtures is None:
        evidence = evaluate_degraded_takes(thresholds=thresholds, voice_entry=voice_entry)
        if args.json:
            print(json.dumps(evidence, ensure_ascii=False, indent=2))
        else:
            for item in evidence:
                m = item["metrics"]
                print(
                    f"{item['case']}: total={item['total']:.3f} hard_fail={item['hard_fail']} "
                    f"cer={m['cer']:.3f} tempo={m['tempo_s_per_syllable']:.2f} "
                    f"pause={m['pause_actual']}/{m['pause_expected']} notes={item['notes']}"
                )
        return 0

    fixtures = load_fixtures(args.fixtures_dir, names=args.fixtures)
    takes = max(1, min(args.takes, config.takes_max))
    voice = config.voice_id() or ("fake-voice" if args.fake else "")
    if not voice:
        sys.exit("thiếu giọng: set TTS_VOICE hoặc chọn trong presets/voices.yaml")

    if args.fake:
        tts_provider, asr_provider = _build_fake_providers(fixtures, takes)
        provider_name = "fake"
        model = "fake-tts"
    else:
        try:
            tts_provider = build_provider(config, fake=False)
            asr_provider = build_asr_provider(config, fake=False)
        except (ValueError, ASRConfigError) as exc:
            sys.exit(f"Không tạo được provider: {exc}. Kiểm tra GEMINI_API_KEY trong .env.")
        provider_name = config.tts_provider
        model = config.tts_model

    try:
        report = asyncio.run(
            run_calibration(
                fixtures=fixtures,
                tts_provider=tts_provider,
                asr_provider=asr_provider,
                voice=voice,
                style=config.tts_style,
                voice_entry=voice_entry,
                thresholds=thresholds,
                takes=takes,
                out_dir=args.out,
                cache_dir=args.cache,
                provider_name=provider_name,
                model=model,
                concurrency=config.tts_concurrency,
                compute_lufs=True,
            )
        )
    except ProviderHTTPError as exc:
        sys.exit(provider_error_message(exc))

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for item in report["fixtures"]:
            print(f"=== {item['name']} ({item['meter']}) job={item['job_id']} ===")
            for t in item["takes"]:
                m = t["metrics"]
                print(
                    f"  take{t['take_index'] + 1}: total={t['total']:.3f} hf={t['hard_fail']} "
                    f"cer={m['cer']:.3f} tempo={m['tempo_s_per_syllable']:.2f} "
                    f"f0={m['f0_median_hz']}/{m['f0_std_hz']} lufs={m['lufs']} "
                    f"peak={m['peak_dbfs']:.1f} noise={m['noise_floor_dbfs']:.1f} "
                    f"pause={m['pause_actual']}/{m['pause_expected']} notes={t['notes']}"
                )
        print("summary:", json.dumps(report["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
