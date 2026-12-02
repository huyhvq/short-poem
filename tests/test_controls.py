"""Control layer cho API — preview, append Take, chọn Take, Dẫn thơ (ticket 09).

Seam: public functions in `pipeline.controls`; fake provider + tmp_path, không mạng.
"""

import json
import shutil

import pytest

from pipeline.cache import TTSCache
from pipeline.controls import (
    ControlsError,
    JobBusyError,
    append_takes,
    job_preview,
    preview_poem,
    retry_intro_and_mix,
    select_take,
    suggest_intro_draft,
    suggest_intro_for_job,
)
from pipeline.fakes import FakeASRProvider, FakeTextProvider, FakeTTSProvider
from pipeline.intro import IntroSuggestionError
from pipeline.jobstore import JobStore
from pipeline.render import run_job
from pipeline.retry import ProviderHTTPError
from pipeline.score import load_thresholds

POEM = "Trăm năm trong cõi người ta\nChữ tài chữ mệnh khéo là ghét nhau"
PRICE_INFO = {
    "model": "fake-model",
    "pricing": {"audio_tokens_per_second": 25, "output_usd_per_1m": 9.0},
}
VOICE_ENTRY = {"f0_band": [150, 260]}

requires_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg"), reason="cần ffmpeg"
)


async def _render(
    tmp_path,
    *,
    takes: int = 2,
    intro_enabled: bool = False,
    intro_text: str | None = None,
    provider: FakeTTSProvider | None = None,
):
    fake = provider or FakeTTSProvider(duration_s=1.0, cost_usd=0.001)
    job_dir = tmp_path / "job"
    manifest, _ = await run_job(
        POEM,
        provider=fake,
        voice="fake-voice",
        style="slow",
        takes=takes,
        job_dir=job_dir,
        title="Truyện Kiều",
        author="Nguyễn Du",
        cache=TTSCache(tmp_path / "cache"),
        run_nonce="n",
        provider_name="fake",
        model="fake-model",
        concurrency=1,
        intro_enabled=intro_enabled,
        intro_text=intro_text,
    )
    (job_dir / "poem.txt").write_text(POEM, encoding="utf-8")
    return job_dir, fake, manifest


def _cost_log(job_dir):
    path = job_dir / "cost_log.jsonl"
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


# ---------------------------------------------------------------- preview


def test_preview_poem_returns_preview_and_scales_cost_with_takes(monkeypatch):
    import socket

    def _no_network(*_args, **_kwargs):
        raise AssertionError("preview không được mở network socket")

    monkeypatch.setattr(socket, "socket", _no_network)

    one = preview_poem(POEM, price_info=PRICE_INFO, takes=1)
    three = preview_poem(POEM, price_info=PRICE_INFO, takes=3)

    assert one["speech_text"]
    assert one["pause_plan"]
    assert one["meter"] == "luc_bat"
    assert one["cost_basis"]["takes"] == 1
    assert three["cost_basis"]["takes"] == 3
    assert three["estimated_cost_usd"] == pytest.approx(
        one["estimated_cost_usd"] * 3
    )


def test_job_preview_reads_poem_file_and_manifest_rhythm_takes(tmp_path):
    job_dir = tmp_path / "job"
    store = JobStore(job_dir)
    store.create(job_id="job", title="Truyện Kiều", author="Nguyễn Du")
    (job_dir / "poem.txt").write_text(POEM, encoding="utf-8")

    def seed(manifest):
        manifest["rhythm"] = "ngat_dai"
        manifest["takes_requested"] = 4
        return manifest

    store.update(seed)

    data = job_preview(job_dir, price_info=PRICE_INFO)

    assert data["original_text"] == POEM
    assert data["title"] == "Truyện Kiều"
    assert data["author"] == "Nguyễn Du"
    assert data["rhythm_preset"] == "ngat_dai"
    assert data["cost_basis"]["takes"] == 4


def test_job_preview_falls_back_to_rendered_takes_and_raises_for_missing_job(tmp_path):
    job_dir = tmp_path / "job"
    JobStore(job_dir).create(job_id="job")
    (job_dir / "poem.txt").write_text(POEM, encoding="utf-8")

    def seed(manifest):
        manifest["takes"] = [{"index": 0}, {"index": 1}, {"index": 2}]
        return manifest

    JobStore(job_dir).update(seed)
    assert job_preview(job_dir, price_info=PRICE_INFO)["cost_basis"]["takes"] == 3

    with pytest.raises(ControlsError):
        job_preview(tmp_path / "missing", price_info=PRICE_INFO)


# ---------------------------------------------------------------- Dẫn thơ suggest


async def test_suggest_intro_draft_calls_text_provider_only():
    text_provider = FakeTextProvider(text="Một đoạn dẫn thơ.")

    result = await suggest_intro_draft(
        text_provider, POEM, title="Truyện Kiều", author="Nguyễn Du"
    )

    assert result["draft"] == "Một đoạn dẫn thơ."
    assert result["cost_usd"] == pytest.approx(text_provider.cost_usd)
    assert result["request_id"] == "fake-text-1"
    assert len(text_provider.calls) == 1


async def test_suggest_intro_for_job_stores_draft_and_text_cost(tmp_path):
    job_dir, _, before = await _render(tmp_path, takes=2)
    text_provider = FakeTextProvider(text="Dẫn thơ mới.", cost_usd=0.0002)

    result = await suggest_intro_for_job(job_dir, text_provider)

    assert result["draft"] == "Dẫn thơ mới."
    assert len(text_provider.calls) == 1
    manifest = JobStore(job_dir).read()
    assert manifest["intro"]["text"] == "Dẫn thơ mới."
    assert manifest["intro"]["enabled"] is True
    assert manifest["cost"]["text"] == pytest.approx(0.0002)
    assert manifest["cost"]["attempt_text"] == pytest.approx(0.0002)
    assert manifest["cost"]["tts"] == pytest.approx(before["cost"]["tts"])
    assert manifest["cost_usd"] == pytest.approx(
        before["cost"]["total"] + 0.0002
    )
    assert result["job"]["intro"]["text"] == "Dẫn thơ mới."

    text_entries = [e for e in _cost_log(job_dir) if e["stage"] == "text"]
    assert len(text_entries) == 1
    assert text_entries[0]["cost_usd"] == pytest.approx(0.0002)
    assert text_entries[0]["provider"] == "fake"
    assert text_entries[0]["model"] == "fake-text-model"


async def test_suggest_intro_for_job_records_billed_rejected_draft(tmp_path):
    job_dir, _, before = await _render(tmp_path, takes=2)
    text_provider = FakeTextProvider(
        text=" ".join(["từ"] * 65) + ".", cost_usd=0.0003
    )

    with pytest.raises(IntroSuggestionError):
        await suggest_intro_for_job(job_dir, text_provider)

    manifest = JobStore(job_dir).read()
    assert manifest["cost"]["text"] == pytest.approx(0.0003)
    assert manifest["intro"]["text"] == ""
    assert manifest["cost_usd"] == pytest.approx(
        before["cost"]["total"] + 0.0003
    )
    text_entries = [e for e in _cost_log(job_dir) if e["stage"] == "text"]
    assert len(text_entries) == 1


# ---------------------------------------------------------------- append Take


async def test_append_takes_adds_exactly_requested_and_keeps_existing(tmp_path):
    job_dir, fake, before = await _render(tmp_path, takes=2)
    take_files_before = {
        path.name: path.read_bytes() for path in job_dir.glob("take*.wav")
    }
    calls_before = len(fake.calls)

    manifest = await append_takes(
        job_dir,
        tts_provider=fake,
        count=2,
        cache=TTSCache(tmp_path / "cache"),
        concurrency=1,
    )

    assert len(fake.calls) == calls_before + 2
    assert [take["index"] for take in manifest["takes"]] == [0, 1, 2, 3]
    assert (job_dir / "take3.wav").exists()
    assert (job_dir / "take4.wav").exists()
    for name, data in take_files_before.items():
        assert (job_dir / name).read_bytes() == data
    assert manifest["stages"]["takes"]["status"] == "done"
    assert manifest["cost"]["tts"] == pytest.approx(before["cost"]["tts"] + 0.002)
    assert manifest["cost"]["attempt_tts"] == pytest.approx(
        before["cost"]["attempt_tts"] + 0.002
    )
    assert manifest["state"] == "done"

    tts_entries = [e for e in _cost_log(job_dir) if e["stage"] == "tts"]
    assert len(tts_entries) == 4


async def test_append_takes_asrs_only_new_takes_when_transcripts_exist(tmp_path):
    from pipeline.score_job import score_job

    job_dir, fake, _ = await _render(tmp_path, takes=2)
    first_asr = FakeASRProvider(transcript="hoàn toàn sai lệch")
    await score_job(
        job_dir,
        asr_provider=first_asr,
        voice_entry=VOICE_ENTRY,
        thresholds=load_thresholds(),
    )
    assert len(first_asr.calls) == 2

    second_asr = FakeASRProvider(transcript="hoàn toàn sai lệch")
    manifest = await append_takes(
        job_dir,
        tts_provider=fake,
        count=1,
        cache=TTSCache(tmp_path / "cache"),
        asr_provider=second_asr,
        voice_entry=VOICE_ENTRY,
        thresholds=load_thresholds(),
        concurrency=1,
    )

    assert len(second_asr.calls) == 1  # chỉ Take mới, transcript cũ được reuse
    assert len(manifest["takes"]) == 3
    assert all(take["score"] is not None for take in manifest["takes"])


async def test_append_takes_scores_new_takes_and_preserves_override(tmp_path):
    job_dir, fake, _ = await _render(tmp_path, takes=2)
    store = JobStore(job_dir)

    def seed_override(manifest):
        manifest["selected_take"] = 0
        manifest["selected_mode"] = "override"
        manifest["selected_reason"] = "người dùng chọn take 1"
        manifest["takes"][0]["selected"] = True
        manifest["takes"][1]["selected"] = False
        return manifest

    store.update(seed_override)
    asr = FakeASRProvider(transcript="hoàn toàn sai lệch")

    manifest = await append_takes(
        job_dir,
        tts_provider=fake,
        count=1,
        cache=TTSCache(tmp_path / "cache"),
        asr_provider=asr,
        voice_entry=VOICE_ENTRY,
        thresholds=load_thresholds(),
        concurrency=1,
    )

    assert len(manifest["takes"]) == 3
    assert all(take["score"] is not None for take in manifest["takes"])
    assert manifest["takes"][2]["transcript"] is not None
    assert manifest["selected_take"] == 0
    assert manifest["selected_mode"] == "override"
    assert manifest["selected_reason"] == "người dùng chọn take 1"
    assert manifest["takes"][0]["selected"] is True
    assert not any(take["selected"] for take in manifest["takes"][1:])


async def test_append_takes_rejects_busy_job_zero_count_and_no_takes(tmp_path):
    job_dir, fake, _ = await _render(tmp_path, takes=2)
    JobStore(job_dir).update(lambda manifest: manifest | {"state": "running"})

    with pytest.raises(JobBusyError):
        await append_takes(job_dir, tts_provider=fake, count=1)

    empty_dir = tmp_path / "empty"
    store = JobStore(empty_dir)
    store.create(job_id="empty")
    store.update(lambda manifest: manifest | {"state": "done"})

    with pytest.raises(ControlsError):
        await append_takes(empty_dir, tts_provider=fake, count=1)

    done_dir, done_fake, _ = await _render(tmp_path / "other", takes=1)
    with pytest.raises(ControlsError):
        await append_takes(done_dir, tts_provider=done_fake, count=0)


# ---------------------------------------------------------------- select Take


@requires_ffmpeg
async def test_select_take_sets_override_and_remixes_without_tts(tmp_path):
    job_dir, fake, _ = await _render(tmp_path, takes=2)
    calls_before = len(fake.calls)

    manifest = await select_take(job_dir, take_index=1, preset="san_khau_kho")

    assert len(fake.calls) == calls_before
    assert manifest["selected_take"] == 1
    assert manifest["selected_mode"] == "override"
    assert "take 2" in manifest["selected_reason"]
    assert manifest["takes"][1]["selected"] is True
    assert manifest["takes"][0]["selected"] is False
    assert manifest["final"]["preset"] == "san_khau_kho"
    assert manifest["final"]["take_index"] == 1
    assert (job_dir / "final.wav").exists()
    assert manifest["state"] == "done"


@requires_ffmpeg
async def test_select_take_selection_survives_failed_wet_mix(tmp_path):
    job_dir, fake, _ = await _render(tmp_path, takes=2)
    calls_before = len(fake.calls)

    manifest = await select_take(
        job_dir,
        take_index=1,
        preset="san_khau",
        music_path=tmp_path / "missing.m4a",
    )

    assert len(fake.calls) == calls_before
    assert manifest["selected_take"] == 1
    assert manifest["selected_mode"] == "override"
    assert manifest["state"] == "partial"
    assert manifest["final"] is None
    assert manifest["stages"]["mix"]["status"] == "failed"
    assert len(manifest["takes"]) == 2


async def test_select_take_rejects_unknown_take_and_busy_job(tmp_path):
    job_dir, _, _ = await _render(tmp_path, takes=2)

    with pytest.raises(ControlsError):
        await select_take(job_dir, take_index=9, preset="san_khau_kho")

    JobStore(job_dir).update(lambda manifest: manifest | {"state": "running"})
    with pytest.raises(JobBusyError):
        await select_take(job_dir, take_index=0, preset="san_khau_kho")


# ---------------------------------------------------------------- retry intro


@requires_ffmpeg
async def test_retry_intro_and_mix_rerenders_only_intro_and_keeps_takes(tmp_path):
    job_dir, _, _ = await _render(
        tmp_path, takes=2, intro_enabled=True, intro_text="Dẫn thơ cũ."
    )
    take_files_before = {
        path.name: path.read_bytes() for path in job_dir.glob("take*.wav")
    }

    def edit_intro(manifest):
        manifest["intro"]["text"] = "Dẫn thơ mới."
        # Mix cần một Take đã chọn (trong luồng thật là Auto-pick/override).
        manifest["selected_take"] = 0
        manifest["selected_mode"] = "auto"
        manifest["takes"][0]["selected"] = True
        return manifest

    JobStore(job_dir).update(edit_intro)
    tts = FakeTTSProvider(duration_s=1.5, cost_usd=0.002)

    manifest = await retry_intro_and_mix(
        job_dir, tts_provider=tts, preset="san_khau_kho"
    )

    assert len(tts.calls) == 1
    assert tts.calls[0][0] == "Dẫn thơ mới."
    assert tts.calls[0][1] == "fake-voice"
    assert "narration" in tts.calls[0][2].lower()
    for name, data in take_files_before.items():
        assert (job_dir / name).read_bytes() == data
    assert manifest["intro"]["text"] == "Dẫn thơ mới."
    assert manifest["stages"]["intro"]["status"] == "done"
    assert manifest["final"]["preset"] == "san_khau_kho"
    assert manifest["state"] == "done"


async def test_retry_intro_failure_preserves_takes_and_marks_intro_failed(tmp_path):
    job_dir, _, _ = await _render(
        tmp_path, takes=2, intro_enabled=True, intro_text="Dẫn thơ cũ."
    )
    take_files_before = {
        path.name: path.read_bytes() for path in job_dir.glob("take*.wav")
    }

    def edit_intro(manifest):
        manifest["intro"]["text"] = "Dẫn thơ mới."
        return manifest

    JobStore(job_dir).update(edit_intro)
    tts = FakeTTSProvider(fail_on={1: ProviderHTTPError(500, "intro boom")})

    with pytest.raises(ProviderHTTPError):
        await retry_intro_and_mix(job_dir, tts_provider=tts, preset="san_khau_kho")

    manifest = JobStore(job_dir).read()
    assert manifest["stages"]["intro"]["status"] == "failed"
    assert "intro boom" in manifest["stages"]["intro"]["error"]
    assert manifest["state"] == "failed"
    assert len(manifest["takes"]) == 2
    for name, data in take_files_before.items():
        assert (job_dir / name).read_bytes() == data
