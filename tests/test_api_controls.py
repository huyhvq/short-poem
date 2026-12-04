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
    assert response.json()["intro_style"]
    assert len(text.calls) == 1
    assert tts.calls == []


def test_intro_suggest_returns_generated_intro_style_and_retry_uses_it(make_client):
    suggested_json = json.dumps(
        {
            "draft": "Chiều xuống rất khẽ, chỉ còn tiếng gió lùa qua mái hiên.",
            "intro_style": "Northern Hanoi female voice, gentle nostalgic literary narration, soft studio tone.",
        },
        ensure_ascii=False,
    )
    with make_client(text=FakeTextProvider(text=suggested_json, cost_usd=0.0002)) as (
        client,
        tts,
        _,
        text,
    ):
        suggest_resp = client.post(
            "/api/intro/suggest",
            json={
                "poem": POEM,
                "style": "Lyrical Northern Hanoi female voice, slow deliberate recitation.",
            },
        )
        assert suggest_resp.status_code == 200, suggest_resp.text
        suggested = suggest_resp.json()
        assert (
            suggested["draft"]
            == "Chiều xuống rất khẽ, chỉ còn tiếng gió lùa qua mái hiên."
        )
        assert (
            suggested["intro_style"]
            == "Northern Hanoi female voice, gentle nostalgic literary narration, soft studio tone."
        )
        assert "Lyrical Northern Hanoi female voice" in text.calls[0]

        job = _render(client)
        job_suggest_resp = client.post(
            f"/api/jobs/{job['job_id']}/intro/suggest", json={}
        )
        assert job_suggest_resp.status_code == 200, job_suggest_resp.text
        job_suggested = job_suggest_resp.json()
        assert job_suggested["intro_style"] == suggested["intro_style"]
        assert job_suggested["job"]["intro"]["style"] == suggested["intro_style"]

        edited_style = "Intimate Northern Hanoi narration, calm and unhurried."
        retry_resp = client.post(
            f"/api/jobs/{job['job_id']}/intro/retry",
            json={"text": suggested["draft"], "intro_style": edited_style},
        )
        assert retry_resp.status_code == 200, retry_resp.text
        retried_job = retry_resp.json()["job"]
        assert retried_job["intro"]["style"] == edited_style
        assert retried_job["intro"]["provider"]["style"] == edited_style
        assert tts.calls[-1][2] == edited_style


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
    long_text = " ".join(["từ"] * 65)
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
def test_remix_and_select_accept_and_preserve_intro_outro_padding(make_client):
    with make_client() as (client, tts, _, _):
        job = _render(client)
        calls_before = len(tts.calls)

        bad = client.post(
            f"/api/jobs/{job['job_id']}/mix",
            json={"mix_preset": "san_khau_kho", "intro_delay_sec": -0.5},
        )
        assert bad.status_code == 400

        remix = client.post(
            f"/api/jobs/{job['job_id']}/mix",
            json={
                "mix_preset": "san_khau_kho",
                "intro_delay_sec": 1.0,
                "outro_tail_sec": 2.0,
            },
        )
        assert remix.status_code == 200, remix.text
        remixed = remix.json()["job"]
        assert remixed["intro_delay_sec"] == 1.0
        assert remixed["outro_tail_sec"] == 2.0
        assert remixed["final"]["outro_fade_out_sec"] == pytest.approx(1.2, abs=0.01)
        take_dur = remixed["takes"][0]["duration_s"]
        assert remixed["final"]["duration_s"] == pytest.approx(take_dur + 3.0, abs=0.2)

        # Selecting a take without changing preset preserves the custom padding
        sel = client.post(
            f"/api/jobs/{job['job_id']}/select",
            json={"take_index": 1},
        )
        assert sel.status_code == 200, sel.text
        selected = sel.json()["job"]
        assert selected["intro_delay_sec"] == 1.0
        assert selected["outro_tail_sec"] == 2.0
        assert len(tts.calls) == calls_before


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


def test_rhythm_suggest_preview_and_render_with_rhythm_config(make_client):
    rhythm_json = json.dumps(
        {
            "preset": "tu_nhien",
            "line_breaks": [[2], []],
            "pause_seconds": {"ngat": 0.16, "nghi_dong": 0.32, "nghi_kho": 0.65},
            "markup_tags": [{"line": 2, "position": 0, "tag": "<breath>"}],
            "emphasis": [{"line": 2, "positions": [8]}],
            "style_hint": "natural, restrained recitation",
            "reason": "Đọc liền câu 2 cho tự nhiên.",
        }
    )
    with make_client(text=FakeTextProvider(text=rhythm_json, cost_usd=0.0002)) as (
        client,
        tts,
        _,
        _,
    ):
        presets_resp = client.get("/api/presets")
        assert presets_resp.status_code == 200
        assert "markup_guide" in presets_resp.json()

        suggest_resp = client.post(
            "/api/rhythm/suggest",
            json={"poem": POEM, "takes": 2},
        )
        assert suggest_resp.status_code == 200, suggest_resp.text
        suggested = suggest_resp.json()
        assert suggested["preset"] == "tu_nhien"
        assert suggested["markup_tags"] == [{"line": 2, "position": 0, "tag": "<breath>"}]
        assert suggested["reason"] == "Đọc liền câu 2 cho tự nhiên."
        assert suggested["cost_usd"] == pytest.approx(0.0002)
        assert "Trăm năm <short pause> trong cõi người ta" in suggested["preview"]["speech_text"]
        assert "<breath> Chữ tài chữ mệnh khéo là ghét NHAU." in suggested["preview"]["speech_text"]

        prev_resp = client.post(
            "/api/preview",
            json={
                "poem": POEM,
                "rhythm": suggested["preset"],
                "rhythm_config": suggested["rhythm_config"],
                "emphasis": suggested["emphasis"],
                "takes": 2,
            },
        )
        assert prev_resp.status_code == 200, prev_resp.text
        assert prev_resp.json()["speech_text"] == suggested["preview"]["speech_text"]

        job = _render(
            client,
            rhythm=suggested["preset"],
            rhythm_config=suggested["rhythm_config"],
            emphasis=suggested["emphasis"],
            takes=1,
        )
        assert job["rhythm"] == "tu_nhien"
        assert job["rhythm_config"]["line_caesura"] == {"0": [2], "1": []}
        assert job["rhythm_config"]["line_tags"] == {"1": [{"position": 0, "tag": "<breath>"}]}
        assert "<breath> Chữ tài chữ mệnh khéo là ghét NHAU." in job["speech_text"]
        assert len(tts.calls) == 1


def test_rhythm_suggest_invalid_output_returns_422_with_cost(make_client):
    with make_client(text=FakeTextProvider(text="not json", cost_usd=0.0004)) as (
        client,
        _,
        _,
        _,
    ):
        resp = client.post("/api/rhythm/suggest", json={"poem": POEM})
        assert resp.status_code == 422
        assert resp.json()["detail"]["cost_usd"] == pytest.approx(0.0004)


def test_preview_rejects_invalid_angle_tags_and_oversized_poem_400(make_client):
    with make_client() as (client, _, _, _):
        bad_tag = client.post(
            "/api/preview",
            json={"poem": "Một dòng <pause 1s> dài"},
        )
        assert bad_tag.status_code == 400

        too_long = client.post(
            "/api/preview",
            json={"poem": "\n".join(f"Dòng {i}" for i in range(1, 34))},
        )
        assert too_long.status_code == 400


@requires_ffmpeg
def test_regenerate_intro_on_job_without_intro_preserves_takes_mix_and_raw_downloads(
    make_client, tmp_path
):
    with make_client() as (client, tts, _, _):
        job = _render(
            client,
            intro=False,
            mix_preset="san_khau_kho",
            intro_delay_sec=1.5,
            outro_tail_sec=3.0,
        )
        assert job["state"] == "done"
        assert not job["urls"].get("intro")
        job_dir = tmp_path / "jobs" / job["job_id"]
        take_bytes = {
            take["index"]: (job_dir / take["audio"]).read_bytes()
            for take in job["takes"]
        }
        calls_before = len(tts.calls)

        # Regenerate riêng Dẫn thơ trên Job chưa bật Dẫn thơ trước đó,
        # không truyền mix_preset/music/padding để giữ nguyên mix hiện tại.
        regen_resp = client.post(
            f"/api/jobs/{job['job_id']}/intro/retry",
            json={
                "text": "Một lời dẫn mới thêm sau khi đọc thơ.",
                "intro_style": "Warm intimate narration.",
            },
        )
        assert regen_resp.status_code == 200, regen_resp.text
        updated = regen_resp.json()["job"]

        assert updated["state"] == "done"
        assert updated["intro"]["enabled"] is True
        assert updated["intro"]["text"] == "Một lời dẫn mới thêm sau khi đọc thơ."
        assert updated["intro"]["style"] == "Warm intimate narration."
        assert updated["mix_preset"] == "san_khau_kho"
        assert updated["intro_delay_sec"] == 1.5
        assert updated["outro_tail_sec"] == 3.0
        assert updated["urls"]["intro"].endswith("/files/intro.wav")
        assert len(tts.calls) == calls_before + 1
        for index, data in take_bytes.items():
            take = next(t for t in updated["takes"] if t["index"] == index)
            assert (job_dir / take["audio"]).read_bytes() == data

        # Kiểm tra tải riêng raw cho cả 2 phần (intro.wav và takeN.wav)
        raw_intro = client.get(updated["urls"]["intro"])
        selected_take = next(
            t for t in updated["takes"] if t["index"] == updated["selected_take"]
        )
        raw_take = client.get(selected_take["audio_url"])
        assert raw_intro.status_code == 200
        assert raw_take.status_code == 200
        assert raw_intro.content[:4] == b"RIFF"
        assert raw_take.content[:4] == b"RIFF"


@requires_ffmpeg
def test_regenerate_intro_clears_manual_edit_flag(make_client, tmp_path):
    with make_client() as (client, _, _, _):
        job = _render(client, intro=True, intro_text="Dẫn thơ ban đầu.")
        JobStore(tmp_path / "jobs" / job["job_id"]).update(
            lambda current: {
                **current,
                "intro": {
                    **(current.get("intro") or {}),
                    "manual_edit": {"at": "2026-12-04T00:00:00Z", "original_file": "intro.pre_edit.wav"},
                    "duration_s": 0.6,
                },
            }
        )

        regen_resp = client.post(
            f"/api/jobs/{job['job_id']}/intro/retry",
            json={"text": "Dẫn thơ mới thay bản sửa tay."},
        )
        assert regen_resp.status_code == 200, regen_resp.text
        intro = regen_resp.json()["job"]["intro"]
        assert "manual_edit" not in intro
        assert "duration_s" not in intro
