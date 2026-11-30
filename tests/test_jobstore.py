import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from pipeline.jobstore import (
    JOB_STATES,
    STAGES,
    JobStore,
    ManifestError,
)


def _increment(manifest: dict) -> None:
    manifest["counter"] = manifest.get("counter", 0) + 1


def _legacy_manifest() -> dict:
    return {
        "title": "Truyện Kiều",
        "author": "Nguyễn Du",
        "provider": "gemini",
        "model": "gemini-3.8-flash-tts",
        "voice": "vi-vn-csagent-2",
        "style": "slow",
        "meter": "luc_bat",
        "syllable_counts": [6, 8],
        "speech_text": "Trăm năm <short pause> trong cõi người TA",
        "takes": [
            {
                "index": 0,
                "take_id": "abc123",
                "cached": False,
                "duration_s": 20.5,
                "cost_usd": 0.003,
                "attempt_cost_usd": 0.004,
                "cost_source": "estimated-from-usage",
                "request_id": "req-1",
                "attempts": [{"attempt": 0, "status": 200}],
            }
        ],
        "cost_usd": 0.003,
        "attempt_cost_usd": 0.004,
        "asr_cost_usd": 0.001,
        "run_nonce": "nonce",
        "warnings": [],
        "selected_take": None,
    }


def test_create_and_read_manifest_v2(tmp_path):
    job_dir = tmp_path / "job-abc"
    store = JobStore(job_dir)

    manifest = store.create(job_id="job-abc", title="Truyện Kiều")

    assert manifest["schema_version"] == 2
    assert manifest["job_id"] == "job-abc"
    assert manifest["created_at"]
    assert manifest["updated_at"]
    assert manifest["created_at"] <= manifest["updated_at"]
    assert manifest["state"] in JOB_STATES
    assert set(manifest["stages"]) == set(STAGES)
    assert set(manifest["stages"]["normalize"]) == {"status", "started", "finished", "error"}
    assert manifest["cost"]["tts"] == 0.0
    assert manifest["cost"]["asr"] == 0.0
    assert manifest["cost"]["text"] == 0.0
    assert manifest["cost"]["total"] == 0.0
    assert manifest["cost_log"] == "cost_log.jsonl"
    assert manifest["errors"] == []
    assert manifest["selected_take"] is None
    assert manifest["selected_mode"] is None
    assert manifest["intro"]["enabled"] is False
    assert manifest["intro"]["cost"] == 0.0
    assert manifest["intro"]["cost_usd"] == 0.0
    assert manifest["final"] is None
    assert json.loads((job_dir / "manifest.json").read_text(encoding="utf-8"))["job_id"] == "job-abc"


def test_update_is_atomic_and_leaves_no_temp_files(tmp_path):
    job_dir = tmp_path / "job"
    store = JobStore(job_dir)
    store.create(job_id="job")

    store.update(lambda manifest: manifest.__setitem__("title", "Mưa xuân"))

    manifest = store.read()
    assert manifest["title"] == "Mưa xuân"
    assert manifest["created_at"]
    assert manifest["updated_at"]
    assert list(job_dir.glob(".manifest.json.*")) == []
    assert not list(job_dir.glob("*.tmp"))
    # File on disk is complete JSON, never a half-written manifest.
    json.loads((job_dir / "manifest.json").read_text(encoding="utf-8"))


async def test_concurrent_async_updates_do_not_lose_writes(tmp_path):
    job_dir = tmp_path / "job"
    JobStore(job_dir).create(job_id="job")

    async def worker() -> None:
        store = JobStore(job_dir)
        for _ in range(10):
            await store.aupdate(_increment)

    await asyncio.gather(*(worker() for _ in range(4)))

    assert JobStore(job_dir).read()["counter"] == 40


def test_concurrent_thread_updates_do_not_lose_writes(tmp_path):
    job_dir = tmp_path / "job"
    store = JobStore(job_dir)
    store.create(job_id="job")

    barrier = threading.Barrier(4)

    def worker(_: int) -> None:
        local = JobStore(job_dir)
        barrier.wait()
        for _ in range(10):
            local.update(_increment)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(worker, range(4)))

    assert store.read()["counter"] == 40


def test_legacy_manifest_is_normalized(tmp_path):
    job_dir = tmp_path / "job-legacy"
    job_dir.mkdir()
    (job_dir / "manifest.json").write_text(
        json.dumps(_legacy_manifest(), ensure_ascii=False), encoding="utf-8"
    )

    manifest = JobStore(job_dir).read()

    assert manifest["schema_version"] == 2
    assert manifest["job_id"] == "job-legacy"
    assert manifest["state"] in JOB_STATES
    assert manifest["created_at"]
    assert set(manifest["stages"]) == set(STAGES)
    assert manifest["takes"][0]["audio"] == "take1.wav"
    assert manifest["takes"][0]["provider"]["name"] == "gemini"
    assert manifest["takes"][0]["provider"]["request_id"] == "req-1"
    assert manifest["takes"][0]["transcript"] is None
    assert "asr_status" not in manifest["takes"][0]  # chưa chấm, không phải ASR lỗi
    assert manifest["takes"][0]["asr_cost_usd"] == 0.0
    assert manifest["takes"][0]["asr_attempt_cost_usd"] == 0.0
    assert manifest["takes"][0]["score"] is None
    assert manifest["takes"][0]["selected"] is False
    assert manifest["cost"]["tts"] == pytest.approx(0.003)
    assert manifest["cost"]["asr"] == pytest.approx(0.001)
    assert manifest["cost"]["total"] == pytest.approx(0.004)
    assert manifest["cost"]["attempt_cost_usd"] == pytest.approx(0.004)
    assert manifest["cost_log"] == "cost_log.jsonl"
    assert manifest["intro"]["enabled"] is False
    assert manifest["final"] is None
    # Unknown/legacy fields are preserved.
    assert manifest["run_nonce"] == "nonce"


def test_legacy_take_with_transcript_gets_asr_status_and_cost(tmp_path):
    job_dir = tmp_path / "job-asr"
    job_dir.mkdir()
    raw = _legacy_manifest()
    raw["takes"][0]["transcript"] = {
        "text": "trăm năm",
        "words": [],
        "cost": {"usd": 0.002, "source": "estimated-from-usage"},
        "request_id": "asr-1",
    }
    (job_dir / "manifest.json").write_text(json.dumps(raw), encoding="utf-8")

    take = JobStore(job_dir).read()["takes"][0]

    assert take["asr_status"] == "ok"
    assert take["asr_cost_usd"] == pytest.approx(0.002)
    assert take["asr_attempt_cost_usd"] == 0.0  # không suy ra chi phí lần chấm cũ


def test_legacy_unscored_take_gets_asr_status_unscored(tmp_path):
    job_dir = tmp_path / "job-asr-failed"
    job_dir.mkdir()
    raw = _legacy_manifest()
    raw["takes"][0]["score"] = {"unscored": True}
    (job_dir / "manifest.json").write_text(json.dumps(raw), encoding="utf-8")

    take = JobStore(job_dir).read()["takes"][0]

    assert take["asr_status"] == "unscored"


def test_legacy_manifest_intro_failure_infers_failed_state(tmp_path):
    job_dir = tmp_path / "job-intro-failed"
    job_dir.mkdir()
    raw = _legacy_manifest()
    raw["stages"] = {
        "normalize": {"status": "done"},
        "intro": {"status": "failed", "error": "intro down"},
        "takes": {"status": "done"},
    }
    (job_dir / "manifest.json").write_text(json.dumps(raw), encoding="utf-8")

    manifest = JobStore(job_dir).read()

    assert manifest["takes"]
    assert manifest["state"] == "failed"


def test_update_preserves_fields_written_by_other_stage(tmp_path):
    job_dir = tmp_path / "job"
    store = JobStore(job_dir)
    store.create(job_id="job", title="Truyện Kiều")
    store.update(
        lambda manifest: manifest["takes"].append(
            {
                "index": 0,
                "take_id": "take-abc",
                "audio": "take1.wav",
                "cost_usd": 0.003,
            }
        )
    )

    def score(manifest: dict) -> None:
        manifest["takes"][0]["score"] = {"total": 0.9}
        manifest["selected_take"] = 0
        manifest["selected_mode"] = "auto"

    store.update(score)

    manifest = store.read()
    assert manifest["takes"][0]["take_id"] == "take-abc"
    assert manifest["takes"][0]["audio"] == "take1.wav"
    assert manifest["takes"][0]["cost_usd"] == pytest.approx(0.003)
    assert manifest["takes"][0]["score"] == {"total": 0.9}
    assert manifest["takes"][0]["selected"] is True


def test_invalid_manifest_reports_path(tmp_path):
    job_dir = tmp_path / "job-bad"
    job_dir.mkdir()
    (job_dir / "manifest.json").write_text("{not json", encoding="utf-8")

    with pytest.raises(ManifestError, match="manifest.json"):
        JobStore(job_dir).read()


def test_missing_manifest_reports_path(tmp_path):
    with pytest.raises(ManifestError, match="manifest.json"):
        JobStore(tmp_path / "job-none").read()
