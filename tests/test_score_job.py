import json

import numpy as np
import pytest

from pipeline.audio import pcm_to_wav_bytes
from pipeline.cache import TTSCache
from pipeline.config import Config
from pipeline.fakes import FakeASRProvider, FakeTTSProvider
from pipeline.render import run_job
from pipeline.retry import ProviderHTTPError
from pipeline.score import load_thresholds
from pipeline.score_job import (
    ASRCapabilityError,
    ASRConfigError,
    build_asr_provider,
    main,
    score_job,
)
from pipeline.types import ASRCapabilities, AttemptRecord, Cost

SR = 24000
POEM = "Trăm năm trong cõi người ta\nChữ tài chữ mệnh khéo là ghét nhau"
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
    words = [
        {"text": "Trăm", "start": 0.0, "end": 0.4},
        {"text": "năm", "start": 0.4, "end": 0.8},
    ]
    asr = FakeASRProvider(transcript=TRANSCRIPT, words=words)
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

    assert manifest["schema_version"] == 2
    assert manifest["selected_mode"] == "auto"
    assert manifest["stages"]["score"]["status"] == "done"
    take = manifest["takes"][0]
    assert take["score"]["take_index"] == 0
    assert take["transcript"]["text"] == TRANSCRIPT
    assert take["transcript"]["words"] == words
    assert take["transcript"]["request_id"] == "fake-asr-1"
    assert take["transcript"]["cost"]["usd"] == pytest.approx(0.001)
    assert take["asr_status"] == "ok"
    assert take["asr_cost_usd"] == pytest.approx(0.001)
    assert take["asr_attempt_cost_usd"] == pytest.approx(0.001)
    assert take["selected"] is True
    assert manifest["cost"]["asr"] == pytest.approx(0.001)
    assert manifest["cost"]["tts"] == 0.0
    assert manifest["cost"]["total"] == pytest.approx(0.001)
    assert manifest["cost_usd"] == pytest.approx(0.001)


async def test_score_job_preserves_render_fields(tmp_path):
    job = tmp_path / "job"
    rendered, _ = await run_job(
        POEM,
        provider=FakeTTSProvider(duration_s=1.0, cost_usd=0.002),
        voice="fake-voice",
        style="slow",
        takes=2,
        job_dir=job,
        run_nonce="n",
        provider_name="fake",
        model="fake-model",
    )
    render_take = rendered["takes"][0]

    await score_job(
        job,
        asr_provider=FakeASRProvider(transcript=TRANSCRIPT),
        voice_entry={"f0_band": [150, 260]},
        thresholds=load_thresholds(),
        compute_lufs=False,
    )

    saved = json.loads((job / "manifest.json").read_text(encoding="utf-8"))
    take = saved["takes"][0]
    assert take["take_id"] == render_take["take_id"]
    assert take["audio"] == "take1.wav"
    assert take["provider"] == render_take["provider"]
    assert take["duration_s"] == pytest.approx(render_take["duration_s"])
    assert take["attempts"] == render_take["attempts"]
    assert take["cost_usd"] == pytest.approx(render_take["cost_usd"])
    assert take["score"] is not None
    assert take["transcript"]["text"] == TRANSCRIPT
    assert saved["cost"]["tts"] == pytest.approx(rendered["cost"]["tts"])
    assert saved["cost"]["asr"] > 0
    assert saved["cost"]["total"] == pytest.approx(
        saved["cost"]["tts"] + saved["cost"]["asr"]
    )
    assert saved["state"] == "done"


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
    assert payload["asr_total_cost_usd"] == pytest.approx(0.001)
    assert (job / "asr" / "take1.json").exists()

    manifest = json.loads((job / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["cost"]["asr"] == pytest.approx(0.001)
    assert manifest["asr_cost_usd"] == pytest.approx(0.001)
    take = manifest["takes"][0]
    assert take["asr_status"] == "ok"
    assert take["asr_cost_usd"] == pytest.approx(0.001)
    assert take["asr_attempt_cost_usd"] == 0.0  # lần chấm này không gọi ASR lại


async def test_score_job_manual_edit_refreshes_asr_skips_repair_and_never_caches(
    tmp_path, monkeypatch
):
    job = _make_job(tmp_path)
    manifest_path = job / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["takes"][0].update(
        {
            "take_id": "manual-tid",
            "manual_edit": {
                "at": "2026-12-02T10:00:00.000Z",
                "original_file": "take1.pre_edit.wav",
                "duration_s": 1.5,
            },
            "score_status": "stale",
        }
    )
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    asr_dir = job / "asr"
    asr_dir.mkdir()
    (asr_dir / "take1.json").write_text(
        json.dumps({"text": "TRANSCRIPT CŨ", "words": []}), encoding="utf-8"
    )

    words = [
        {"text": "Trăm", "start": 0.0, "end": 0.4},
        {"text": "năm", "start": 0.4, "end": 0.8},
    ]
    asr = FakeASRProvider(transcript=TRANSCRIPT, words=words)
    repair_calls: list[str] = []

    def tracking_repair(pcm, sample_rate, **kwargs):
        repair_calls.append("called")
        return pcm, [], kwargs.get("words") or []

    put_calls: list[str] = []
    original_put = TTSCache.put

    def tracking_put(self, tid, result, **kwargs):
        put_calls.append(tid)
        return original_put(self, tid, result, **kwargs)

    monkeypatch.setattr("pipeline.score_job.repair_take_pauses", tracking_repair)
    monkeypatch.setattr(TTSCache, "put", tracking_put)

    await score_job(
        job,
        asr_provider=asr,
        voice_entry={"f0_band": [150, 260]},
        thresholds=load_thresholds(),
        compute_lufs=False,
        cache=TTSCache(tmp_path / "cache"),
    )

    assert len(asr.calls) == 1  # bỏ qua asr/take1.json cũ, gọi lại trên audio đã sửa
    assert repair_calls == []  # pause repair tắt cho Take sửa tay
    assert "manual-tid" not in put_calls  # không ghi audio sửa tay vào cache dùng chung

    saved = json.loads(manifest_path.read_text(encoding="utf-8"))
    take = saved["takes"][0]
    assert take["transcript"]["text"] == TRANSCRIPT
    assert take["score_status"] == "ok"
    assert take["manual_edit"]["original_file"] == "take1.pre_edit.wav"
    assert take["manual_edit"]["at"] == "2026-12-02T10:00:00.000Z"
    assert take["score"]["metrics"]["pause_repair"] == []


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


async def test_score_failure_marks_stage_failed_and_keeps_takes(tmp_path):
    job = _make_job(tmp_path)
    (job / "pause_plan.json").unlink()

    with pytest.raises(FileNotFoundError):
        await score_job(
            job,
            asr_provider=FakeASRProvider(transcript=TRANSCRIPT),
            voice_entry={"f0_band": [150, 260]},
            thresholds=load_thresholds(),
            compute_lufs=False,
        )

    manifest = json.loads((job / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["state"] == "partial"
    assert manifest["stages"]["score"]["status"] == "failed"
    assert "pause_plan.json" in manifest["stages"]["score"]["error"]
    assert manifest["takes"]
    assert any(error["stage"] == "score" for error in manifest["errors"])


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
    assert payload["selected_mode"] is None
    manifest = json.loads((job / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["selected_mode"] is None
    assert "Unscored" in manifest["selected_reason"]
    assert manifest["takes"][0]["score"]["unscored"] is True
    assert manifest["takes"][0]["transcript"] is None
    assert manifest["takes"][0]["asr_status"] == "unscored"
    assert manifest["takes"][0]["asr_cost_usd"] == 0.0
    assert manifest["takes"][0]["asr_attempt_cost_usd"] == 0.0


async def test_score_job_best_effort_when_all_takes_hard_fail(tmp_path):
    job = _make_job(tmp_path)
    payload, scores = await score_job(
        job,
        asr_provider=FakeASRProvider(transcript="hoàn toàn sai lệch"),
        voice_entry={"f0_band": [150, 260]},
        thresholds=load_thresholds(),
        compute_lufs=False,
    )

    assert scores[0].hard_fail is True
    assert payload["selected_take"] == 0
    assert payload["selected_mode"] == "best_effort"
    assert payload["selected_reason"]

    manifest = json.loads((job / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["selected_take"] == 0
    assert manifest["selected_mode"] == "best_effort"
    assert manifest["selected_reason"]
    assert manifest["takes"][0]["selected"] is True


async def test_score_job_repairs_pauses_and_updates_audio(tmp_path):
    job = _make_job(tmp_path)
    words = []
    t = 0.0
    for i in range(14):
        start = t
        end = t + 0.08
        words.append({"text": f"w{i}", "start": start, "end": end})
        t = end + 0.01
    # Boundary sau Tiếng thứ 6 (index 5) chỉ có 0,05s -> phải repair lên 0,22s.
    words[5]["end"] = 0.50
    words[6]["start"] = 0.55
    original = (job / "take1.wav").read_bytes()

    await score_job(
        job,
        asr_provider=FakeASRProvider(transcript=TRANSCRIPT, words=words),
        voice_entry={"f0_band": [150, 260]},
        thresholds=load_thresholds(),
        compute_lufs=False,
    )

    repaired = (job / "take1.wav").read_bytes()
    assert len(repaired) > len(original)
    manifest = json.loads((job / "manifest.json").read_text(encoding="utf-8"))
    take = manifest["takes"][0]
    assert take["score"]["metrics"]["pause_repair"]
    assert take["score"]["metrics"]["pause_repair"][0]["verified"] is True
    assert take["score"]["metrics"]["pause_gate_ok"] is True
    assert take["score"]["metrics"]["pause_actual"] == 1
    assert take["duration_s"] == pytest.approx(
        take["score"]["metrics"]["duration_s"]
    )
    assert take["duration_s"] > 1.5


async def test_score_job_keeps_failed_asr_attempt_cost(tmp_path):
    job = _make_job(tmp_path)
    failure = ProviderHTTPError(
        429,
        "quota",
        attempts=[
            AttemptRecord(
                attempt=0,
                status=429,
                cost=Cost(usd=0.0005, source="estimated-from-usage"),
                error="quota",
            )
        ],
    )
    asr = FakeASRProvider(fail_on={1: failure})

    await score_job(
        job,
        asr_provider=asr,
        voice_entry={"f0_band": [150, 260]},
        thresholds=load_thresholds(),
        compute_lufs=False,
    )

    take = json.loads((job / "manifest.json").read_text(encoding="utf-8"))["takes"][0]
    assert take["asr_status"] == "unscored"
    assert take["asr_cost_usd"] == 0.0  # không có transcript thành công
    assert take["asr_attempt_cost_usd"] == pytest.approx(0.0005)


def test_build_asr_provider_unknown_name_is_friendly_config_error():
    with pytest.raises(ASRConfigError) as exc_info:
        build_asr_provider(Config(asr_provider="xyz"))

    message = str(exc_info.value)
    assert 'ASR provider "xyz" chưa hỗ trợ' in message
    assert "gemini" in message


def test_main_exits_cleanly_for_unknown_asr_provider(monkeypatch, capsys):
    monkeypatch.setenv("ASR_PROVIDER", "xyz")

    with pytest.raises(SystemExit) as exc_info:
        main(["job"])

    assert 'ASR provider "xyz" chưa hỗ trợ' in str(exc_info.value)
    captured = capsys.readouterr()
    assert "Traceback" not in captured.out + captured.err


async def test_score_job_fails_fast_when_asr_lacks_word_timestamps(tmp_path):
    job = _make_job(tmp_path)
    asr = FakeASRProvider(transcript=TRANSCRIPT)
    asr.capabilities = ASRCapabilities(
        supports_word_timestamps=False,
        languages=("vi-VN",),
    )

    with pytest.raises(ASRCapabilityError, match="word timestamps"):
        await score_job(
            job,
            asr_provider=asr,
            voice_entry={"f0_band": [150, 260]},
            thresholds=load_thresholds(),
            compute_lufs=False,
        )

    assert asr.calls == []  # fail-fast trước khi tốn tiền gọi ASR
    manifest = json.loads((job / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["takes"]
    assert manifest["stages"]["score"]["status"] == "failed"
    assert "word timestamps" in manifest["stages"]["score"]["error"]
    assert any(error["stage"] == "score" for error in manifest["errors"])


async def test_score_job_does_not_cache_hard_fail_take(tmp_path):
    from pipeline.cache import TTSCache

    job = tmp_path / "job"
    cache = TTSCache(tmp_path / "cache")
    await run_job(
        POEM,
        provider=FakeTTSProvider(duration_s=1.0, cost_usd=0.001),
        voice="fake-voice",
        style="slow",
        takes=1,
        job_dir=job,
        cache=cache,
        provider_name="fake",
        model="fake-model",
    )
    _, scores = await score_job(
        job,
        asr_provider=FakeASRProvider(transcript="hoàn toàn sai lệch"),
        voice_entry={"f0_band": [150, 260]},
        thresholds=load_thresholds(),
        compute_lufs=False,
        cache=cache,
    )
    assert scores[0].hard_fail is True
    assert list((tmp_path / "cache").glob("*.pcm")) == []
