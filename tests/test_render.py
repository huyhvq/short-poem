import base64
import json

import httpx
import pytest

from pipeline.audio import pcm_to_wav_bytes
from pipeline.cache import TTSCache
from pipeline.fakes import FakeTTSProvider
from pipeline.render import main, provider_error_message, run_job
from pipeline.tts import GeminiTTSProvider, ProviderHTTPError

LUC_BAT = "Trăm năm trong cõi người ta\nChữ tài chữ mệnh khéo là ghét nhau"
PRICING = {"input_usd_per_1m": 0.5, "output_usd_per_1m": 9.0, "audio_tokens_per_second": 25}


def _wav_b64(seconds: float = 0.5) -> str:
    pcm = bytes(int(seconds * 24000) * 2)
    return base64.b64encode(pcm_to_wav_bytes(pcm, 24000, 1, 2)).decode()


async def _noop_sleep(_: float) -> None:
    return None


async def test_run_job_with_fake_provider(tmp_path):
    fake = FakeTTSProvider(duration_s=2.0, cost_usd=0.001)
    cache = TTSCache(tmp_path / "cache")
    job_dir = tmp_path / "job1"

    manifest, norm = await run_job(
        LUC_BAT,
        provider=fake,
        voice="fake-voice",
        style="slow",
        takes=3,
        job_dir=job_dir,
        title="Truyện Kiều",
        author="Nguyễn Du",
        cache=cache,
        run_nonce="nonce-1",
        provider_name="fake",
        model="fake-model",
        concurrency=2,
    )

    assert norm.meter == "luc_bat"
    assert len(manifest["takes"]) == 3
    assert manifest["cost_usd"] == pytest.approx(0.003)
    assert (job_dir / "speech_text.txt").exists()
    assert (job_dir / "pause_plan.json").exists()
    assert (job_dir / "manifest.json").exists()
    for i in (1, 2, 3):
        assert (job_dir / f"take{i}.wav").exists()
    assert len(fake.calls) == 3

    saved = json.loads((job_dir / "manifest.json").read_text(encoding="utf-8"))
    assert saved["schema_version"] == 2
    assert saved["job_id"] == "job1"
    assert saved["created_at"] and saved["updated_at"]
    assert saved["state"] == "done"
    assert set(saved["stages"]) == {"normalize", "intro", "takes", "score", "mix"}
    assert saved["stages"]["normalize"]["status"] == "done"
    assert saved["stages"]["takes"]["status"] == "done"
    assert saved["stages"]["intro"]["status"] == "skipped"
    take = saved["takes"][0]
    assert take["audio"] == "take1.wav"
    assert take["duration_s"] == pytest.approx(2.0)
    assert take["provider"]["name"] == "fake"
    assert take["provider"]["model"] == "fake-model"
    assert take["provider"]["voice"] == "fake-voice"
    assert take["transcript"] is None
    assert take["score"] is None
    assert take["selected"] is False
    assert saved["cost"]["tts"] == pytest.approx(0.003)
    assert saved["cost"]["asr"] == 0.0
    assert saved["cost"]["text"] == 0.0
    assert saved["cost"]["total"] == pytest.approx(0.003)
    assert saved["cost"]["cost_usd"] == pytest.approx(0.003)
    assert saved["cost"]["attempt_cost_usd"] == pytest.approx(0.003)
    assert saved["cost_log"] == "cost_log.jsonl"
    assert saved["errors"] == []
    assert saved["selected_take"] is None
    assert saved["selected_mode"] is None
    assert saved["intro"]["enabled"] is False
    assert saved["final"] is None


def _luc_bat_words_with_pauses() -> list[dict]:
    """14 Tiếng cho LUC_BAT với 3 khoảng nghỉ khớp preset tu_nhien (sau tiếng 2, 6, 10)."""
    sylls = "Trăm năm trong cõi người ta Chữ tài chữ mệnh khéo là ghét nhau".split()
    words = []
    t = 0.0
    for i, w in enumerate(sylls, start=1):
        words.append({"text": w, "start": round(t, 3), "end": round(t + 0.25, 3)})
        t += 0.25
        if i in (2, 10):
            t += 0.20  # >= ngat_min_pause_s (0.15)
        elif i == 6:
            t += 0.35  # >= min_pause_s (0.22)
    return words


async def test_cache_promotes_only_passing_takes_after_score_and_reuses_both_tts_and_asr(tmp_path):
    from pipeline.fakes import FakeASRProvider
    from pipeline.score import load_thresholds
    from pipeline.score_job import score_job

    fake = FakeTTSProvider(duration_s=4.5, cost_usd=0.001)
    cache = TTSCache(tmp_path / "cache")
    kwargs = dict(
        provider=fake,
        voice="v",
        style="calm recitation",
        takes=2,
        cache=cache,
        provider_name="fake",
        model="m",
    )

    # Lần 1: chỉ render -> chưa ghi Take vào TTSCache (Q16).
    first, _ = await run_job(LUC_BAT, job_dir=tmp_path / "a", **kwargs)
    assert len(fake.calls) == 2
    assert list((tmp_path / "cache").glob("*.pcm")) == []

    # Chấm Score đạt (CER=0, đủ pause) -> Take 0, 1 được commit vào TTSCache kèm ASR transcript.
    speech = first["speech_text"]
    asr1 = FakeASRProvider(transcript=speech, words=_luc_bat_words_with_pauses())
    _, scores = await score_job(
        tmp_path / "a",
        asr_provider=asr1,
        voice_entry={"f0_band": [150, 260]},
        thresholds=load_thresholds(),
        compute_lufs=False,
        cache=cache,
    )
    assert all(not s.hard_fail for s in scores)
    assert len(list((tmp_path / "cache").glob("*.pcm"))) == 2

    # Lần 2: render lại với run_nonce mới -> cache hit 0đ TTS lẫn 0đ ASR!
    second, _ = await run_job(LUC_BAT, job_dir=tmp_path / "b", run_nonce="other-nonce", **kwargs)
    assert len(fake.calls) == 2  # không gọi thêm TTS
    assert all(t["cached"] for t in second["takes"])
    assert second["cost_usd"] == 0.0
    assert (tmp_path / "b" / "asr" / "take1.json").exists()

    asr2 = FakeASRProvider(transcript=speech, words=_luc_bat_words_with_pauses())
    await score_job(
        tmp_path / "b",
        asr_provider=asr2,
        voice_entry={"f0_band": [150, 260]},
        thresholds=load_thresholds(),
        compute_lufs=False,
        cache=cache,
    )
    assert asr2.calls == []  # 0đ ASR vì đã tái sử dụng transcript từ cache!

    # Với bypass_cache=True -> phải gọi lại TTS.
    third, _ = await run_job(
        LUC_BAT, job_dir=tmp_path / "c", bypass_cache=True, **kwargs
    )
    assert len(fake.calls) == 4
    assert all(not t["cached"] for t in third["takes"])


async def test_cost_log_records_provider_attempts(tmp_path):
    fake = FakeTTSProvider(duration_s=1.0, cost_usd=0.002)
    job_dir = tmp_path / "job"

    await run_job(
        LUC_BAT,
        provider=fake,
        voice="v",
        style="s",
        takes=1,
        job_dir=job_dir,
        cache=TTSCache(tmp_path / "cache"),
        run_nonce="n",
        provider_name="fake",
        model="m",
    )

    entries = [
        json.loads(line)
        for line in (job_dir / "cost_log.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(entries) == 1
    assert entries[0]["stage"] == "tts"
    assert entries[0]["attempt"] == 0
    assert entries[0]["status"] == 200
    assert entries[0]["request_id"] == "fake-1"
    assert entries[0]["cost_usd"] == pytest.approx(0.002)
    assert entries[0]["error"] == ""


async def test_cost_log_records_failed_attempts(tmp_path):
    fake = FakeTTSProvider(fail_on={1: ProviderHTTPError(429, "quota")})
    job_dir = tmp_path / "job"

    with pytest.raises(ProviderHTTPError):
        await run_job(
            LUC_BAT,
            provider=fake,
            voice="v",
            style="s",
            takes=1,
            job_dir=job_dir,
            cache=TTSCache(tmp_path / "cache"),
            run_nonce="n",
            provider_name="fake",
            model="m",
        )

    entries = [
        json.loads(line)
        for line in (job_dir / "cost_log.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(entries) == 1
    assert entries[0]["status"] == 429
    assert entries[0]["error"] == "quota"
    assert entries[0]["cost_usd"] == 0.0

    manifest = json.loads((job_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["state"] == "failed"
    assert manifest["stages"]["takes"]["status"] == "failed"
    assert manifest["stages"]["takes"]["error"] == "quota"
    assert any(error["stage"] == "takes" for error in manifest["errors"])
    assert manifest["takes"] == []


async def test_partial_batch_keeps_successful_take_when_another_fails(tmp_path):
    fake = FakeTTSProvider(fail_on={2: ProviderHTTPError(500, "boom")})
    job_dir = tmp_path / "job"

    manifest, _ = await run_job(
        LUC_BAT,
        provider=fake,
        voice="v",
        style="s",
        takes=2,
        job_dir=job_dir,
        cache=TTSCache(tmp_path / "cache"),
        run_nonce="n",
        provider_name="fake",
        model="m",
        concurrency=2,
    )

    entries = [
        json.loads(line)
        for line in (job_dir / "cost_log.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert sorted(entry["status"] for entry in entries) == [200, 500]
    assert manifest["state"] == "partial"
    assert manifest["stages"]["takes"]["status"] == "failed"
    assert len(manifest["takes"]) == 1
    assert (job_dir / "take1.wav").exists()


async def test_retry_attempts_do_not_inflate_take_cost(tmp_path):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                429,
                json={
                    "error": {"code": 429},
                    "details": [{"retryDelay": "1s"}],
                    "usage": {"total_output_tokens": 50},
                },
            )
        return httpx.Response(
            200,
            json={
                "steps": [{"content": [{"type": "audio", "data": _wav_b64(0.5)}]}],
                "usage": {"total_input_tokens": 10, "total_output_tokens": 200},
                "responseId": "ok",
            },
        )

    provider = GeminiTTSProvider(
        "test-key",
        pricing=PRICING,
        transport=httpx.MockTransport(handler),
        sleep_fn=_noop_sleep,
    )
    job_dir = tmp_path / "job"

    manifest, _ = await run_job(
        LUC_BAT,
        provider=provider,
        voice="v",
        style="s",
        takes=1,
        job_dir=job_dir,
        cache=None,
        run_nonce="n",
        provider_name="gemini",
        model="m",
    )

    take = manifest["takes"][0]
    success_cost = 10 / 1e6 * 0.5 + 200 / 1e6 * 9.0
    assert take["cost_usd"] == pytest.approx(success_cost)
    assert take["attempt_cost_usd"] > take["cost_usd"]
    assert manifest["cost_usd"] == pytest.approx(success_cost)
    assert manifest["attempt_cost_usd"] > manifest["cost_usd"]
    assert [attempt["status"] for attempt in take["attempts"]] == [429, 200]

    entries = [
        json.loads(line)
        for line in (job_dir / "cost_log.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [entry["status"] for entry in entries] == [429, 200]


async def test_cost_log_appends_when_same_job_dir_reused(tmp_path):
    from pipeline.fakes import FakeASRProvider
    from pipeline.score import load_thresholds
    from pipeline.score_job import score_job

    fake = FakeTTSProvider(duration_s=1.0, cost_usd=0.001)
    cache = TTSCache(tmp_path / "cache")
    job_dir = tmp_path / "job"
    kwargs = dict(
        provider=fake,
        voice="v",
        style="s",
        takes=1,
        job_dir=job_dir,
        cache=cache,
        run_nonce="n",
        provider_name="fake",
        model="m",
    )

    first, _ = await run_job(LUC_BAT, **kwargs)
    await score_job(
        job_dir,
        asr_provider=FakeASRProvider(
            transcript=first["speech_text"], words=_luc_bat_words_with_pauses()
        ),
        voice_entry={"f0_band": [150, 260]},
        thresholds=load_thresholds(),
        compute_lufs=False,
        cache=cache,
    )
    await run_job(LUC_BAT, **kwargs)

    entries = [
        json.loads(line)
        for line in (job_dir / "cost_log.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    tts_entries = [e for e in entries if e["stage"] == "tts"]
    assert len(tts_entries) == 2
    assert tts_entries[0]["status"] == 200
    assert tts_entries[1]["cached"] is True
    assert tts_entries[1]["status"] == 0


def test_provider_error_message_402():
    msg = provider_error_message(ProviderHTTPError(402, "credits depleted"))
    assert "402" in msg
    assert "prepay" in msg.lower()


def test_provider_error_message_429():
    msg = provider_error_message(ProviderHTTPError(429, "quota"))
    assert "429" in msg


def test_cli_main_fake(tmp_path):
    poem = tmp_path / "poem.txt"
    poem.write_text(LUC_BAT, encoding="utf-8")
    out = tmp_path / "jobs"
    cache = tmp_path / "cache"

    rc = main([str(poem), "--fake", "--takes", "2", "--out", str(out), "--cache", str(cache)])

    assert rc == 0
    jobs = list(out.glob("job-*"))
    assert len(jobs) == 1
    manifest = json.loads((jobs[0] / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["takes"]) == 2


def test_cli_main_fake_renders_intro_from_text(tmp_path):
    poem = tmp_path / "poem.txt"
    poem.write_text(LUC_BAT, encoding="utf-8")
    out = tmp_path / "jobs"

    rc = main(
        [
            str(poem),
            "--fake",
            "--takes",
            "1",
            "--out",
            str(out),
            "--cache",
            str(tmp_path / "cache"),
            "--intro-text",
            "Dẫn thơ đã sửa.",
        ]
    )

    assert rc == 0
    job = next(out.glob("job-*"))
    manifest = json.loads((job / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["intro"]["enabled"] is True
    assert manifest["intro"]["text"] == "Dẫn thơ đã sửa."
    assert (job / "intro.wav").exists()
    assert manifest["stages"]["intro"]["status"] == "done"
    assert manifest["state"] == "done"


def _intro_kwargs(tmp_path, **overrides):
    fake = overrides.pop("fake", FakeTTSProvider(duration_s=2.0, cost_usd=0.001))
    kwargs = dict(
        provider=fake,
        voice="fake-voice",
        style="slow",
        takes=1,
        job_dir=tmp_path / "job",
        title="Truyện Kiều",
        author="Nguyễn Du",
        cache=TTSCache(tmp_path / "cache"),
        run_nonce="n",
        provider_name="fake",
        model="fake-model",
        concurrency=1,
    )
    kwargs.update(overrides)
    return fake, kwargs


async def test_run_job_renders_edited_intro_with_derived_narration_style_and_caches(tmp_path):
    fake, kwargs = _intro_kwargs(
        tmp_path,
        style="calm, warm poetic recitation",
        intro_enabled=True,
        intro_text="Dẫn thơ người dùng đã sửa.",
    )

    manifest, _ = await run_job(LUC_BAT, **kwargs)

    assert (tmp_path / "job" / "intro.wav").exists()
    # Intro dùng narration style suy dẫn từ poem style; Take dùng poem style
    assert fake.calls[0][0] == "Dẫn thơ người dùng đã sửa."
    assert fake.calls[0][1] == "fake-voice"
    assert "narration" in fake.calls[0][2].lower()
    assert "recitation" in fake.calls[1][2].lower()
    assert len(fake.calls) == 2
    assert manifest["stages"]["intro"]["status"] == "done"
    assert manifest["intro"]["enabled"] is True
    assert manifest["intro"]["text"] == "Dẫn thơ người dùng đã sửa."
    assert manifest["intro"]["audio"] == "intro.wav"
    assert manifest["intro"]["cost_usd"] == pytest.approx(0.001)
    assert manifest["cost"]["tts"] == pytest.approx(0.002)
    assert manifest["cost"]["text"] == 0.0
    assert manifest["state"] == "done"

    # Chạy Job thứ 2 cùng Dẫn thơ & Giọng -> intro phải cache hit 0đ!
    _, kwargs2 = _intro_kwargs(
        tmp_path,
        fake=fake,
        style="calm, warm poetic recitation",
        intro_enabled=True,
        intro_text="Dẫn thơ người dùng đã sửa.",
    )
    kwargs2["job_dir"] = tmp_path / "job2"
    manifest2, _ = await run_job(LUC_BAT, **kwargs2)
    assert manifest2["intro"]["cached"] is True
    assert manifest2["intro"]["cost_usd"] == 0.0
    assert len(fake.calls) == 3  # chỉ gọi thêm Take của job2, không gọi lại intro


async def test_run_job_segmented_long_poem_stitches_segments(tmp_path):
    stanza = "\n".join(
        [
            "Trăm năm trong cõi người ta",
            "Chữ tài chữ mệnh khéo là ghét nhau",
            "Trải qua một cuộc bể dâu",
            "Những điều trông thấy mà đau đớn lòng",
        ]
    )
    long_poem = "\n\n".join([stanza, stanza, stanza])  # 12 dòng, > 80 Tiếng -> 2 Phân khúc
    fake = FakeTTSProvider(duration_s=1.5, cost_usd=0.001)
    job_dir = tmp_path / "long_job"

    manifest, norm = await run_job(
        long_poem,
        provider=fake,
        voice="fake-voice",
        style="calm recitation",
        takes=1,
        job_dir=job_dir,
        cache=TTSCache(tmp_path / "cache"),
        provider_name="fake",
        model="fake-model",
    )

    assert len(norm.segments) >= 2
    assert len(fake.calls) == len(norm.segments)
    assert manifest["takes"][0]["cost_usd"] == pytest.approx(0.001 * len(norm.segments))
    assert (job_dir / "take1.wav").exists()


async def test_run_job_intro_disabled_makes_no_intro_calls(tmp_path):
    fake, kwargs = _intro_kwargs(tmp_path, intro_enabled=False)

    manifest, _ = await run_job(LUC_BAT, **kwargs)

    assert len(fake.calls) == 1  # chỉ Take, không có intro
    assert manifest["stages"]["intro"]["status"] == "skipped"
    assert manifest["intro"]["enabled"] is False
    assert manifest["state"] == "done"


async def test_run_job_intro_failure_keeps_takes_and_marks_job_failed(tmp_path):
    fake = FakeTTSProvider(
        duration_s=1.0, cost_usd=0.001, fail_on={1: ProviderHTTPError(500, "intro boom")}
    )
    _, kwargs = _intro_kwargs(
        tmp_path, fake=fake, intro_enabled=True, intro_text="Dẫn thơ sẽ lỗi."
    )

    manifest, _ = await run_job(LUC_BAT, **kwargs)

    assert len(manifest["takes"]) == 1
    assert (tmp_path / "job" / "take1.wav").exists()
    assert not (tmp_path / "job" / "intro.wav").exists()
    assert manifest["state"] == "failed"
    assert manifest["stages"]["intro"]["status"] == "failed"
    assert "intro boom" in manifest["stages"]["intro"]["error"]
    assert any(error["stage"] == "intro" for error in manifest["errors"])
    assert manifest["stages"]["takes"]["status"] == "done"
    # Take vẫn được tính tiền dù intro lỗi
    assert manifest["cost"]["tts"] == pytest.approx(0.001)


async def test_run_job_intro_without_text_fails_but_keeps_takes(tmp_path):
    fake, kwargs = _intro_kwargs(
        tmp_path, intro_enabled=True, intro_text=None
    )

    manifest, _ = await run_job(LUC_BAT, **kwargs)

    assert len(fake.calls) == 1  # intro không gọi TTS, chỉ có Take
    assert len(manifest["takes"]) == 1
    assert manifest["state"] == "failed"
    assert manifest["stages"]["intro"]["status"] == "failed"
    assert "chưa có nội dung" in manifest["stages"]["intro"]["error"]

    entries = [
        json.loads(line)
        for line in (tmp_path / "job" / "cost_log.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [entry["stage"] for entry in entries] == ["tts"]
