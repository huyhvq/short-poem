"""Dẫn thơ — prompt, suggest validation, render, ghép 0,9 giây, retry Job."""

import json
from pathlib import Path

import pytest

from pipeline.audio import wav_bytes_to_pcm
from pipeline.fakes import FakeTextProvider, FakeTTSProvider
from pipeline.intro import (
    INTRO_ANGLES,
    IntroJobError,
    IntroSuggestionError,
    build_intro_prompt,
    join_intro_and_poem,
    main,
    normalize_intro_text,
    pcm_duration_s,
    render_intro,
    retry_intro,
    silence_bytes,
    suggest_intro,
    validate_intro,
)
from pipeline.jobstore import JobStore, stage_finished
from pipeline.render import run_job

POEM = "Trăm năm trong cõi người ta\nChữ tài chữ mệnh khéo là ghét nhau"


def test_build_intro_prompt_contains_constraints_and_context():
    prompt = build_intro_prompt(POEM, title="Truyện Kiều", author="Nguyễn Du")

    assert "Bước 1 (Tư duy ngầm, không in ra)" in prompt
    assert "30 – 50 chữ/tiếng" in prompt
    assert "1 đến 3 câu" in prompt
    assert "tiểu sử" in prompt.lower()
    assert "sáo rỗng" in prompt.lower()
    assert "không bắt buộc nhắc" in prompt.lower()
    assert "mời bạn cùng lắng nghe" in prompt.lower()
    assert "Truyện Kiều" in prompt
    assert "Nguyễn Du" in prompt
    assert "Trăm năm trong cõi người ta" in prompt


def test_build_intro_prompt_supports_varied_creative_angles():
    assert len(INTRO_ANGLES) >= 5
    prompts = [
        build_intro_prompt(POEM, title="Truyện Kiều", author="Nguyễn Du", angle=key)
        for key, _ in INTRO_ANGLES
    ]
    assert len(set(prompts)) == len(INTRO_ANGLES)
    assert any("không nhắc tên bài thơ và không nhắc tên tác giả" in p.lower() for p in prompts)


def test_normalize_intro_text_collapses_whitespace_and_strips_quotes():
    raw = "  “Câu một.\n\n  Câu hai. ”  "
    assert normalize_intro_text(raw) == "Câu một. Câu hai."


def test_normalize_intro_text_strips_wrapping_straight_quotes():
    assert normalize_intro_text('"Một câu duy nhất."') == "Một câu duy nhất."


def test_validate_intro_accepts_max_words_and_3_sentences():
    text = " ".join(["từ"] * 48) + " cuối. Hai. Ba."
    assert validate_intro(normalize_intro_text(text)) == normalize_intro_text(text)


def test_validate_intro_rejects_too_many_words():
    text = " ".join(["từ"] * 61) + "."
    with pytest.raises(IntroSuggestionError) as exc_info:
        validate_intro(text)
    assert "60" in str(exc_info.value)


def test_validate_intro_rejects_too_many_sentences():
    text = "Một. Hai. Ba. Bốn."
    with pytest.raises(IntroSuggestionError) as exc_info:
        validate_intro(text)
    assert "1–3 câu" in str(exc_info.value)


def test_validate_intro_rejects_empty():
    with pytest.raises(IntroSuggestionError):
        validate_intro("   ")


async def test_suggest_intro_calls_only_text_provider_and_normalizes():
    text_provider = FakeTextProvider(text='  “Câu một.\nCâu hai.”  ')
    tts = FakeTTSProvider()

    result = await suggest_intro(
        text_provider, POEM, title="Truyện Kiều", author="Nguyễn Du"
    )

    assert result.text == "Câu một. Câu hai."
    assert result.intro_style
    assert len(text_provider.calls) == 1
    assert "Truyện Kiều" in text_provider.calls[0]
    assert tts.calls == []


async def test_suggest_intro_parses_json_draft_and_intro_style():
    json_payload = (
        '```json\n'
        '{"draft": "Ngoài hiên mưa vừa tạnh, lòng người cũng dịu lại đôi phần.", '
        '"intro_style": "Northern Hanoi female voice, soft intimate literary narration, unhurried warm pacing."}\n'
        '```'
    )
    text_provider = FakeTextProvider(text=json_payload)
    result = await suggest_intro(
        text_provider,
        POEM,
        title="Truyện Kiều",
        author="Nguyễn Du",
        style="Northern Hanoi female voice, slow deliberate recitation.",
    )

    assert result.text == "Ngoài hiên mưa vừa tạnh, lòng người cũng dịu lại đôi phần."
    assert (
        result.intro_style
        == "Northern Hanoi female voice, soft intimate literary narration, unhurried warm pacing."
    )
    assert "Northern Hanoi female voice, slow deliberate recitation." in text_provider.calls[0]


async def test_suggest_intro_rejects_model_that_breaks_constraints():
    text_provider = FakeTextProvider(
        text=" ".join(["từ"] * 65) + ".", cost_usd=0.0002
    )

    with pytest.raises(IntroSuggestionError) as exc_info:
        await suggest_intro(text_provider, POEM)

    # Draft bị từ chối nhưng lời gọi đã bill; giữ result để caller ghi cost.
    assert exc_info.value.result is not None
    assert exc_info.value.result.cost.usd == pytest.approx(0.0002)


async def test_render_intro_uses_edited_text_and_same_voice_style():
    tts = FakeTTSProvider()

    result = await render_intro(
        tts, "Nội dung người dùng đã sửa.", voice="vi-voice", style="slow"
    )

    assert tts.calls == [("Nội dung người dùng đã sửa.", "vi-voice", "slow")]
    assert result.duration_s == pytest.approx(2.0)


async def test_render_intro_normalizes_for_ear_and_rejects_bad_tags():
    tts = FakeTTSProvider()
    await render_intro(
        tts,
        "Dẫn thơ: – Năm 2026 [nhạc nhỏ] ngày 30/4...",
        voice="vi-voice",
        style="slow",
    )
    sent_text, _, _ = tts.calls[0]
    assert "Dẫn thơ:" not in sent_text
    assert "[nhạc nhỏ]" not in sent_text
    assert "hai nghìn không trăm hai mươi sáu" in sent_text
    assert "ba mươi tháng tư" in sent_text

    with pytest.raises(ValueError, match="Markup tag"):
        await render_intro(tts, "Câu dẫn <pause 2s>.", voice="vi-voice", style="slow")


def test_silence_bytes_is_exactly_point_nine_seconds():
    gap = silence_bytes(0.9, sample_rate=24000, channels=1, sampwidth=2)
    assert len(gap) == int(0.9 * 24000) * 2 == 43200
    assert gap == b"\x00" * 43200


def test_join_intro_and_poem_inserts_gap_and_preserves_both_parts():
    intro_pcm = bytes([1, 2]) * 24000  # 1 giây
    poem_pcm = bytes([3, 4]) * 12000  # 0.5 giây

    joined = join_intro_and_poem(intro_pcm, poem_pcm, gap_s=0.9)

    gap = silence_bytes(0.9)
    assert joined[: len(intro_pcm)] == intro_pcm
    assert joined[len(intro_pcm) : len(intro_pcm) + len(gap)] == gap
    assert joined[len(intro_pcm) + len(gap) :] == poem_pcm
    assert pcm_duration_s(joined) == pytest.approx(1.0 + 0.9 + 0.5)


def test_join_rejects_negative_gap():
    with pytest.raises(ValueError):
        join_intro_and_poem(b"\x00" * 10, b"\x00" * 10, gap_s=-0.1)


def _make_fake_job(tmp_path: Path):
    return run_job(
        POEM,
        provider=FakeTTSProvider(duration_s=1.0, cost_usd=0.001),
        voice="fake-voice",
        style="slow",
        takes=1,
        job_dir=tmp_path / "job",
        title="Truyện Kiều",
        author="Nguyễn Du",
        cache=None,
        run_nonce="n",
        provider_name="fake",
        model="fake-model",
        intro_enabled=True,
        intro_text="Dẫn thơ cũ.",
        concurrency=1,
    )


async def test_retry_intro_keeps_takes_rerenders_only_intro(tmp_path):
    manifest, _ = await _make_fake_job(tmp_path)
    job_dir = tmp_path / "job"
    take_before = (job_dir / "take1.wav").read_bytes()
    (job_dir / "intro.wav").unlink()

    store = JobStore(job_dir)

    def simulate_intro_failure(current: dict) -> dict:
        stage_finished(current, "intro", error="intro down")
        current["intro"]["text"] = "Dẫn thơ người dùng đã sửa."
        current["state"] = "failed"
        return current

    store.update(simulate_intro_failure)

    tts = FakeTTSProvider(duration_s=1.5, cost_usd=0.002)
    retried = await retry_intro(job_dir, tts_provider=tts)

    # Chỉ một lời gọi TTS cho intro, đúng text đã sửa, cùng Giọng và Style tự sự suy dẫn từ Style bài thơ.
    assert len(tts.calls) == 1
    assert tts.calls[0][0] == "Dẫn thơ người dùng đã sửa."
    assert tts.calls[0][1] == "fake-voice"
    assert "narration" in tts.calls[0][2].lower()
    assert (job_dir / "take1.wav").read_bytes() == take_before
    assert (job_dir / "intro.wav").exists()
    pcm, rate, _, _ = wav_bytes_to_pcm((job_dir / "intro.wav").read_bytes())
    assert pcm_duration_s(pcm, rate) == pytest.approx(1.5)

    assert retried["stages"]["intro"]["status"] == "done"
    assert retried["intro"]["enabled"] is True
    assert retried["intro"]["text"] == "Dẫn thơ người dùng đã sửa."
    assert retried["intro"]["audio"] == "intro.wav"
    assert retried["intro"]["cost_usd"] == pytest.approx(0.002)
    assert retried["state"] == "done"
    assert not any(
        error.get("stage") == "intro" for error in retried["errors"]
    )
    # takes cũ + 2 lần intro (lần render đầu + retry)
    assert retried["cost"]["tts"] == pytest.approx(0.001 + 0.001 + 0.002)


async def test_retry_intro_accepts_explicit_intro_style_override(tmp_path):
    await _make_fake_job(tmp_path)
    job_dir = tmp_path / "job"
    tts = FakeTTSProvider(duration_s=1.2, cost_usd=0.0015)
    custom_intro_style = "Warm intimate Hanoi narration, soft breath, natural conversational cadence."

    retried = await retry_intro(
        job_dir,
        tts_provider=tts,
        text="Dẫn thơ với style riêng.",
        intro_style=custom_intro_style,
    )

    assert tts.calls == [("Dẫn thơ với style riêng.", "fake-voice", custom_intro_style)]
    assert retried["intro"]["style"] == custom_intro_style
    assert retried["intro"]["provider"]["style"] == custom_intro_style


async def test_retry_intro_requires_existing_takes(tmp_path):
    store = JobStore(tmp_path / "empty-job")
    store.create(job_id="empty-job")
    tts = FakeTTSProvider()

    with pytest.raises(IntroJobError):
        await retry_intro(store.job_dir, tts_provider=tts)

    assert tts.calls == []


async def test_retry_intro_failure_records_error_and_keeps_state_failed(tmp_path):
    await _make_fake_job(tmp_path)
    job_dir = tmp_path / "job"
    store = JobStore(job_dir)

    def simulate(current: dict) -> dict:
        stage_finished(current, "intro", error="old")
        current["state"] = "failed"
        return current

    store.update(simulate)
    from pipeline.retry import ProviderHTTPError

    tts = FakeTTSProvider(fail_on={1: ProviderHTTPError(500, "boom")})

    with pytest.raises(ProviderHTTPError):
        await retry_intro(job_dir, tts_provider=tts)

    manifest = store.read()
    assert manifest["state"] == "failed"
    assert manifest["stages"]["intro"]["status"] == "failed"
    assert any(error["stage"] == "intro" for error in manifest["errors"])
    assert manifest["takes"]


async def test_retry_intro_failure_aggregates_attempt_cost(tmp_path):
    await _make_fake_job(tmp_path)
    job_dir = tmp_path / "job"
    store = JobStore(job_dir)
    before = store.read()

    from pipeline.retry import ProviderHTTPError
    from pipeline.types import AttemptRecord, Cost

    failed_attempts = [
        AttemptRecord(
            attempt=0,
            status=500,
            error="boom",
            cost=Cost(usd=0.0007, source="estimated-from-usage"),
        )
    ]
    tts = FakeTTSProvider(
        fail_on={1: ProviderHTTPError(500, "boom", attempts=failed_attempts)}
    )

    with pytest.raises(ProviderHTTPError):
        await retry_intro(job_dir, tts_provider=tts)

    after = store.read()
    assert after["cost"]["attempt_tts"] == pytest.approx(
        before["cost"]["attempt_tts"] + 0.0007
    )
    # Không có lần TTS thành công nên cost billed của Job không đổi.
    assert after["cost"]["tts"] == pytest.approx(before["cost"]["tts"])


def test_cli_suggest_fake_prints_draft(tmp_path, capsys):
    poem = tmp_path / "poem.txt"
    poem.write_text(POEM, encoding="utf-8")

    rc = main(["suggest", str(poem), "--title", "Truyện Kiều", "--author", "Nguyễn Du", "--fake"])

    out = capsys.readouterr().out
    assert rc == 0
    assert "Dẫn thơ" in out
    assert "cost_usd" in out
