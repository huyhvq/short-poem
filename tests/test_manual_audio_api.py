"""API thay audio gốc Take / Dẫn thơ (ticket #13)."""
from __future__ import annotations

import io
import json
import math
import shutil
import struct
import time
import wave
from contextlib import contextmanager
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from pipeline.api.app import create_app
from pipeline.audio import wav_bytes_to_pcm, wav_duration_s
from pipeline.config import Config
from pipeline.fakes import FakeASRProvider, FakeTextProvider, FakeTTSProvider
from pipeline.jobstore import JobStore
from pipeline.manual_audio import MAX_UPLOAD_BYTES

POEM = "Trăm năm trong cõi người ta\nChữ tài chữ mệnh khéo là ghét nhau"
requires_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="cần ffmpeg")


def _sine_wav(*, freq_hz: float = 330.0, duration_s: float = 0.8, sample_rate: int = 48000) -> bytes:
    frames = int(sample_rate * duration_s)
    amp = 0.2 * 32767
    samples = [
        int(amp * math.sin(2.0 * math.pi * freq_hz * i / sample_rate))
        for i in range(frames)
    ]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


@pytest.fixture
def make_client(tmp_path):
    @contextmanager
    def make(*, tts=None, asr=None):
        config = replace(
            Config.load(),
            gemini_api_key="",
            tts_voice="fake-voice",
            takes_default=3,
            takes_max=5,
            music_path=str(tmp_path / "missing.m4a"),
        )
        tts = tts or FakeTTSProvider(duration_s=1.0, cost_usd=0.001)
        asr = asr or FakeASRProvider(transcript=POEM, cost_usd=0.0001)
        text = FakeTextProvider()
        app = create_app(
            config=config,
            tts_provider=tts,
            asr_provider=asr,
            text_provider=text,
            jobs_root=tmp_path / "jobs",
            cache_root=tmp_path / "cache",
            music_path=tmp_path / "missing.m4a",
        )
        with TestClient(app) as client:
            yield client, tts, asr, tmp_path

    return make


def _wait(client, job_id, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = client.get(f"/api/jobs/{job_id}").json()
        if data.get("worker_finished"):
            return data
        time.sleep(0.02)
    raise AssertionError(f"Job {job_id} chưa xong sau {timeout}s")


def _render(client, **overrides):
    body = {
        "poem": POEM,
        "title": "Truyện Kiều",
        "author": "Nguyễn Du",
        "takes": 2,
        "mix_preset": "san_khau_kho",
    }
    body.update(overrides)
    response = client.post("/api/render", json=body)
    assert response.status_code == 202, response.text
    return _wait(client, response.json()["job_id"])


def _upload(client, url, data: bytes, filename="edited.wav"):
    return client.post(
        url,
        files={"file": (filename, data, "audio/wav")},
    )


def _duration_of(path) -> float:
    pcm, rate, channels, sampwidth = wav_bytes_to_pcm(path.read_bytes())
    return wav_duration_s(pcm, rate, channels, sampwidth)


@requires_ffmpeg
def test_upload_take_audio_backs_up_converts_and_marks_manifest(make_client):
    with make_client() as (client, tts, _asr, tmp_path):
        job = _render(client)
        client.post(
            f"/api/jobs/{job['job_id']}/select",
            json={"take_index": 0, "mix_preset": "san_khau_kho"},
        )
        job_dir = tmp_path / "jobs" / job["job_id"]
        original_bytes = (job_dir / "take1.wav").read_bytes()
        calls_before = len(tts.calls)

        edited = _sine_wav(duration_s=0.8)
        response = _upload(
            client, f"/api/jobs/{job['job_id']}/takes/0/audio", edited
        )
        downloaded = client.get(f"/api/jobs/{job['job_id']}/files/take1.wav")

    assert downloaded.status_code == 200
    assert "content-disposition" not in downloaded.headers
    assert response.status_code == 200, response.text
    updated = response.json()["job"]
    take = updated["takes"][0]
    assert take["manual_edit"]["original_file"] == "take1.pre_edit.wav"
    assert take["manual_edit"]["at"]
    assert take["manual_edit"]["duration_s"] == pytest.approx(0.8, abs=0.03)
    assert take["duration_s"] == pytest.approx(0.8, abs=0.03)
    assert take["score_status"] == "stale"
    assert take["audio_url"]
    assert len(tts.calls) == calls_before  # không gọi TTS

    assert (job_dir / "take1.pre_edit.wav").read_bytes() == original_bytes
    assert _duration_of(job_dir / "take1.wav") == pytest.approx(0.8, abs=0.03)
    assert updated["final"]["take_index"] == 0  # Take đang chọn -> tự remix
    assert updated["final"]["duration_s"] == pytest.approx(0.8, abs=0.15)


@requires_ffmpeg
def test_upload_take_audio_does_not_remix_when_take_is_not_selected(make_client):
    with make_client() as (client, tts, _asr, _tmp):
        job = _render(client)
        client.post(
            f"/api/jobs/{job['job_id']}/select",
            json={"take_index": 1, "mix_preset": "san_khau_kho"},
        )
        final_before = client.get(f"/api/jobs/{job['job_id']}").json()["final"]
        calls_before = len(tts.calls)

        response = _upload(
            client, f"/api/jobs/{job['job_id']}/takes/0/audio", _sine_wav()
        )

    assert response.status_code == 200, response.text
    updated = response.json()["job"]
    assert updated["takes"][0]["score_status"] == "stale"
    assert updated["final"]["take_index"] == 1
    assert updated["final"]["duration_s"] == final_before["duration_s"]
    assert len(tts.calls) == calls_before


@requires_ffmpeg
def test_append_take_does_not_rewrite_manually_edited_audio(make_client, tmp_path):
    with make_client() as (client, _tts, _asr, tmp_path):
        job = _render(client)
        job_dir = tmp_path / "jobs" / job["job_id"]
        _upload(client, f"/api/jobs/{job['job_id']}/takes/0/audio", _sine_wav())
        edited_bytes = (job_dir / "take1.wav").read_bytes()

        response = client.post(
            f"/api/jobs/{job['job_id']}/takes", json={"count": 1}
        )

    assert response.status_code == 200, response.text
    updated = response.json()["job"]
    assert (job_dir / "take1.wav").read_bytes() == edited_bytes
    take = updated["takes"][0]
    assert take["manual_edit"]["original_file"] == "take1.pre_edit.wav"
    assert take["score_status"] == "ok"


@requires_ffmpeg
def test_upload_intro_audio_backs_up_marks_manifest_and_remixes(make_client):
    with make_client() as (client, tts, _asr, tmp_path):
        job = _render(client, intro=True, intro_text="Một đoạn dẫn thơ.")
        job_dir = tmp_path / "jobs" / job["job_id"]
        original_bytes = (job_dir / "intro.wav").read_bytes()
        calls_before = len(tts.calls)

        response = _upload(
            client,
            f"/api/jobs/{job['job_id']}/intro/audio",
            _sine_wav(duration_s=0.6),
            filename="intro-edit.wav",
        )

    assert response.status_code == 200, response.text
    updated = response.json()["job"]
    intro = updated["intro"]
    assert intro["manual_edit"]["original_file"] == "intro.pre_edit.wav"
    assert intro["duration_s"] == pytest.approx(0.6, abs=0.03)
    assert intro["audio"] == "intro.wav"
    assert intro["enabled"] is True
    assert updated["urls"]["intro"]
    assert updated["final"] is not None
    assert len(tts.calls) == calls_before
    assert (job_dir / "intro.pre_edit.wav").read_bytes() == original_bytes


@requires_ffmpeg
def test_upload_intro_audio_recovers_failed_intro_stage(make_client):
    failing = FakeTTSProvider(
        duration_s=1.0,
        cost_usd=0.001,
        fail_on={1: RuntimeError("intro tts down")},
    )
    with make_client(tts=failing) as (client, _tts, _asr, _tmp):
        job = _render(client, intro=True, intro_text="Dẫn thơ hỏng.")
        assert job["state"] == "failed"

        response = _upload(
            client, f"/api/jobs/{job['job_id']}/intro/audio", _sine_wav()
        )

    assert response.status_code == 200, response.text
    updated = response.json()["job"]
    assert updated["stages"]["intro"]["status"] == "done"
    assert updated["state"] == "done"
    assert not [e for e in updated["errors"] if e.get("stage") == "intro"]


def test_upload_rejects_busy_job(make_client, tmp_path):
    with make_client() as (client, _tts, _asr, tmp_path):
        job = _render(client)
        JobStore(tmp_path / "jobs" / job["job_id"]).update(
            lambda current: {**current, "state": "running"}
        )
        response = _upload(
            client, f"/api/jobs/{job['job_id']}/takes/0/audio", _sine_wav()
        )
    assert response.status_code == 409


def test_upload_rejects_bad_extension_empty_and_unknown_take(make_client):
    with make_client() as (client, _tts, _asr, _tmp):
        job = _render(client)
        bad_ext = _upload(
            client,
            f"/api/jobs/{job['job_id']}/takes/0/audio",
            _sine_wav(),
            filename="edit.m4a",
        )
        empty = _upload(
            client, f"/api/jobs/{job['job_id']}/takes/0/audio", b"", filename="edit.wav"
        )
        unknown = _upload(
            client, f"/api/jobs/{job['job_id']}/takes/99/audio", _sine_wav()
        )

    assert bad_ext.status_code == 400
    assert empty.status_code == 400
    assert unknown.status_code == 400


def test_upload_rejects_file_over_byte_cap(make_client):
    with make_client() as (client, _tts, _asr, _tmp):
        job = _render(client)
        response = _upload(
            client,
            f"/api/jobs/{job['job_id']}/takes/0/audio",
            b"x" * (MAX_UPLOAD_BYTES + 1),
            filename="huge.wav",
        )
    assert response.status_code == 413


@requires_ffmpeg
def test_upload_rejects_corrupt_and_too_long_audio(make_client):
    with make_client() as (client, _tts, _asr, _tmp):
        job = _render(client)
        corrupt = _upload(
            client, f"/api/jobs/{job['job_id']}/takes/0/audio", b"not audio"
        )
        too_long = _upload(
            client,
            f"/api/jobs/{job['job_id']}/takes/0/audio",
            _sine_wav(duration_s=121.0, sample_rate=8000),
            filename="long.wav",
        )
    assert corrupt.status_code == 400
    assert too_long.status_code == 400


@requires_ffmpeg
def test_rescore_after_upload_clears_stale_and_keeps_manual_edit(make_client, tmp_path):
    with make_client() as (client, _tts, asr, tmp_path):
        job = _render(client)
        job_dir = tmp_path / "jobs" / job["job_id"]
        asr_calls_before = len(asr.calls)

        _upload(client, f"/api/jobs/{job['job_id']}/takes/0/audio", _sine_wav())
        response = client.post(f"/api/jobs/{job['job_id']}/score", json={})

    assert response.status_code == 200, response.text
    updated = response.json()["job"]
    take = updated["takes"][0]
    assert take["score_status"] == "ok"
    assert take["manual_edit"]["original_file"] == "take1.pre_edit.wav"
    assert len(asr.calls) == asr_calls_before + 1  # chỉ chấm lại Take vừa sửa


@requires_ffmpeg
def test_upload_mix_failure_keeps_takes_and_records_mix_stage(make_client):
    with make_client() as (client, _tts, _asr, _tmp):
        # Preset ướt cần nhạc nền nhưng file nhạc không tồn tại -> mix fail nhưng Takes còn.
        job = _render(client, mix_preset="san_khau")
        assert job["takes"]
        assert job["stages"]["mix"]["status"] == "failed"

        response = _upload(
            client, f"/api/jobs/{job['job_id']}/takes/0/audio", _sine_wav()
        )

    assert response.status_code == 200, response.text
    updated = response.json()["job"]
    assert updated["takes"]
    assert updated["takes"][0]["manual_edit"]
    assert updated["stages"]["mix"]["status"] == "failed"
    assert updated["final"] is None
