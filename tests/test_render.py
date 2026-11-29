import json

import pytest

from pipeline.cache import TTSCache
from pipeline.fakes import FakeTTSProvider
from pipeline.render import main, provider_error_message, run_job
from pipeline.tts import ProviderHTTPError

LUC_BAT = "Trăm năm trong cõi người ta\nChữ tài chữ mệnh khéo là ghét nhau"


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


async def test_cache_hit_on_rerun(tmp_path):
    fake = FakeTTSProvider()
    cache = TTSCache(tmp_path / "cache")
    kwargs = dict(
        provider=fake,
        voice="v",
        style="s",
        takes=2,
        cache=cache,
        run_nonce="n",
        provider_name="fake",
        model="m",
    )

    await run_job(LUC_BAT, job_dir=tmp_path / "a", **kwargs)
    second, _ = await run_job(LUC_BAT, job_dir=tmp_path / "b", **kwargs)

    assert len(fake.calls) == 2  # lần 2 đọc cache, không gọi provider
    assert all(t["cached"] for t in second["takes"])
    assert second["cost_usd"] == 0.0  # cache hit không tính tiền lại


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
