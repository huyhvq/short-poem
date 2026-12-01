"""Tests cho pipeline.calibrate (chỉ dùng fake provider + PCM tổng hợp, không gọi mạng)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from pipeline.calibrate import (
    evaluate_degraded_takes,
    load_fixtures,
    run_calibration,
    summarize_calibration,
)
from pipeline.fakes import FakeASRProvider, FakeTTSProvider
from pipeline.normalize import normalize
from pipeline.score import load_thresholds, strip_tags
from pipeline.types import AudioResult, Cost, TranscriptResult

SR = 24000
VOICE_ENTRY = {"voice_id": "test-voice", "f0_band": [158, 198]}


def _voiced_pcm(freq: float = 178.0, seconds: float = 0.6, amp: float = 0.2) -> np.ndarray:
    t = np.arange(int(SR * seconds)) / SR
    return (amp * 32767 * np.sin(2 * np.pi * freq * t)).astype(np.int16)


def _silence(seconds: float) -> np.ndarray:
    return np.zeros(int(SR * seconds), dtype=np.int16)


class _StructuredFakeTTS(FakeTTSProvider):
    """Fake TTS sinh sóng sin 178 Hz kèm khoảng lặng đúng tempo để test calibration."""

    def __init__(self, *, syllable_s: float = 0.45, pause_s: float = 0.35, cost_usd: float = 0.002):
        super().__init__(duration_s=1.0, sample_rate=SR, cost_usd=cost_usd)
        self.syllable_s = syllable_s
        self.pause_s = pause_s

    async def synthesize(self, text: str, voice: str, style: str | None = None, **options) -> AudioResult:
        self.calls.append((text, voice, style))
        call_no = len(self.calls)
        parts: list[np.ndarray] = []
        tokens = text.replace("<short pause>", " <PAUSE> ").replace("<long pause>", " <LONG> ").split()
        for tok in tokens:
            if tok == "<PAUSE>":
                parts.append(_silence(self.pause_s))
            elif tok == "<LONG>":
                parts.append(_silence(self.pause_s * 2))
            else:
                parts.append(_voiced_pcm(seconds=self.syllable_s))
                parts.append(_silence(0.02))
        pcm = np.concatenate(parts).tobytes() if parts else _voiced_pcm(seconds=1.0).tobytes()
        dur = len(pcm) / 2 / SR
        return AudioResult(
            audio=pcm,
            format="pcm",
            sample_rate=SR,
            channels=1,
            sampwidth=2,
            duration_s=dur,
            cost=Cost(usd=self.cost_usd, source="estimated-from-usage", output_tokens=int(dur * 25)),
            request_id=f"fake-tts-{call_no}",
        )


def test_load_fixtures_reads_three_meters_with_4_to_8_lines():
    fixtures = load_fixtures()
    assert [f.name for f in fixtures] == ["luc_bat", "that_ngon", "tu_do"]
    assert [f.meter for f in fixtures] == ["luc_bat", "that_ngon", "tu_do"]
    for spec in fixtures:
        assert 4 <= spec.line_count <= 8
        assert len(spec.syllable_counts) == spec.line_count


def test_load_fixtures_rejects_out_of_range_lines(tmp_path):
    (tmp_path / "luc_bat.txt").write_text("Một dòng\nHai dòng\nBa dòng\n", encoding="utf-8")
    (tmp_path / "that_ngon.txt").write_text("a\n" * 7, encoding="utf-8")
    (tmp_path / "tu_do.txt").write_text("a\n" * 4, encoding="utf-8")
    with pytest.raises(ValueError, match="4–8"):
        load_fixtures(tmp_path)


async def test_run_calibration_runs_all_three_fixtures_with_fakes(tmp_path):
    fixtures = load_fixtures()

    class _FixtureAwareASR(FakeASRProvider):
        def __init__(self):
            super().__init__(cost_usd=0.001)
            self.by_fixture = [
                strip_tags(normalize(f.text).speech_text) for f in fixtures
            ]

        async def transcribe(self, audio: bytes, sample_rate: int, language: str | None = None, **options) -> TranscriptResult:
            self.calls.append((len(audio), sample_rate))
            idx = len(self.calls) - 1
            text = " ".join(self.by_fixture[idx].split())
            return TranscriptResult(
                text=text,
                words=[],
                cost=Cost(usd=self.cost_usd, source="estimated-from-usage"),
                request_id=f"fake-asr-{idx + 1}",
            )

    tts = _StructuredFakeTTS()
    asr = _FixtureAwareASR()
    thresholds = load_thresholds()

    report = await run_calibration(
        fixtures=fixtures,
        tts_provider=tts,
        asr_provider=asr,
        voice="test-voice",
        style="slow",
        voice_entry=VOICE_ENTRY,
        thresholds=thresholds,
        takes=1,
        out_dir=tmp_path / "cal",
        cache_dir=tmp_path / "cache",
        provider_name="fake",
        model="fake-tts",
        compute_lufs=False,
    )

    assert len(tts.calls) == 3
    assert len(asr.calls) == 3
    assert len(report["fixtures"]) == 3
    assert [item["name"] for item in report["fixtures"]] == ["luc_bat", "that_ngon", "tu_do"]
    assert all(item["takes"][0]["metrics"]["cer"] == pytest.approx(0.0) for item in report["fixtures"])
    assert (tmp_path / "cal" / "calibration_report.json").exists()
    saved = json.loads((tmp_path / "cal" / "calibration_report.json").read_text(encoding="utf-8"))
    assert saved["summary"]["take_count"] == 3


def test_summarize_calibration_computes_metric_ranges():
    fixtures_data = [
        {
            "name": "luc_bat",
            "meter": "luc_bat",
            "takes": [
                {
                    "total": 0.9,
                    "hard_fail": False,
                    "metrics": {
                        "cer": 0.0,
                        "tempo_s_per_syllable": 0.70,
                        "f0_median_hz": 176.0,
                        "f0_std_hz": 55.0,
                        "lufs": -21.5,
                        "peak_dbfs": -3.0,
                        "noise_floor_dbfs": -80.0,
                        "pause_expected": 9,
                        "pause_actual": 9,
                    },
                }
            ],
        },
        {
            "name": "that_ngon",
            "meter": "that_ngon",
            "takes": [
                {
                    "total": 0.85,
                    "hard_fail": False,
                    "metrics": {
                        "cer": 0.02,
                        "tempo_s_per_syllable": 0.80,
                        "f0_median_hz": 170.0,
                        "f0_std_hz": 65.0,
                        "lufs": -22.0,
                        "peak_dbfs": -5.0,
                        "noise_floor_dbfs": -75.0,
                        "pause_expected": 11,
                        "pause_actual": 10,
                    },
                }
            ],
        },
    ]
    summary = summarize_calibration(fixtures_data)
    assert summary["take_count"] == 2
    assert summary["hard_fail_count"] == 0
    assert summary["metrics"]["cer"]["max"] == pytest.approx(0.02)
    assert summary["metrics"]["tempo_s_per_syllable"]["min"] == pytest.approx(0.70)
    assert summary["metrics"]["tempo_s_per_syllable"]["max"] == pytest.approx(0.80)
    assert summary["metrics"]["f0_std_hz"]["max"] == pytest.approx(65.0)


def test_evaluate_degraded_takes_distinguishes_clean_vs_degraded():
    thresholds = load_thresholds()
    evidence = evaluate_degraded_takes(thresholds=thresholds, voice_entry=VOICE_ENTRY)
    by_case = {item["case"]: item for item in evidence}

    assert set(by_case) == {"clean", "swallowed_word", "too_fast", "missing_pauses"}
    clean = by_case["clean"]
    assert clean["hard_fail"] is False
    assert clean["metrics"]["cer"] == pytest.approx(0.0)

    swallowed = by_case["swallowed_word"]
    assert swallowed["hard_fail"] is True
    assert swallowed["metrics"]["cer"] > thresholds["hard_fail"]["cer"]
    assert swallowed["total"] < clean["total"]

    fast = by_case["too_fast"]
    assert fast["metrics"]["tempo_s_per_syllable"] < thresholds["tempo"]["min_s_per_syllable"]
    assert fast["breakdown"]["tempo"] < clean["breakdown"]["tempo"]
    assert fast["total"] < clean["total"]

    no_pause = by_case["missing_pauses"]
    assert no_pause["hard_fail"] is True
    assert no_pause["metrics"]["pause_missing"] >= thresholds["pause"]["missing_hard_fail"]
    assert no_pause["total"] < clean["total"]
