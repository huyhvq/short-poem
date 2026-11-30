"""API điều khiển #09 — preview 0đ, Dẫn thơ, append Take, chọn Take/remix."""
import json
import shutil
import time
from contextlib import contextmanager
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from pipeline.api.app import create_app
from pipeline.config import Config
from pipeline.fakes import FakeASRProvider, FakeTextProvider, FakeTTSProvider
from pipeline.jobstore import JobStore
from pipeline.retry import ProviderHTTPError

POEM = "Trăm năm trong cõi người ta\nChữ tài chữ mệnh khéo là ghét nhau"
requires_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg"), reason="cần ffmpeg"
)


@pytest.fixture
def make_client(tmp_path):
    @contextmanager
    def make(*, tts=None, asr=None, text=None):
        config = replace(
            Config.load(),
            gemini_api_key="",
            tts_voice="fake-voice",
            takes_default=3,
            takes_max=5,
            music_path=str(tmp_path / "missing.m4a"),
        )
        tts = tts or FakeTTSProvider(duration_s=1.0, cost_usd=0.001)
        asr = asr or FakeASRProvider(transcript="", cost_usd=0.0001)
        text = text or FakeTextProvider()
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
            yield client, tts, asr, text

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


def test_stateless_preview_costs_scaled_and_calls_no_provider(make_client):
    with make_client() as (client, tts, _, _):
        response = client.post("/api/preview", json={"poem": POEM, "takes": 3})

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["speech_text"]
    assert data["pause_plan"]
    assert data["meter"] == "luc_bat"
    assert data["estimated_cost_usd"] > 0
    assert data["cost_basis"]["takes"] == 3
    assert tts.calls == []


def test_stateless_intro_suggest_uses_text_provider_only(make_client):
    with make_client() as (client, tts, _, text):
        response = client.post("/api/intro/suggest", json={"poem": POEM})

    assert response.status_code == 200, response.text
    assert response.json()["draft"]
    assert len(text.calls) == 1
    assert tts.calls == []


def test_job_preview_reads_poem_and_manifest_rhythm(make_client):
    with make_client() as (client, _, _, _):
        job = _render(client)
        response = client.post(
            f"/api/jobs/{job['job_id']}/normalize-preview", json={}
        )

    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["speech_text"] == job["speech_text"]
    assert preview["cost_basis"]["takes"] == 2


def test_job_preview_unknown_job_is_404(make_client):
    with make_client() as (client, _, _, _):
        response = client.post(
            "/api/jobs/job-deadbeef/normalize-preview", json={}
        )
    assert response.status_code == 404


def test_intro_suggest_for_job_stores_draft_and_text_cost(make_client):
    with make_client() as (client, _, _, text):
        job = _render(client)
        response = client.post(
            f"/api/jobs/{job['job_id']}/intro/suggest", json={}
        )
        updated = client.get(f"/api/jobs/{job['job_id']}").json()

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["draft"]
    assert payload["cost_usd"] > 0
    assert updated["intro"]["enabled"] is True
    assert updated["intro"]["text"] == payload["draft"]
    assert updated["cost"]["text"] > 0
    assert len(text.calls) == 1


def test_job_intro_suggest_rejects_running_job(make_client, tmp_path):
    with make_client() as (client, _, _, _):
        job = _render(client)
        JobStore(tmp_path / "jobs" / job["job_id"]).update(
            lambda current: {**current, "state": "running"}
        )
        response = client.post(
            f"/api/jobs/{job['job_id']}/intro/suggest", json={}
        )
    assert response.status_code == 409


def test_intro_suggest_rejects_too_long_draft_with_billed_cost(make_client):
    long_text = " ".join(["từ"] * 40)
    with make_client(text=FakeTextProvider(text=long_text)) as (client, _, _, _):
        response = client.post("/api/intro/suggest", json={"poem": POEM})

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["cost_usd"] > 0


def test_append_takes_adds_exactly_requested_and_keeps_existing(make_client, tmp_path):
    with make_client() as (client, tts, _, _):
        job = _render(client)
        job_dir = tmp_path / "jobs" / job["job_id"]
        before = client.get(f"/api/jobs/{job['job_id']}").json()
        old_bytes = {
            take["index"]: (job_dir / take["audio"]).read_bytes()
            for take in before["takes"]
        }
        cost_log_before = len(
            (job_dir / "cost_log.jsonl").read_text(encoding="utf-8").splitlines()
        )
        calls_before = len(tts.calls)

        response = client.post(
            f"/api/jobs/{job['job_id']}/takes", json={"count": 2}
        )
        updated = response.json()["job"]

        log_lines = (job_dir / "cost_log.jsonl").read_text(
            encoding="utf-8"
        ).splitlines()[cost_log_before:]
        new_tts_entries = [
            json.loads(line)
            for line in log_lines
            if json.loads(line).get("stage") == "tts"
        ]

    assert response.status_code == 200, response.text
    assert [take["index"] for take in updated["takes"]] == [0, 1, 2, 3]
    assert len(tts.calls) == calls_before + 2
    assert updated["stages"]["takes"]["status"] == "done"
    assert updated["state"] == "done"
    assert updated["takes_requested"] == 4
    for index, data in old_bytes.items():
        take = next(t for t in updated["takes"] if t["index"] == index)
        assert (job_dir / take["audio"]).read_bytes() == data
    for take in updated["takes"][2:]:
        assert take["score"] is not None
        assert take["audio_url"]
    # Cost log của append phải mang index Take thật trong Job, không phải 0..count-1.
    assert {entry["take_index"] for entry in new_tts_entries} == {2, 3}
    take_ids = [take["take_id"] for take in updated["takes"]]
    assert len(set(take_ids)) == len(take_ids)


def test_append_clears_final_when_auto_pick_changes_take(make_client, tmp_path):
    with make_client() as (client, _, _, _):
        job = _render(client)
        assert job["final"] is not None
        job_dir = tmp_path / "jobs" / job["job_id"]

        def stale_selection(current):
            current["selected_take"] = 99
            current["selected_mode"] = "override"
            current["selected_reason"] = "stale"
            return current

        JobStore(job_dir).update(stale_selection)
        response = client.post(
            f"/api/jobs/{job['job_id']}/takes", json={"count": 1}
        )
        updated = response.json()["job"]

    assert response.status_code == 200, response.text
    assert updated["selected_take"] != 99
    assert updated["final"] is None
    assert updated["stages"]["mix"]["status"] == "pending"


def test_append_rejects_running_job(make_client, tmp_path):
    with make_client() as (client, _, _, _):
        job = _render(client)
        JobStore(tmp_path / "jobs" / job["job_id"]).update(
            lambda current: {**current, "state": "running"}
        )
        response = client.post(
            f"/api/jobs/{job['job_id']}/takes", json={"count": 1}
        )
    assert response.status_code == 409


def test_append_respects_takes_cap(make_client):
    with make_client() as (client, _, _, _):
        job = _render(client, takes=4)
        response = client.post(
            f"/api/jobs/{job['job_id']}/takes", json={"count": 2}
        )
    assert response.status_code == 400


@requires_ffmpeg
def test_select_take_remixes_without_tts(make_client):
    with make_client() as (client, tts, _, _):
        job = _render(client)
        calls_before = len(tts.calls)
        response = client.post(
            f"/api/jobs/{job['job_id']}/select",
            json={"take_index": 1, "mix_preset": "san_khau_kho"},
        )
        updated = response.json()["job"]

    assert response.status_code == 200, response.text
    assert updated["selected_take"] == 1
    assert updated["selected_mode"] == "override"
    assert updated["mix_preset"] == "san_khau_kho"
    assert updated["final"]["preset"] == "san_khau_kho"
    assert updated["final"]["take_index"] == 1
    assert updated["urls"]["final_wav"]
    assert len(tts.calls) == calls_before


def test_select_unknown_take_is_400(make_client):
    with make_client() as (client, _, _, _):
        job = _render(client)
        response = client.post(
            f"/api/jobs/{job['job_id']}/select", json={"take_index": 99}
        )
    assert response.status_code == 400


def test_select_unknown_mix_preset_is_400(make_client):
    with make_client() as (client, _, _, _):
        job = _render(client)
        response = client.post(
            f"/api/jobs/{job['job_id']}/select",
            json={"take_index": 0, "mix_preset": "khong_co"},
        )
    assert response.status_code == 400


@requires_ffmpeg
def test_retry_intro_rerenders_only_intro_and_resumes_mix(make_client, tmp_path):
    with make_client() as (client, tts, _, _):
        job = _render(
            client, intro=True, intro_text="Một đoạn dẫn thơ ngắn."
        )
        assert job["state"] == "done"
        assert job["intro"]["audio"] == "intro.wav"
        job_dir = tmp_path / "jobs" / job["job_id"]
        take_bytes = {
            take["index"]: (job_dir / take["audio"]).read_bytes()
            for take in job["takes"]
        }
        calls_before = len(tts.calls)

        response = client.post(
            f"/api/jobs/{job['job_id']}/intro/retry",
            json={"text": "Dẫn thơ mới.", "mix_preset": "san_khau_kho"},
        )
        updated = response.json()["job"]

    assert response.status_code == 200, response.text
    assert updated["intro"]["text"] == "Dẫn thơ mới."
    assert updated["stages"]["intro"]["status"] == "done"
    assert updated["final"] is not None
    assert len(tts.calls) == calls_before + 1
    for index, data in take_bytes.items():
        take = next(t for t in updated["takes"] if t["index"] == index)
        assert (job_dir / take["audio"]).read_bytes() == data


@requires_ffmpeg
def test_retry_intro_after_failure_keeps_takes_then_mixes(make_client):
    failing = FakeTTSProvider(
        duration_s=1.0,
        cost_usd=0.001,
        fail_on={1: ProviderHTTPError(403, "permission denied")},
    )
    with make_client(tts=failing) as (client, tts, _, _):
        job = _render(client, intro=True, intro_text="Dẫn thơ hỏng.")
        assert job["state"] == "failed"
        assert job["takes"]
        assert job["final"] is None

        response = client.post(
            f"/api/jobs/{job['job_id']}/intro/retry",
            json={"text": "Dẫn thơ mới.", "mix_preset": "san_khau_kho"},
        )
        updated = response.json()["job"]

    assert response.status_code == 200, response.text
    assert updated["state"] == "done"
    assert updated["intro"]["audio"] == "intro.wav"
    assert updated["final"] is not None
    assert len(tts.calls) == 4  # 1 fail + 2 take + 1 retry intro
