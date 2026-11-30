"""Preset mix + Final export — loader, filter graph, orchestration, ffmpeg integration."""

import json
import shutil
import subprocess

import numpy as np
import pytest
import yaml

from pipeline.audio import pcm_to_wav_bytes, wav_bytes_to_pcm, wav_duration_s
from pipeline.jobstore import JobStore
from pipeline.mix import (
    DEFAULT_MIX_PATH,
    MixError,
    MixPreset,
    MixPresetError,
    build_filter_complex,
    load_mix_book,
    load_mix_preset,
    main as mix_main,
    mix_job,
)

requires_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg"), reason="cần ffmpeg"
)


def _tone(
    seconds: float, freq: float = 220.0, amp: float = 0.25, sample_rate: int = 24000
) -> bytes:
    t = np.arange(int(seconds * sample_rate)) / sample_rate
    return (amp * 32767 * np.sin(2 * np.pi * freq * t)).astype(np.int16).tobytes()


def _write_wav(
    path, pcm: bytes, sample_rate: int = 24000, channels: int = 1, sampwidth: int = 2
) -> None:
    path.write_bytes(pcm_to_wav_bytes(pcm, sample_rate, channels, sampwidth))


def _job_with_pcm(tmp_path, pcm: bytes, duration_s: float):
    job_dir = tmp_path / "job"
    store = JobStore(job_dir)
    store.create(job_id="job")
    _write_wav(job_dir / "take1.wav", pcm)

    def add_take(manifest):
        manifest["takes"] = [
            {
                "index": 0,
                "take_id": "t0",
                "audio": "take1.wav",
                "duration_s": duration_s,
                "cost_usd": 0.0,
            }
        ]
        manifest["selected_take"] = 0
        manifest["state"] = "done"
        return manifest

    store.update(add_take)
    return job_dir


def _job_with_take(tmp_path, *, duration_s: float = 10.0, freq: float = 220.0):
    return _job_with_pcm(
        tmp_path, _tone(duration_s, freq), duration_s
    )


def test_mix_book_has_four_presets_and_export_settings():
    book = load_mix_book()

    assert set(book.presets) == {"san_khau", "tho_am", "thien_tram", "san_khau_kho"}
    assert book.selected == "san_khau"
    assert book.export.sample_rate == 48000
    assert book.export.channels == 2
    assert book.export.mp3_bitrate == "320k"

    dry = book.get("san_khau_kho")
    assert dry.music_db is None
    assert dry.reverb is None
    for name in ("san_khau", "tho_am", "thien_tram"):
        preset = book.get(name)
        assert preset.music_db is not None
        assert preset.reverb is not None


def test_build_filter_complex_follows_spec_order_and_uses_preset_params():
    preset = load_mix_preset("san_khau")

    graph = build_filter_complex(preset, voice_duration_s=10.0, has_music=True)

    assert graph.index("highpass") < graph.index("loudnorm")
    assert graph.index("volume=-22dB") < graph.index("sidechaincompress")
    assert graph.index("sidechaincompress") < graph.index("amix=inputs=2")
    assert graph.index("amix=inputs=2") < graph.index("aecho")
    assert graph.index("aecho") < graph.rindex("loudnorm")
    assert graph.rindex("loudnorm") < graph.index("alimiter")
    assert graph.index("alimiter") < graph.rindex("afade=")
    assert "normalize=0" in graph
    assert "threshold=0.05" in graph
    assert "38|57" in graph
    assert "limit=0.891251" in graph
    assert "atrim=0:10" in graph
    assert "afade=t=out:st=7.5:d=2.5" in graph
    assert graph.endswith("[final]")


def test_loader_rejects_preset_missing_music_db():
    book = load_mix_book()
    data = yaml.safe_load(DEFAULT_MIX_PATH.read_text(encoding="utf-8"))["presets"][
        "san_khau"
    ]
    del data["music_db"]

    with pytest.raises(MixPresetError, match="music_db"):
        MixPreset.from_dict("san_khau", data, export=book.export)


def test_loader_rejects_unknown_selected(tmp_path):
    raw = yaml.safe_load(DEFAULT_MIX_PATH.read_text(encoding="utf-8"))
    raw["selected"] = "khong_co"
    path = tmp_path / "mix.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")

    with pytest.raises(MixPresetError, match="selected"):
        load_mix_book(path)


def test_dry_preset_graph_skips_music_sidechain_and_reverb():
    graph = build_filter_complex(
        load_mix_preset("san_khau_kho"), voice_duration_s=10.0, has_music=False
    )

    assert "[1:a]" not in graph
    assert "volume=" not in graph
    assert "sidechaincompress" not in graph
    assert "amix" not in graph
    assert "aecho" not in graph
    assert "highpass" in graph
    assert "alimiter" in graph
    assert graph.endswith("[final]")


@requires_ffmpeg
def test_mix_job_dry_preset_writes_48k_stereo_wav_and_mp3(tmp_path):
    job_dir = _job_with_take(tmp_path)

    manifest = mix_job(job_dir, preset="san_khau_kho")

    assert manifest["stages"]["mix"]["status"] == "done"
    assert manifest["state"] == "done"
    assert manifest["errors"] == []
    final = manifest["final"]
    assert final["preset"] == "san_khau_kho"
    assert final["take_index"] == 0
    assert final["wav"] == "final.wav"
    assert final["mp3"] == "final.mp3"
    assert final["music"] is None
    assert (job_dir / "final.wav").exists()
    assert (job_dir / "final.mp3").exists()

    pcm, rate, channels, sampwidth = wav_bytes_to_pcm(
        (job_dir / "final.wav").read_bytes()
    )
    assert (rate, channels, sampwidth) == (48000, 2, 2)
    assert wav_duration_s(pcm, rate, channels, sampwidth) == pytest.approx(
        10.0, abs=0.1
    )

    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=bit_rate,sample_rate,channels",
            "-of",
            "json",
            str(job_dir / "final.mp3"),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    mp3 = json.loads(probe.stdout)["streams"][0]
    assert int(mp3["sample_rate"]) == 48000
    assert int(mp3["channels"]) == 2
    assert int(mp3["bit_rate"]) == pytest.approx(320000, rel=0.05)


@requires_ffmpeg
def test_missing_music_fails_with_path_keeps_takes_then_remixes(tmp_path):
    job_dir = _job_with_take(tmp_path)
    take_before = (job_dir / "take1.wav").read_bytes()
    missing = tmp_path / "music" / "missing.m4a"

    with pytest.raises(MixError) as exc_info:
        mix_job(job_dir, preset="san_khau", music_path=missing)

    assert str(missing) in str(exc_info.value)
    manifest = JobStore(job_dir).read()
    assert manifest["state"] == "partial"
    assert manifest["stages"]["mix"]["status"] == "failed"
    assert manifest["takes"]
    assert manifest["final"] is None
    assert any(error["stage"] == "mix" for error in manifest["errors"])
    assert (job_dir / "take1.wav").read_bytes() == take_before

    music = tmp_path / "music.wav"
    _write_wav(music, _tone(10.0, freq=1000.0))
    manifest = mix_job(job_dir, preset="san_khau", music_path=music)

    assert manifest["state"] == "done"
    assert manifest["final"]["preset"] == "san_khau"
    assert manifest["final"]["music"] == str(music)
    assert (job_dir / "final.wav").exists()
    assert not any(error["stage"] == "mix" for error in manifest["errors"])


def _mono_samples(wav_path):
    pcm, rate, channels, _ = wav_bytes_to_pcm(wav_path.read_bytes())
    data = np.frombuffer(pcm, dtype=np.int16).astype(float) / 32767.0
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data, rate


def _rms(samples) -> float:
    return float(np.sqrt(np.mean(np.square(samples))))


@requires_ffmpeg
@pytest.mark.parametrize(
    "preset_name", ["san_khau", "tho_am", "thien_tram", "san_khau_kho"]
)
def test_final_hits_master_loudness_and_true_peak(tmp_path, preset_name):
    job_dir = _job_with_take(tmp_path)
    preset = load_mix_preset(preset_name)
    kwargs = {}
    if preset.music_db is not None:
        music = tmp_path / "music.wav"
        _write_wav(music, _tone(10.0, freq=500.0))
        kwargs["music_path"] = music

    manifest = mix_job(job_dir, preset=preset_name, **kwargs)

    assert manifest["final"]["lufs"] == pytest.approx(-14.0, abs=1.0)
    assert manifest["final"]["true_peak_db"] is not None
    assert manifest["final"]["true_peak_db"] <= -0.5

    pcm, rate, channels, sampwidth = wav_bytes_to_pcm(
        (job_dir / "final.wav").read_bytes()
    )
    assert manifest["final"]["duration_s"] == pytest.approx(
        wav_duration_s(pcm, rate, channels, sampwidth), abs=0.01
    )


@requires_ffmpeg
def test_final_fade_out_attenuates_tail(tmp_path):
    job_dir = _job_with_take(tmp_path, duration_s=10.0)

    mix_job(job_dir, preset="san_khau_kho")

    samples, rate = _mono_samples(job_dir / "final.wav")
    mid = _rms(samples[int(4.0 * rate) : int(6.0 * rate)])
    tail = _rms(samples[int(9.9 * rate) : int(10.0 * rate)])
    assert mid > 0
    assert tail < mid * 0.1


def _tone_amplitude(samples, rate: int, freq: float, start_s: float, end_s: float) -> float:
    segment = samples[int(start_s * rate) : int(end_s * rate)]
    t = np.arange(len(segment)) / rate
    return 2.0 * abs(np.dot(segment, np.exp(-2j * np.pi * freq * t))) / len(segment)


@requires_ffmpeg
def test_music_ducks_under_voice_then_returns(tmp_path):
    from dataclasses import replace

    from pipeline.mix import DuckingSettings

    voice = _tone(1.5, freq=220.0, amp=0.5) + b"\x00" * int(4.5 * 24000 * 2)
    job_dir = _job_with_pcm(tmp_path, voice, 6.0)
    music = tmp_path / "music.wav"
    _write_wav(music, _tone(6.0, freq=1000.0, amp=0.3))
    preset = replace(
        load_mix_preset("san_khau"),
        music_db=-10.0,
        reverb=None,
        music_fade_in_s=0.0,
        music_fade_out_s=0.0,
        fade_out_s=0.1,
        ducking=DuckingSettings(
            threshold=0.01, ratio=20.0, attack_ms=5.0, release_ms=100.0
        ),
    )

    mix_job(job_dir, preset=preset, music_path=music)

    samples, rate = _mono_samples(job_dir / "final.wav")
    ducked = _tone_amplitude(samples, rate, 1000.0, 0.2, 0.8)
    free = _tone_amplitude(samples, rate, 1000.0, 3.0, 3.6)
    assert free > 0.01
    assert ducked < free * 0.5


@requires_ffmpeg
def test_final_joins_intro_with_point_nine_second_gap(tmp_path):
    job_dir = _job_with_pcm(tmp_path, _tone(1.0, freq=220.0), 1.0)
    _write_wav(job_dir / "intro.wav", _tone(2.0, freq=330.0))
    JobStore(job_dir).update(
        lambda manifest: manifest | {
            "intro": manifest["intro"]
            | {"enabled": True, "text": "Dẫn thơ.", "audio": "intro.wav"}
        }
    )

    manifest = mix_job(job_dir, preset="san_khau_kho")

    assert manifest["final"]["duration_s"] == pytest.approx(3.9, abs=0.1)
    samples, rate = _mono_samples(job_dir / "final.wav")
    assert _rms(samples[int(2.05 * rate) : int(2.35 * rate)]) < 0.001
    assert _tone_amplitude(samples, rate, 330.0, 0.2, 1.5) > 0.01
    assert _tone_amplitude(samples, rate, 220.0, 3.0, 3.8) > 0.01


@requires_ffmpeg
async def test_remix_reads_files_and_never_calls_tts(tmp_path):
    from pipeline.fakes import FakeTTSProvider
    from pipeline.render import run_job

    fake = FakeTTSProvider(duration_s=1.0, cost_usd=0.001)
    job_dir = tmp_path / "job"
    rendered, _ = await run_job(
        "Trăm năm trong cõi người ta\nChữ tài chữ mệnh khéo là ghét nhau",
        provider=fake,
        voice="v",
        style="s",
        takes=1,
        job_dir=job_dir,
        cache=None,
        run_nonce="n",
        provider_name="fake",
        model="m",
    )
    assert len(fake.calls) == 1
    cost_before = rendered["cost"]["total"]

    first = mix_job(job_dir, preset="san_khau_kho")
    second = mix_job(job_dir, preset="san_khau_kho")

    assert len(fake.calls) == 1  # mix/remix chỉ đọc WAV, không gọi TTS
    assert second["cost"]["total"] == cost_before
    assert second["state"] == "done"
    assert second["takes"] == first["takes"]
    assert second["final"]["preset"] == "san_khau_kho"


@requires_ffmpeg
def test_mix_uses_selected_take_over_other_takes(tmp_path):
    job_dir = tmp_path / "job"
    store = JobStore(job_dir)
    store.create(job_id="job")
    _write_wav(job_dir / "take1.wav", _tone(1.0, freq=220.0))
    _write_wav(job_dir / "take2.wav", _tone(3.0, freq=330.0))

    def add_takes(manifest):
        manifest["takes"] = [
            {"index": 0, "take_id": "a", "audio": "take1.wav", "duration_s": 1.0},
            {"index": 1, "take_id": "b", "audio": "take2.wav", "duration_s": 3.0},
        ]
        manifest["selected_take"] = 1
        manifest["state"] = "done"
        return manifest

    store.update(add_takes)

    manifest = mix_job(job_dir, preset="san_khau_kho")

    assert manifest["final"]["take_index"] == 1
    assert manifest["final"]["duration_s"] == pytest.approx(3.0, abs=0.1)


def test_mix_without_selected_take_fails_and_keeps_takes(tmp_path):
    job_dir = tmp_path / "job"
    store = JobStore(job_dir)
    store.create(job_id="job")
    _write_wav(job_dir / "take1.wav", _tone(1.0, freq=220.0))
    _write_wav(job_dir / "take2.wav", _tone(1.0, freq=330.0))

    def add_takes(manifest):
        manifest["takes"] = [
            {"index": 0, "take_id": "a", "audio": "take1.wav", "duration_s": 1.0},
            {"index": 1, "take_id": "b", "audio": "take2.wav", "duration_s": 1.0},
        ]
        manifest["state"] = "done"
        return manifest

    store.update(add_takes)

    with pytest.raises(MixError, match="chưa chọn Take"):
        mix_job(job_dir, preset="san_khau_kho")

    manifest = JobStore(job_dir).read()
    assert manifest["state"] == "partial"
    assert manifest["stages"]["mix"]["status"] == "failed"
    assert len(manifest["takes"]) == 2


@requires_ffmpeg
def test_failed_remix_clears_stale_final_pointer(tmp_path):
    job_dir = _job_with_take(tmp_path)
    first = mix_job(job_dir, preset="san_khau_kho")
    assert first["final"]["preset"] == "san_khau_kho"

    with pytest.raises(MixError):
        mix_job(job_dir, preset="san_khau", music_path=tmp_path / "missing.m4a")

    manifest = JobStore(job_dir).read()
    assert manifest["state"] == "partial"
    assert manifest["final"] is None
    assert manifest["takes"]
    # File của lần mix trước không bị xoá, chỉ không còn được manifest quảng cáo.
    assert (job_dir / "final.wav").exists()
    assert (job_dir / "final.mp3").exists()


@requires_ffmpeg
def test_invalid_preset_is_recorded_on_mix_stage_and_keeps_takes(tmp_path):
    job_dir = _job_with_take(tmp_path)

    with pytest.raises(KeyError):
        mix_job(job_dir, preset="khong_co")

    manifest = JobStore(job_dir).read()
    assert manifest["state"] == "partial"
    assert manifest["stages"]["mix"]["status"] == "failed"
    assert manifest["takes"]


def test_missing_ffmpeg_is_recorded_on_mix_stage_and_keeps_takes(tmp_path):
    job_dir = _job_with_take(tmp_path)

    with pytest.raises(MixError, match="ffmpeg"):
        mix_job(
            job_dir,
            preset="san_khau_kho",
            ffmpeg="/definitely/not/ffmpeg",
        )

    manifest = JobStore(job_dir).read()
    assert manifest["state"] == "partial"
    assert manifest["stages"]["mix"]["status"] == "failed"
    assert manifest["takes"]


@requires_ffmpeg
def test_cli_mix_dry_preset(tmp_path, capsys):
    job_dir = _job_with_take(tmp_path)

    rc = mix_main([str(job_dir), "--preset", "san_khau_kho"])

    out = capsys.readouterr().out
    assert rc == 0
    assert "preset=san_khau_kho" in out
    assert "final_wav=final.wav" in out
    assert "final_mp3=final.mp3" in out
    assert (job_dir / "final.wav").exists()
    assert (job_dir / "final.mp3").exists()
