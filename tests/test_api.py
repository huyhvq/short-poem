"""API render + SSE + manifest/presets/health/recent (ticket 08).

Chỉ test qua hai seam đã chốt: HTTP endpoints qua `TestClient`, và file Job trên
đĩa quan sát được qua payload HTTP. Không gọi mạng; provider đều là fake.
"""

import json
import shutil
import time

import pytest
from fastapi.testclient import TestClient

from pipeline.api import create_app
from pipeline.config import Config
from pipeline.fakes import FakeASRProvider, FakeTextProvider, FakeTTSProvider
from pipeline.jobstore import JobStore
from pipeline.retry import ProviderHTTPError

requires_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg"), reason="cần ffmpeg"
)

POEM = (
    "Trăm năm trong cõi người ta\n"
    "Chữ tài chữ mệnh khéo là ghét nhau\n"
    "Trải qua một cuộc bể dâu\n"
    "Những điều trông thấy mà đau đớn lòng"
)


def _client(
    tmp_path,
    *,
    tts=None,
    asr=None,
    text=None,
    start_worker=True,
    music_path=None,
):
    app = create_app(
        config=Config(),
        tts_provider=FakeTTSProvider() if tts is None else tts,
        asr_provider=FakeASRProvider() if asr is None else asr,
        text_provider=FakeTextProvider() if text is None else text,
        jobs_root=tmp_path / "jobs",
        cache_root=tmp_path / "cache",
        music_path=music_path,
        start_worker=start_worker,
    )
    return TestClient(app)


def _start_render(client, **overrides):
    payload = {"poem": POEM, "takes": 1, "mix_preset": "san_khau_kho"}
    payload.update(overrides)
    response = client.post("/api/render", json=payload)
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["state"] == "queued"
    assert body["events_url"] == f"/api/jobs/{body['job_id']}/events"
    assert body["self_url"] == f"/api/jobs/{body['job_id']}"
    return body["job_id"]


def _wait_finished(client, job_id, timeout=15.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200, response.text
        last = response.json()
        if last.get("worker_finished"):
            return last
        time.sleep(0.02)
    raise AssertionError(f"Job chưa xong sau {timeout}s: {last}")


@requires_ffmpeg
def test_render_completes_and_exposes_manifest(tmp_path):
    with _client(tmp_path) as client:
        job_id = _start_render(client, takes=3, title="Truyện Kiều", author="Nguyễn Du")
        manifest = _wait_finished(client, job_id)

        assert manifest["state"] == "done"
        assert manifest["job_id"] == job_id
        assert manifest["title"] == "Truyện Kiều"
        assert manifest["author"] == "Nguyễn Du"
        assert manifest["worker_finished"] is True
        assert len(manifest["takes"]) == 3
        for index, take in enumerate(manifest["takes"], start=1):
            assert take["audio"] == f"take{index}.wav"
            assert take["audio_url"] == f"/api/jobs/{job_id}/files/take{index}.wav"
            assert take["score"] is not None

        assert manifest["selected_take"] is not None
        assert manifest["final"] is not None
        assert manifest["final"]["wav"] == "final.wav"
        assert manifest["final"]["mp3"] == "final.mp3"
        assert manifest["urls"]["final_wav"] == f"/api/jobs/{job_id}/files/final.wav"
        assert manifest["urls"]["final_mp3"] == f"/api/jobs/{job_id}/files/final.mp3"
        assert manifest["cost"]["total"] > 0
        assert manifest["stages"]["score"]["status"] == "done"
        assert manifest["stages"]["mix"]["status"] == "done"

        job_dir = tmp_path / "jobs" / job_id
        assert (job_dir / "poem.txt").exists()
        assert (job_dir / "take1.wav").exists()
        assert (job_dir / "final.wav").exists()


@requires_ffmpeg
def test_sse_events_until_job_done(tmp_path):
    with _client(tmp_path) as client:
        job_id = _start_render(client)
        events = []
        with client.stream("GET", f"/api/jobs/{job_id}/events") as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            for line in response.iter_lines():
                if line.startswith("data: "):
                    events.append(json.loads(line[len("data: "):]))

        assert events, "SSE phải phát ít nhất một event"
        stages = {event["stage"] for event in events}
        assert {"normalize", "takes", "job"} <= stages
        for event in events:
            assert set(event) == {
                "stage",
                "status",
                "done",
                "total",
                "msg",
                "cost_usd",
                "error",
                "state",
                "job_id",
            }
        final = events[-1]
        assert final["stage"] == "job"
        assert final["done"] == 1 and final["total"] == 1
        assert final["status"] in ("done", "partial", "failed")
        assert final["job_id"] == job_id

        intermediate_job_events = [
            event for event in events[:-1] if event["stage"] == "job"
        ]
        for event in intermediate_job_events:
            assert event["done"] == 0
            assert event["status"] in ("queued", "running")


@requires_ffmpeg
def test_intro_success_includes_intro_in_final(tmp_path):
    with _client(tmp_path) as client:
        job_id = _start_render(
            client,
            takes=1,
            intro=True,
            intro_text="Dẫn thơ thử.",
        )
        manifest = _wait_finished(client, job_id)

        assert manifest["state"] == "done"
        assert manifest["intro"]["enabled"] is True
        assert manifest["intro"]["audio"] == "intro.wav"
        assert manifest["urls"]["intro"] == f"/api/jobs/{job_id}/files/intro.wav"
        assert manifest["final"] is not None
        # Dẫn thơ 2s + 0,9s im lặng + Take 2s => Final dài hơn 4s.
        assert manifest["final"]["duration_s"] > 4.0
        assert (tmp_path / "jobs" / job_id / "intro.wav").exists()


@requires_ffmpeg
def test_intro_failure_keeps_takes_and_fails_job(tmp_path):
    tts = FakeTTSProvider(fail_on={1: ProviderHTTPError(403, "denied")})
    with _client(tmp_path, tts=tts) as client:
        job_id = _start_render(
            client,
            takes=1,
            intro=True,
            intro_text="Dẫn thơ sẽ lỗi.",
        )
        manifest = _wait_finished(client, job_id)

        assert manifest["state"] == "failed"
        assert manifest["stages"]["intro"]["status"] == "failed"
        assert len(manifest["takes"]) == 1  # Takes vẫn được giữ (ADR-0005)
        assert manifest["final"] is None
        assert any(error["stage"] == "intro" for error in manifest["errors"])
        assert "intro" not in manifest["urls"]


@requires_ffmpeg
def test_mix_failure_marks_partial_and_keeps_takes(tmp_path):
    missing_music = tmp_path / "missing.m4a"
    with _client(tmp_path, music_path=missing_music) as client:
        job_id = _start_render(client, takes=1, mix_preset="san_khau")
        manifest = _wait_finished(client, job_id)

        assert manifest["state"] == "partial"
        assert manifest["stages"]["mix"]["status"] == "failed"
        assert len(manifest["takes"]) == 1
        assert manifest["final"] is None
        assert any(error["stage"] == "mix" for error in manifest["errors"])
        assert "final_wav" not in manifest["urls"]


def test_jobs_list_and_unknown_job(tmp_path):
    jobs_root = tmp_path / "jobs"
    good_dir = jobs_root / "job-aaaa1111"
    good_dir.mkdir(parents=True)
    JobStore(good_dir).create(
        job_id="job-aaaa1111",
        title="Bài thơ gần đây",
        state="done",
        cost={"tts": 0.5},
    )
    bad_dir = jobs_root / "job-bbbb2222"
    bad_dir.mkdir(parents=True)
    (bad_dir / "manifest.json").write_text("{ not json", encoding="utf-8")

    with _client(tmp_path) as client:
        response = client.get("/api/jobs")
        assert response.status_code == 200
        jobs = response.json()["jobs"]
        by_id = {job["job_id"]: job for job in jobs}
        assert by_id["job-aaaa1111"]["state"] == "done"
        assert by_id["job-aaaa1111"]["title"] == "Bài thơ gần đây"
        assert by_id["job-aaaa1111"]["cost_usd"] == pytest.approx(0.5)
        assert by_id["job-aaaa1111"]["url"] == "/api/jobs/job-aaaa1111"
        assert by_id["job-bbbb2222"]["error"]

        limited = client.get("/api/jobs", params={"limit": 1}).json()["jobs"]
        assert len(limited) == 1

        assert client.get("/api/jobs/job-khong-ton-tai").status_code == 404
        assert client.get("/api/jobs/job-khong-ton-tai/events").status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        {"poem": ""},
        {"poem": "   "},
        {"poem": "Một dòng", "takes": 0},
        {"poem": "Một dòng", "takes": 6},
        {"poem": "Một dòng", "rhythm": "khong_co"},
        {"poem": "Một dòng", "mix_preset": "khong_co"},
        {"poem": "\n".join(f"Dòng số {i}" for i in range(1, 34))},
        {"poem": "\n".join(" ".join(["tiếng"] * 29) for _ in range(10))},
        {"poem": "Một dòng <pause 1s> dài"},
        {"poem": "Một dòng hai", "speech_text": "Một dòng <whisper> hai"},
        {"poem": "Một dòng hai", "intro": True, "intro_text": "Dẫn <unknown tag> thơ"},
        {"poem": "Một dòng hai", "intro_delay_sec": -0.5},
        {"poem": "Một dòng hai", "intro_delay_sec": 61.0},
        {"poem": "Một dòng hai", "outro_tail_sec": -1.0},
        {"poem": "Một dòng hai", "outro_tail_sec": 61.0},
    ],
)
def test_invalid_render_requests_are_400(tmp_path, payload):
    with _client(tmp_path) as client:
        response = client.post("/api/render", json=payload)
        assert response.status_code == 400, response.text
        assert response.json()["detail"]


def test_presets_and_health_shape(tmp_path):
    with _client(tmp_path) as client:
        presets = client.get("/api/presets")
        assert presets.status_code == 200
        data = presets.json()

        assert data["rhythm"]["selected"] == "tu_nhien"
        rhythm_names = {item["name"] for item in data["rhythm"]["presets"]}
        assert {"chuan", "ngat_dai"} <= rhythm_names
        chuan = next(
            item for item in data["rhythm"]["presets"] if item["name"] == "chuan"
        )
        assert chuan["caesura"]["luc_bat"]["6"] == [2, 4]
        assert chuan["pause_seconds"]["ngat"] == pytest.approx(0.15)

        assert data["mix"]["selected"] == "san_khau"
        mix_names = {item["name"] for item in data["mix"]["presets"]}
        assert {"san_khau", "tho_am", "thien_tram", "san_khau_kho"} <= mix_names
        san_khau = next(
            item for item in data["mix"]["presets"] if item["name"] == "san_khau"
        )
        san_khau_kho = next(
            item for item in data["mix"]["presets"] if item["name"] == "san_khau_kho"
        )
        assert san_khau["intro_delay_sec"] == 2.0
        assert san_khau["outro_tail_sec"] == 4.0
        assert san_khau_kho["intro_delay_sec"] == 0.0
        assert san_khau_kho["outro_tail_sec"] == 0.0
        assert "voices" in data and "selected" in data["voices"]
        assert set(data["capabilities"]) == {"tts", "asr", "text"}
        assert data["capabilities"]["tts"]["supports_angle_tags"] is True

        health = client.get("/api/health")
        assert health.status_code == 200
        body = health.json()
        assert set(body) == {"ffmpeg", "music_ready", "provider_key", "status"}
        assert isinstance(body["ffmpeg"], bool)
        assert isinstance(body["music_ready"], bool)
        assert isinstance(body["provider_key"], bool)
        assert body["status"] in ("ok", "degraded")


@requires_ffmpeg
def test_files_endpoint_serves_audio_and_rejects_traversal(tmp_path):
    with _client(tmp_path) as client:
        job_id = _start_render(client)
        manifest = _wait_finished(client, job_id)

        take = client.get(manifest["takes"][0]["audio_url"])
        assert take.status_code == 200
        assert take.headers["content-type"].startswith("audio/wav")
        assert take.content[:4] == b"RIFF"

        final = client.get(manifest["urls"]["final_wav"])
        assert final.status_code == 200
        assert final.headers["content-type"].startswith("audio/wav")
        assert final.content[:4] == b"RIFF"

        assert client.get(f"/api/jobs/{job_id}/files/khong-co.wav").status_code == 404
        traversal = client.get(f"/api/jobs/{job_id}/files/%2E%2E%2Fmanifest.json")
        assert traversal.status_code == 400
        nested = client.get(f"/api/jobs/{job_id}/files/sub%2F..%2Fx")
        assert nested.status_code == 400


@requires_ffmpeg
def test_render_preserves_custom_style_verbatim_to_tts(tmp_path):
    custom_style = (
        "Lyrical Northern Hanoi female voice, deep warm tone, slow deliberate recitation, "
        "tender and solemn emotion, long pauses between lines, calm studio recording."
    )
    tts = FakeTTSProvider()
    with _client(tmp_path, tts=tts) as client:
        job_id = _start_render(
            client,
            takes=1,
            style=custom_style,
            intro=True,
            intro_text="Mời bạn lắng nghe bài thơ.",
        )
        manifest = _wait_finished(client, job_id)

        assert manifest["state"] == "done"
        assert manifest["style"] == custom_style
        assert manifest["warnings"] == []
        assert manifest["takes"][0]["provider"]["style"] == custom_style
        # Lời dẫn thơ chuyển recitation -> literary narration nhưng không cắt xén Style tuỳ chỉnh
        expected_intro_style = custom_style.replace("recitation", "literary narration")
        assert manifest["intro"]["provider"]["style"] == expected_intro_style
        assert [call[2] for call in tts.calls] == [expected_intro_style, custom_style]


@requires_ffmpeg
def test_render_uses_explicit_intro_style_over_derived(tmp_path):
    poem_style = "Lyrical Northern Hanoi female voice, slow deliberate recitation."
    explicit_intro_style = "Warm intimate Hanoi literary narration, gentle conversational tone."
    tts = FakeTTSProvider()
    with _client(tmp_path, tts=tts) as client:
        job_id = _start_render(
            client,
            takes=1,
            style=poem_style,
            intro=True,
            intro_text="Mời bạn lắng nghe bài thơ.",
            intro_style=explicit_intro_style,
        )
        manifest = _wait_finished(client, job_id)

        assert manifest["state"] == "done"
        assert manifest["style"] == poem_style
        assert manifest["intro"]["style"] == explicit_intro_style
        assert manifest["intro"]["provider"]["style"] == explicit_intro_style
        assert [call[2] for call in tts.calls] == [explicit_intro_style, poem_style]


@requires_ffmpeg
def test_render_applies_intro_delay_and_outro_tail_overrides(tmp_path):
    with _client(tmp_path) as client:
        job_id = _start_render(
            client,
            mix_preset="san_khau_kho",
            intro_delay_sec=1.0,
            outro_tail_sec=1.5,
        )
        manifest = _wait_finished(client, job_id)

        assert manifest["state"] == "done"
        assert manifest["intro_delay_sec"] == 1.0
        assert manifest["outro_tail_sec"] == 1.5
        assert manifest["final"]["intro_delay_sec"] == 1.0
        assert manifest["final"]["outro_tail_sec"] == 1.5
        assert manifest["final"]["outro_fade_out_sec"] == pytest.approx(0.9, abs=0.01)
        take_dur = manifest["takes"][0]["duration_s"]
        assert manifest["final"]["duration_s"] == pytest.approx(take_dur + 2.5, abs=0.2)
