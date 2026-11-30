import json
import os
from datetime import datetime, timezone

from pipeline.jobstore import JobStore
from pipeline.recent import load_recent, main


def _iso(ts: float) -> str:
    return (
        datetime.fromtimestamp(ts, tz=timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _job(root, name: str, **fields):
    store = JobStore(root / name)
    store.create(job_id=name, **fields)
    return store


def test_load_recent_sorts_newest_first(tmp_path):
    jobs = tmp_path / "jobs"
    _job(
        jobs,
        "job-new",
        title="Bài mới",
        created_at="2026-11-30T10:00:00.000Z",
    )
    _job(
        jobs,
        "job-old",
        title="Bài cũ",
        created_at="2026-11-01T10:00:00.000Z",
    )
    _job(
        jobs,
        "job-mid",
        title="Bài giữa",
        created_at="2026-11-15T10:00:00.000Z",
    )

    entries = load_recent(jobs)

    assert [entry.job_id for entry in entries] == ["job-new", "job-mid", "job-old"]
    assert entries[0].title == "Bài mới"
    assert entries[0].state == "queued"
    assert entries[0].cost_usd == 0.0


def test_load_recent_reads_legacy_manifest_safely(tmp_path):
    jobs = tmp_path / "jobs"
    job = jobs / "job-legacy"
    job.mkdir(parents=True)
    manifest = job / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "title": "Truyện Kiều",
                "cost_usd": 0.003,
                "takes": [{"index": 0, "cost_usd": 0.003}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    old_ts = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
    os.utime(manifest, (old_ts, old_ts))

    entries = load_recent(jobs)

    assert len(entries) == 1
    entry = entries[0]
    assert entry.job_id == "job-legacy"
    assert entry.title == "Truyện Kiều"
    assert entry.cost_usd == 0.003
    assert entry.created_at == _iso(old_ts)
    assert entry.state in {"queued", "running", "partial", "done", "failed"}
    assert entry.error == ""


def test_load_recent_reports_broken_manifest(tmp_path):
    jobs = tmp_path / "jobs"
    bad = jobs / "job-bad"
    bad.mkdir(parents=True)
    (bad / "manifest.json").write_text("{not json", encoding="utf-8")

    entries = load_recent(jobs)

    assert len(entries) == 1
    assert entries[0].job_id == "job-bad"
    assert entries[0].state == "failed"
    assert "manifest.json" in entries[0].error


def test_cli_recent_prints_job_state_title_cost(tmp_path, capsys):
    jobs = tmp_path / "jobs"
    _job(
        jobs,
        "job-done",
        title="Mưa xuân",
        created_at="2026-11-30T10:00:00.000Z",
    )

    rc = main(["--jobs", str(jobs)])

    assert rc == 0
    out = capsys.readouterr().out
    assert "job-done" in out
    assert "queued" in out
    assert "Mưa xuân" in out
    assert "0.000000" in out


def test_cli_recent_limit_and_json(tmp_path, capsys):
    jobs = tmp_path / "jobs"
    _job(jobs, "job-a", title="A", created_at="2026-11-01T10:00:00.000Z")
    _job(jobs, "job-b", title="B", created_at="2026-11-02T10:00:00.000Z")

    rc = main(["--jobs", str(jobs), "--limit", "1", "--json"])

    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload) == 1
    assert payload[0]["job_id"] == "job-b"
    assert payload[0]["title"] == "B"
