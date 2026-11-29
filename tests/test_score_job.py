import json

import numpy as np
import pytest

from pipeline.audio import pcm_to_wav_bytes
from pipeline.fakes import FakeASRProvider
from pipeline.score import load_thresholds
from pipeline.score_job import score_job

SR = 24000
SPEECH = (
    "Trăm năm trong cõi người TA <short pause> "
    "Chữ tài chữ mệnh khéo là ghét NHAU."
)
TRANSCRIPT = "Trăm năm trong cõi người TA Chữ tài chữ mệnh khéo là ghét NHAU."


def _tone(seconds=0.6):
    t = np.arange(int(SR * seconds)) / SR
    return (0.3 * 32767 * np.sin(2 * np.pi * 220 * t)).astype(np.int16)


def _pcm(*parts):
    return np.concatenate(parts).tobytes()


def _make_job(tmp_path):
    job = tmp_path / "job"
    job.mkdir()
    pcm = _pcm(_tone(0.6), np.zeros(int(SR * 0.3), dtype=np.int16), _tone(0.6))
    (job / "take1.wav").write_bytes(pcm_to_wav_bytes(pcm, SR, 1, 2))
    (job / "manifest.json").write_text(
        json.dumps({"takes": [{"index": 0}], "syllable_counts": [6, 8], "speech_text": SPEECH}),
        encoding="utf-8",
    )
    (job / "speech_text.txt").write_text(SPEECH, encoding="utf-8")
    (job / "pause_plan.json").write_text(
        json.dumps(
            [
                {
                    "kind": "nghi_dong",
                    "line_index": 0,
                    "syllable_position": 6,
                    "target_seconds": 0.35,
                }
            ]
        ),
        encoding="utf-8",
    )
    return job


async def test_score_job_writes_scores_and_selected(tmp_path):
    job = _make_job(tmp_path)
    asr = FakeASRProvider(transcript=TRANSCRIPT)
    payload, scores = await score_job(
        job,
        asr_provider=asr,
        voice_entry={"f0_band": [150, 260]},
        thresholds=load_thresholds(),
        compute_lufs=False,
    )

    assert asr.calls  # ASR đã được gọi
    assert (job / "scores.json").exists()
    assert len(payload["scores"]) == 1
    assert payload["selected_take"] == 0
    assert scores[0].unscored is False

    manifest = json.loads((job / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["selected_take"] == 0
    assert len(manifest["scores"]) == 1


async def test_score_job_reuses_transcript(tmp_path):
    job = _make_job(tmp_path)
    asr = FakeASRProvider(transcript=TRANSCRIPT)
    kwargs = dict(
        asr_provider=asr,
        voice_entry={"f0_band": [150, 260]},
        thresholds=load_thresholds(),
        compute_lufs=False,
    )
    await score_job(job, **kwargs)
    assert len(asr.calls) == 1

    payload, _ = await score_job(job, **kwargs)
    assert len(asr.calls) == 1  # đọc transcript đã lưu, không gọi ASR lại
    assert payload["asr_cost_usd"] == 0.0
    assert (job / "asr" / "take1.json").exists()


async def test_score_job_cost_log_records_asr_attempts(tmp_path):
    job = _make_job(tmp_path)
    asr = FakeASRProvider(transcript=TRANSCRIPT, cost_usd=0.002)
    await score_job(
        job,
        asr_provider=asr,
        voice_entry={"f0_band": [150, 260]},
        thresholds=load_thresholds(),
        compute_lufs=False,
    )

    entries = [
        json.loads(line)
        for line in (job / "cost_log.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(entries) == 1
    assert entries[0]["stage"] == "asr"
    assert entries[0]["attempt"] == 0
    assert entries[0]["status"] == 200
    assert entries[0]["cost_usd"] == pytest.approx(0.002)
    assert entries[0]["error"] == ""


async def test_score_job_cost_log_records_failed_asr_attempt(tmp_path):
    job = _make_job(tmp_path)
    asr = FakeASRProvider(fail_on={1: RuntimeError("asr down")})
    await score_job(
        job,
        asr_provider=asr,
        voice_entry={"f0_band": [150, 260]},
        thresholds=load_thresholds(),
        compute_lufs=False,
    )

    entries = [
        json.loads(line)
        for line in (job / "cost_log.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(entries) == 1
    assert entries[0]["stage"] == "asr"
    assert entries[0]["status"] == 0
    assert entries[0]["error"] == "asr down"


async def test_score_job_unscored_when_asr_fails(tmp_path):
    job = _make_job(tmp_path)
    asr = FakeASRProvider(fail_on={1: RuntimeError("asr down")})
    payload, scores = await score_job(
        job,
        asr_provider=asr,
        voice_entry={"f0_band": [150, 260]},
        thresholds=load_thresholds(),
        compute_lufs=False,
    )

    assert scores[0].unscored is True
    assert payload["selected_take"] is None
