"""Seam tests cho Phase 2 Console Controls qua create_app + TestClient (spec §Testing Decisions)."""
from __future__ import annotations

import math
import shutil
import struct
import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pipeline.api.app import create_app
from pipeline.audition import filter_candidates
from pipeline.audio import pcm_to_wav_bytes
from pipeline.config import Config
from pipeline.fakes import FakeASRProvider, FakeTextProvider, FakeTTSProvider
from pipeline.jobstore import JobStore
from pipeline.types import Cost, TranscriptResult

POEM = "Trăm năm trong cõi người ta\nChữ tài chữ mệnh khéo là ghét nhau"
requires_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="cần ffmpeg")


def _sine_pcm(freq_hz: float, *, sample_rate: int = 24000, duration_s: float = 0.8) -> bytes:
    n = int(sample_rate * duration_s)
    amp = 0.25 * 32767
    samples = [int(amp * math.sin(2.0 * math.pi * freq_hz * i / sample_rate)) for i in range(n)]
    return struct.pack(f"<{n}h", *samples)


class PitchTTSProvider(FakeTTSProvider):
    """Fake TTS phát sóng sin theo `voice` (nữ ~180 Hz, nam ~110 Hz) để kiểm F0 Score."""

    def __init__(self, *, voice_freqs: dict[str, float] | None = None, **kwargs):
        super().__init__(**kwargs)
        self.voice_freqs = voice_freqs or {}

    async def synthesize(self, speech_text: str, voice: str, style: str | None = None):
        self.calls.append({"speech_text": speech_text, "voice": voice, "style": style})
        freq = self.voice_freqs.get(voice)
        if freq is None:
            return await super().synthesize(speech_text, voice, style)
        pcm = _sine_pcm(freq, sample_rate=self.sample_rate, duration_s=self.duration_s)
        from pipeline.types import AudioResult

        return AudioResult(
            audio=pcm,
            format="pcm",
            sample_rate=self.sample_rate,
            channels=1,
            sampwidth=2,
            duration_s=self.duration_s,
            cost=Cost(usd=self.cost_usd, source="fake"),
            request_id=f"pitch-{len(self.calls)}",
        )


class SequenceASRProvider(FakeASRProvider):
    """Fake ASR có thể cấu hình fail theo thứ tự lần gọi để test Unscored + Retry Score."""

    def __init__(self, outcomes: list[str | Exception], *, cost_usd: float = 0.0005):
        super().__init__(transcript="", cost_usd=cost_usd)
        self._outcomes = list(outcomes)

    async def transcribe(self, pcm: bytes, sample_rate: int, *, channels: int = 1, sampwidth: int = 2):
        self.calls.append({"bytes": len(pcm), "sample_rate": sample_rate})
        outcome = self._outcomes.pop(0) if self._outcomes else ""
        if isinstance(outcome, Exception):
            raise outcome
        return TranscriptResult(
            text=outcome,
            words=[],
            cost=Cost(usd=self.cost_usd, source="fake"),
            request_id=f"seq-asr-{len(self.calls)}",
        )


@pytest.fixture
def make_phase2_client(tmp_path):
    @contextmanager
    def make(*, tts=None, asr=None, text=None, catalog_fetcher=None):
        music_dir = tmp_path / "music"
        music_dir.mkdir(parents=True, exist_ok=True)
        default_music = music_dir / "default.wav"
        default_music.write_bytes(pcm_to_wav_bytes(_sine_pcm(220.0, sample_rate=16000, duration_s=0.5), 16000, 1, 2))

        voices_path = tmp_path / "voices.yaml"
        voices_path.write_text(
            "selected: female-north\n"
            "voices:\n"
            "  - provider: gemini\n"
            "    model: gemini-3.8-flash-tts\n"
            "    voice_id: female-north\n"
            "    label: Nữ trầm\n"
            "    gender: female\n"
            "    pitch: low\n"
            "    f0_band: [145, 220]\n",
            encoding="utf-8",
        )
        respell_path = tmp_path / "respell.yaml"
        respell_path.write_text("entries: {}\n", encoding="utf-8")

        config = replace(
            Config.load(),
            gemini_api_key="",
            tts_voice="",
            takes_default=2,
            takes_max=5,
            music_path=str(default_music),
        )
        tts = tts or PitchTTSProvider(
            voice_freqs={"female-north": 180.0, "male-south": 110.0},
            duration_s=1.0,
            cost_usd=0.001,
        )
        asr = asr or FakeASRProvider(transcript="", cost_usd=0.0002)
        text = text or FakeTextProvider()
        app = create_app(
            config=config,
            tts_provider=tts,
            asr_provider=asr,
            text_provider=text,
            jobs_root=tmp_path / "jobs",
            cache_root=tmp_path / "cache",
            music_path=default_music,
            music_dir=music_dir,
            audition_dir=tmp_path / "audition",
            voices_path=voices_path,
            respell_path=respell_path,
            voice_catalog_fetcher=catalog_fetcher,
        )
        with TestClient(app) as client:
            yield client, tts, asr, tmp_path

    return make


def _wait(client: TestClient, job_id: str, timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = client.get(f"/api/jobs/{job_id}").json()
        if data.get("worker_finished"):
            return data
        time.sleep(0.02)
    raise AssertionError(f"Job {job_id} chưa xong sau {timeout}s")


# ---------------------------------------------------------------- A. Respell 2 tầng & Văn bản đọc sửa tay


def test_two_tier_respell_single_pass_merge_and_override(make_phase2_client):
    with make_phase2_client() as (client, tts, _asr, _tmp):
        # Lưu Respell Global: có cặp dễ dính dây chuyền A -> B, B -> C và từ có thể ngoại lệ
        put_res = client.put(
            "/api/respell",
            json={
                "entries": {
                    "người ta": "con người",
                    "người": "ai",
                    "Kiều": "Kiêu",
                }
            },
        )
        assert put_res.status_code == 200, put_res.text
        assert client.get("/api/respell").json()["entries"] == {
            "người ta": "con người",
            "người": "ai",
            "Kiều": "Kiêu",
        }

        # Preview với Respell Theo bài ghi đè "con người" -> không thay dây chuyền thành "con ai",
        # đồng thời giữ Global và kiểm `Từ = Từ` tắt rule "người".
        prev = client.post(
            "/api/preview",
            json={
                "poem": "Trăm năm trong cõi người ta\nNgười đi Kiều ở",
                "respell": {"người": "người", "Kiều": "Kiều mới"},
                "takes": 1,
            },
        )
        assert prev.status_code == 200, prev.text
        data = prev.json()
        # "người ta" đổi thành "con người" (single-pass, không dính rule cũ);
        # "Người" giữ nguyên vì Job đặt "người = người"; "Kiều" theo Job thành "Kiều mới".
        assert "con người" in data["speech_text"].lower()
        assert "con ai" not in data["speech_text"].lower()
        assert "người đi" in data["speech_text"].lower()
        assert "kiều mới" in data["speech_text"].lower()
        assert "người" not in data["respell_applied"]

        # Kiểm tắt hoàn toàn Global với apply_global_respell=False
        no_global = client.post(
            "/api/preview",
            json={
                "poem": "Trăm năm trong cõi người ta",
                "apply_global_respell": False,
            },
        ).json()
        assert "con người" not in no_global["speech_text"].lower()
        assert no_global["respell_global"] == {}

        # Global vẫn nguyên vẹn trên đĩa
        assert client.get("/api/respell").json()["entries"]["người"] == "ai"
        assert tts.calls == []


def test_manual_speech_text_warns_on_syllable_mismatch_and_separates_tts_cache(make_phase2_client):
    with make_phase2_client() as (client, tts, _asr, _tmp):
        # Sửa tay lệch số Tiếng -> Preview cảnh báo rõ nhưng vẫn giữ đúng văn bản đọc
        prev = client.post(
            "/api/preview",
            json={
                "poem": POEM,
                "speech_text": "Trăm năm <breath> trong CÕI.",
                "takes": 1,
            },
        )
        assert prev.status_code == 200, prev.text
        pdata = prev.json()
        assert pdata["speech_text_edited"] is True
        assert pdata["speech_text"] == "Trăm năm <breath> trong CÕI."
        assert any("Tiếng" in w for w in pdata["warnings"])

        # Render 1: mặc định (từ normalize)
        r1 = client.post(
            "/api/render",
            json={"poem": POEM, "takes": 1, "mix_preset": "san_khau_kho"},
        )
        job1 = _wait(client, r1.json()["job_id"])
        assert job1["speech_text_edited"] is False

        # Render 2: bản sửa tay -> phải sinh call TTS mới (take_id khác cache ADR-0001)
        custom_text = "Trăm NĂM <breath> trong cõi người ta <short pause> Chữ tài chữ mệnh khéo là GHÉT nhau."
        r2 = client.post(
            "/api/render",
            json={
                "poem": POEM,
                "takes": 1,
                "mix_preset": "san_khau_kho",
                "speech_text": custom_text,
            },
        )
        job2 = _wait(client, r2.json()["job_id"])
        assert job2["speech_text_edited"] is True
        assert job2["speech_text"] == custom_text
        assert job2["takes"][0]["provider"]["cached"] is False
        assert tts.calls[-1]["speech_text"] == custom_text
        assert job1["takes"][0]["take_id"] != job2["takes"][0]["take_id"]


# ---------------------------------------------------------------- B. Kho nhạc nền & Remix 0đ


@requires_ffmpeg
def test_music_library_upload_delete_safety_and_remix_preserves_auto_mode(make_phase2_client):
    with make_phase2_client() as (client, tts, _asr, _tmp):
        # Liệt kê ban đầu có default.wav được bảo vệ
        tracks = client.get("/api/music").json()["tracks"]
        assert len(tracks) == 1 and tracks[0]["is_default"] is True

        # Từ chối đuôi sai và tên traversal
        bad_ext = client.post(
            "/api/music",
            files={"file": ("notes.txt", b"hello", "text/plain")},
        )
        assert bad_ext.status_code == 400
        assert client.get("/api/music/..%2F..%2Fetc%2Fpasswd").status_code in (400, 404)
        assert client.delete("/api/music/default.wav").status_code == 409

        # Upload 2 lần cùng tên -> tự gắn hậu tố, không ghi đè
        wav_bytes = pcm_to_wav_bytes(_sine_pcm(330.0, sample_rate=16000, duration_s=0.4), 16000, 1, 2)
        up1 = client.post("/api/music", files={"file": ("Mưa Rơi.wav", wav_bytes, "audio/wav")})
        assert up1.status_code == 201, up1.text
        track1 = up1.json()["track"]
        up2 = client.post("/api/music", files={"file": ("Mưa Rơi.wav", wav_bytes, "audio/wav")})
        assert up2.status_code == 201
        track2 = up2.json()["track"]
        assert track1["name"] != track2["name"]
        assert client.get(track1["url"]).status_code == 200

        # Chặn path traversal ở POST /api/render
        bad_render = client.post("/api/render", json={"poem": POEM, "music": "../../etc/passwd"})
        assert bad_render.status_code == 400

        # Render với track1 -> Final dùng track1
        r = client.post(
            "/api/render",
            json={
                "poem": POEM,
                "takes": 2,
                "mix_preset": "san_khau",
                "music": track1["path"],
                "intro": True,
                "intro_text": "Mời bạn lắng nghe.",
            },
        )
        job = _wait(client, r.json()["job_id"])
        assert job["music"] == track1["path"]
        initial_mode = job["selected_mode"]
        tts_calls_before = len(tts.calls)

        # Remix đổi mix_preset & music -> 0đ TTS, giữ nguyên selected_mode ("auto"/"best_effort")
        rm = client.post(
            f"/api/jobs/{job['job_id']}/mix",
            json={"mix_preset": "tho_am", "music": track2["path"]},
        )
        assert rm.status_code == 200, rm.text
        remixed = rm.json()["job"]
        assert remixed["selected_mode"] == initial_mode
        assert remixed["mix_preset"] == "tho_am"
        assert remixed["music"] == track2["path"]
        assert len(tts.calls) == tts_calls_before

        # Retry Dẫn thơ không truyền music mới -> giữ nguyên track2 chứ không tụt về default!
        ri = client.post(
            f"/api/jobs/{job['job_id']}/intro/retry",
            json={"text": "Lời dẫn mới nhẹ nhàng."},
        )
        assert ri.status_code == 200, ri.text
        retried = ri.json()["job"]
        assert retried["music"] == track2["path"]

        # Xoá track phụ OK
        del_res = client.delete(f"/api/music/{track2['name']}")
        assert del_res.status_code == 200
        assert all(t["name"] != track2["name"] for t in client.get("/api/music").json()["tracks"])


# ---------------------------------------------------------------- C. Retry Score, Quản lý Job & voice_entry


@requires_ffmpeg
def test_retry_score_reuses_asr_respects_override_and_job_delete_filters(make_phase2_client):
    # Take 0 succeeds ASR, Take 1 fails -> Unscored -> then succeeds on retry!
    seq_asr = SequenceASRProvider(
        outcomes=[
            POEM,
            RuntimeError("ASR tạm lỗi"),
            POEM,  # retry cho Take 1
            POEM,  # force_asr Take 0
            POEM,  # force_asr Take 1
        ],
        cost_usd=0.0005,
    )
    with make_phase2_client(asr=seq_asr) as (client, tts, _asr, tmp_path):
        r = client.post(
            "/api/render",
            json={
                "poem": POEM,
                "title": "Thu Điếu",
                "author": "Nguyễn Khuyến",
                "rhythm_config": {"name": "tu_nhien", "line_caesura": {"0": [], "1": []}},
                "takes": 2,
                "mix_preset": "san_khau_kho",
            },
        )
        job = _wait(client, r.json()["job_id"])
        assert job["takes"][1]["asr_status"] == "unscored"
        assert len(seq_asr.calls) == 2
        tts_before = len(tts.calls)

        # Retry Score với force_asr=false: chỉ gọi ASR thêm 1 lần cho Take 1 Unscored
        sc1 = client.post(f"/api/jobs/{job['job_id']}/score", json={"force_asr": False})
        assert sc1.status_code == 200, sc1.text
        scored1 = sc1.json()["job"]
        assert scored1["takes"][1]["asr_status"] == "ok"
        assert len(seq_asr.calls) == 3
        assert len(tts.calls) == tts_before

        # Chọn Take 1 thủ công (override) -> Retry Score force_asr=true phải giữ override và gọi lại cả 2 Take
        client.post(f"/api/jobs/{job['job_id']}/select", json={"take_index": 1})
        sc2 = client.post(f"/api/jobs/{job['job_id']}/score", json={"force_asr": True})
        assert sc2.status_code == 200, sc2.text
        scored2 = sc2.json()["job"]
        assert scored2["selected_mode"] == "override"
        assert scored2["selected_take"] == 1
        assert len(seq_asr.calls) == 5

        # Tìm kiếm & lọc danh sách Job
        found = client.get("/api/jobs", params={"q": "Nguyễn Khuyến", "state": "done"}).json()["jobs"]
        assert len(found) == 1 and found[0]["job_id"] == job["job_id"]
        assert client.get("/api/jobs", params={"state": "failed"}).json()["jobs"] == []

        # Cache TTS vẫn tồn tại trước và sau khi xoá Job
        cache_files_before = list((tmp_path / "cache").rglob("*"))
        assert len(cache_files_before) > 0
        del_job = client.delete(f"/api/jobs/{job['job_id']}")
        assert del_job.status_code == 200
        assert client.get(f"/api/jobs/{job['job_id']}").status_code == 404
        assert len(list((tmp_path / "cache").rglob("*"))) == len(cache_files_before)


def test_delete_busy_job_returns_409(make_phase2_client):
    with make_phase2_client() as (client, _tts, _asr, tmp_path):
        job_dir = tmp_path / "jobs" / "job-busy1"
        JobStore(job_dir).create(job_id="job-busy1", state="running", title="Đang chạy")
        res = client.delete("/api/jobs/job-busy1")
        assert res.status_code == 409
        assert job_dir.exists()


# ---------------------------------------------------------------- D. Đa Giọng, Audition & Hot-reload


def test_voice_catalog_audition_save_hot_reload_and_per_job_f0_band(make_phase2_client):
    fake_catalog = [
        {"id": "female-north", "display_name": "Nữ Bắc", "gender": "female", "pitch": "low"},
        {"id": "male-south", "display_name": "Nam Miền Nam", "gender": "male", "pitch": "low"},
    ]

    async def fetcher(*, gender=None, pitch=None):
        return fake_catalog

    with make_phase2_client(catalog_fetcher=fetcher) as (client, _tts, _asr, tmp_path):
        # 1. Catalog hỗ trợ lọc giới tính nam
        cat = client.get("/api/voices/catalog", params={"gender": "male"}).json()["voices"]
        assert [v["id"] for v in cat] == ["male-south"]
        assert cat[0]["saved"] is False

        # 2. Audition 1 câu -> sinh WAV mẫu, đo F0 ~110 Hz và gợi ý f0_band quanh 110 Hz
        custom_style = "Northern Vietnamese female voice, warm slow poetic recitation, suited for classic verse"
        aud = client.post(
            "/api/voices/audition",
            json={
                "voice_id": "male-south",
                "style": custom_style,
                "sample": "Trăm năm trong cõi người ta.",
            },
        )
        assert aud.status_code == 200, aud.text
        assert _tts.calls[-1]["style"] == custom_style
        adata = aud.json()
        assert adata["cost_usd"] > 0
        assert 100 <= adata["f0_median_hz"] <= 120
        assert adata["suggested_f0_band"][0] < 110 < adata["suggested_f0_band"][1]
        assert client.get(adata["audio_url"]).status_code == 200

        # 3. Lưu vào voices.yaml -> hot-reload ngay trong /api/presets
        saved = client.post(
            "/api/voices",
            json={
                "voice_id": "male-south",
                "label": "Nam Trầm Miền Nam",
                "gender": "male",
                "pitch": "low",
                "f0_band": adata["suggested_f0_band"],
            },
        )
        assert saved.status_code == 200, saved.text
        presets = client.get("/api/presets").json()
        male_entry = next(v for v in presets["voices"]["voices"] if v["voice_id"] == "male-south")
        assert male_entry["sample_available"] is True
        assert male_entry["f0_band"] == adata["suggested_f0_band"]

        # 4. Render ngay với giọng nam vừa lưu -> Score chấm pitch đạt theo f0_band của male-south (~110 Hz)!
        r = client.post(
            "/api/render",
            json={
                "poem": POEM,
                "voice": "male-south",
                "takes": 1,
                "mix_preset": "san_khau_kho",
            },
        )
        job = _wait(client, r.json()["job_id"])
        assert job["voice"] == "male-south"
        assert job["takes"][0]["score"]["breakdown"]["pitch"] == 1.0


def test_audition_filter_candidates_supports_optional_gender_and_pitch():
    voices = [
        {"id": "f1", "gender": "female", "pitch": "low"},
        {"id": "m1", "gender": "male", "pitch": "medium"},
    ]
    assert [v["id"] for v in filter_candidates(voices, gender=None, pitch=None)] == ["f1", "m1"]
    assert [v["id"] for v in filter_candidates(voices, gender="male", pitch=None)] == ["m1"]
