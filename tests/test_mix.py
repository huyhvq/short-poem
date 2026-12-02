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
    assert dry.intro_delay_sec == 0.0
    assert dry.outro_tail_sec == 0.0
    for name in ("san_khau", "tho_am", "thien_tram"):
        preset = book.get(name)
        assert preset.music_db is not None
        assert preset.reverb is not None
        assert preset.intro_delay_sec == 2.0
        assert preset.outro_tail_sec == 4.0


@pytest.mark.parametrize(
    "field_name,bad_value",
    [
        ("intro_delay_sec", -0.1),
        ("intro_delay_sec", 60.1),
        ("intro_delay_sec", float("nan")),
        ("intro_delay_sec", float("inf")),
        ("outro_tail_sec", -1.0),
        ("outro_tail_sec", 61.0),
        ("outro_tail_sec", float("nan")),
    ],
)
def test_loader_rejects_invalid_intro_outro_bounds(field_name, bad_value):
    book = load_mix_book()
    data = yaml.safe_load(DEFAULT_MIX_PATH.read_text(encoding="utf-8"))["presets"][
        "san_khau"
    ]
    data[field_name] = bad_value

    with pytest.raises(MixPresetError, match=field_name):
        MixPreset.from_dict("san_khau", data, export=book.export)


def test_build_filter_complex_follows_spec_order_and_uses_preset_params():
    preset = load_mix_preset("san_khau")

    graph = build_filter_complex(preset, voice_duration_s=10.0, has_music=True)

    assert "asplit=3" in graph
    assert "aecho" not in graph
    assert graph.index("highpass") < graph.index("loudnorm")
    assert graph.index("loudnorm") < graph.index("asplit=3")
    assert graph.index("asplit=3") < graph.index("afir=irnorm=2")
    assert "volume=-29dB" in graph
    assert graph.index("afir=irnorm=2") < graph.index("volume=-22dB")
    assert graph.index("volume=-22dB") < graph.index("sidechaincompress")
    assert "[music][v_sc]sidechaincompress" in graph
    assert graph.index("sidechaincompress") < graph.index("[ducked][voice]amix=inputs=2")
    assert graph.index("[ducked][voice]amix=inputs=2") < graph.rindex("loudnorm")
    assert graph.rindex("loudnorm") < graph.index("alimiter")
    assert graph.index("alimiter") < graph.rindex("afade=")
    assert "normalize=0" in graph
    assert "threshold=0.05" in graph
    assert "limit=0.891251" in graph
    assert "atrim=0:16" in graph
    assert "afade=t=in:st=0:d=1.5" in graph
    assert "afade=t=out:st=13.6:d=2.4" in graph
    assert graph.count("afade=t=out") == 1
    assert graph.endswith("[final]")


def test_build_filter_complex_clamps_music_fade_in_and_zero_outro_disables_fade():
    preset = load_mix_preset("thien_tram")  # music_fade_in_s = 3.0

    graph = build_filter_complex(
        preset,
        voice_duration_s=8.0,
        has_music=True,
        intro_delay_sec=1.5,
        outro_tail_sec=0.0,
    )

    assert "afade=t=in:st=0:d=1.5" in graph
    assert "afade=t=out" not in graph
    assert "atrim=0:9.5" in graph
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
    assert "asplit" not in graph
    assert "aecho" not in graph
    assert "afir" not in graph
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

    mix_job(
        job_dir,
        preset=preset,
        music_path=music,
        intro_delay_sec=0.0,
        outro_tail_sec=0.0,
    )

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
def test_final_trims_gemini_trailing_silence_between_intro_and_poem(tmp_path):
    # Giả lập intro có 0.6s silence đuôi sẵn từ Gemini và poem có 0.2s silence đầu:
    # ghép Final phải cắt khoảng lặng thừa để tổng dài gần 1.0 + 0.9 + 1.0 = 2.9s (thay vì 3.7s).
    sr = 24000
    intro_pcm = _tone(1.0, freq=330.0, sample_rate=sr) + b"\x00" * (int(0.6 * sr) * 2)
    poem_pcm = b"\x00" * (int(0.2 * sr) * 2) + _tone(1.0, freq=220.0, sample_rate=sr)
    job_dir = _job_with_pcm(tmp_path, poem_pcm, 1.2)
    _write_wav(job_dir / "intro.wav", intro_pcm)
    JobStore(job_dir).update(
        lambda manifest: manifest | {
            "intro": manifest["intro"]
            | {"enabled": True, "text": "Dẫn thơ.", "audio": "intro.wav"}
        }
    )

    manifest = mix_job(job_dir, preset="san_khau_kho")
    assert manifest["final"]["duration_s"] == pytest.approx(2.96, abs=0.15)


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


@requires_ffmpeg
def test_mix_voice_highpass_and_loudnorm_reach_final_when_music_present(tmp_path):
    # Mix voice có cả rumble 35 Hz (dưới highpass 85 Hz) và tone 440 Hz.
    # Nếu thiếu asplit, amix lấy thẳng [0:a] và 35 Hz không bị cắt.
    voice_low = np.frombuffer(_tone(4.0, freq=35.0, amp=0.3), dtype=np.int16)
    voice_mid = np.frombuffer(_tone(4.0, freq=440.0, amp=0.3), dtype=np.int16)
    combined = np.clip(
        voice_low.astype(np.int32) + voice_mid.astype(np.int32), -32767, 32767
    ).astype(np.int16)
    job_dir = _job_with_pcm(tmp_path, combined.tobytes(), 4.0)
    music = tmp_path / "silence_music.wav"
    _write_wav(music, b"\x00" * (4 * 24000 * 2))

    mix_job(
        job_dir,
        preset="san_khau",
        music_path=music,
        intro_delay_sec=0.0,
        outro_tail_sec=0.0,
    )

    samples, rate = _mono_samples(job_dir / "final.wav")
    low_amp = _tone_amplitude(samples, rate, 35.0, 0.5, 3.0)
    mid_amp = _tone_amplitude(samples, rate, 440.0, 0.5, 3.0)
    assert mid_amp > 0.05
    # highpass mặc định của ffmpeg là 2nd-order (-12 dB/oct): 35 Hz < 85 Hz suy giảm ~15 dB.
    assert low_amp < mid_amp * 0.25


@requires_ffmpeg
@pytest.mark.parametrize("preset_name", ["san_khau", "tho_am", "thien_tram"])
def test_mix_reverb_has_no_slapback_echo_spikes_and_is_stereo(tmp_path, preset_name):
    # 1.0s tone + 0.5s pause + 1.0s tone: tránh loudnorm kéo nền im lặng dài quá mức,
    # đồng thời kiểm tra trong khoảng nghỉ không có slapback echo bật lại lớn.
    sr = 24000
    tone_a = _tone(1.0, freq=300.0, amp=0.5, sample_rate=sr)
    gap = b"\x00" * (int(0.5 * sr) * 2)
    tone_b = _tone(1.0, freq=300.0, amp=0.5, sample_rate=sr)
    job_dir = _job_with_pcm(tmp_path, tone_a + gap + tone_b, 2.5)
    music = tmp_path / "silence_music.wav"
    _write_wav(music, b"\x00" * (int(2.5 * sr) * 2))

    mix_job(
        job_dir,
        preset=preset_name,
        music_path=music,
        intro_delay_sec=0.0,
        outro_tail_sec=0.0,
    )

    pcm, out_rate, channels, _ = wav_bytes_to_pcm((job_dir / "final.wav").read_bytes())
    assert channels == 2
    stereo = np.frombuffer(pcm, dtype=np.int16).astype(float).reshape(-1, 2) / 32767.0
    # Room IR stereo làm L/R hơi khác nhau (không còn comb mono y hệt).
    assert np.max(np.abs(stereo[:, 0] - stereo[:, 1])) > 1e-4

    mono = stereo.mean(axis=1)
    tone_rms = _rms(mono[int(0.2 * out_rate) : int(0.9 * out_rate)])
    # Kiểm tra các cửa sổ 30..200 ms ngay sau khi tone_a kết thúc ở 1.00s.
    for start_ms in (1030, 1060, 1100, 1150):
        win = mono[int(start_ms * 0.001 * out_rate) : int((start_ms + 25) * 0.001 * out_rate)]
        assert _rms(win) < tone_rms * 0.12


@requires_ffmpeg
def test_mix_reverb_without_music_uses_ir_input(tmp_path):
    from dataclasses import replace

    job_dir = _job_with_take(tmp_path, duration_s=4.0)
    preset = replace(load_mix_preset("san_khau"), music_db=None)

    manifest = mix_job(job_dir, preset=preset)

    assert manifest["stages"]["mix"]["status"] == "done"
    assert manifest["final"]["music"] is None
    assert (job_dir / "final.wav").exists()
    assert (job_dir / "final.mp3").exists()


@requires_ffmpeg
def test_mix_intro_and_outro_timeline_ducking_looping_and_fade_out(tmp_path):
    from dataclasses import replace

    from pipeline.mix import DuckingSettings

    # Voice = 2.0s @ 220Hz; short BGM = 1.5s @ 1000Hz (must loop across 8.0s total).
    job_dir = _job_with_pcm(tmp_path, _tone(2.0, freq=220.0, amp=0.5), 2.0)
    music = tmp_path / "short_bgm.wav"
    _write_wav(music, _tone(1.5, freq=1000.0, amp=0.35))

    preset = replace(
        load_mix_preset("san_khau"),
        music_db=-10.0,
        music_fade_in_s=0.2,
        reverb=None,
        intro_delay_sec=2.0,
        outro_tail_sec=4.0,
        ducking=DuckingSettings(
            threshold=0.01, ratio=20.0, attack_ms=5.0, release_ms=100.0
        ),
    )

    manifest = mix_job(job_dir, preset=preset, music_path=music)

    assert manifest["intro_delay_sec"] == 2.0
    assert manifest["outro_tail_sec"] == 4.0
    assert manifest["final"]["intro_delay_sec"] == 2.0
    assert manifest["final"]["outro_tail_sec"] == 4.0
    assert manifest["final"]["outro_fade_out_sec"] == pytest.approx(2.4, abs=0.01)
    assert manifest["final"]["duration_s"] == pytest.approx(8.0, abs=0.15)

    samples, rate = _mono_samples(job_dir / "final.wav")
    # [0..2s]: BGM solo, no speech
    assert _tone_amplitude(samples, rate, 220.0, 0.4, 1.6) < 0.005
    intro_bgm = _tone_amplitude(samples, rate, 1000.0, 0.4, 1.6)
    assert intro_bgm > 0.02

    # [2..4s]: speech active, BGM ducked
    assert _tone_amplitude(samples, rate, 220.0, 2.3, 3.7) > 0.05
    ducked_bgm = _tone_amplitude(samples, rate, 1000.0, 2.3, 3.7)
    assert ducked_bgm < intro_bgm * 0.5

    # [4..8s]: BGM solo returns (looped from 1.5s source), then fades out at the end
    outro_bgm_early = _tone_amplitude(samples, rate, 1000.0, 4.4, 5.4)
    assert outro_bgm_early > ducked_bgm * 2.0
    outro_tail = _rms(samples[int(7.8 * rate) : int(8.0 * rate)])
    assert outro_tail < outro_bgm_early * 0.15


@requires_ffmpeg
def test_mix_reverb_tail_decays_into_outro(tmp_path):
    # Voice 1.0s @ 300Hz, silence BGM, thien_tram (rt60_s=0.65), outro_tail_sec=2.0
    sr = 24000
    job_dir = _job_with_pcm(tmp_path, _tone(1.0, freq=300.0, amp=0.5, sample_rate=sr), 1.0)
    music = tmp_path / "silence_bgm.wav"
    _write_wav(music, b"\x00" * (sr * 2))

    manifest = mix_job(
        job_dir,
        preset="thien_tram",
        music_path=music,
        intro_delay_sec=0.5,
        outro_tail_sec=2.0,
    )

    assert manifest["final"]["duration_s"] == pytest.approx(3.5, abs=0.15)
    samples, rate = _mono_samples(job_dir / "final.wav")
    # Speech ends at t2 = 1.5s; immediately after at [1.55..1.75s] reverb tail should still be audible
    speech_rms = _rms(samples[int(0.7 * rate) : int(1.3 * rate)])
    tail_early_rms = _rms(samples[int(1.55 * rate) : int(1.75 * rate)])
    tail_late_rms = _rms(samples[int(2.8 * rate) : int(3.2 * rate)])
    assert speech_rms > 0.05
    assert tail_early_rms > 0.002
    assert tail_late_rms < tail_early_rms * 0.3


@requires_ffmpeg
def test_mix_intro_delay_precedes_spoken_dan_tho(tmp_path):
    # Spoken Dẫn thơ (1.0s @ 330Hz) + 0.9s gap + Bài thơ (1.0s @ 220Hz) = 2.9s vocal
    # With intro_delay_sec=1.5, outro_tail_sec=1.0 -> total 5.4s; Dẫn thơ starts at 1.5s.
    job_dir = _job_with_pcm(tmp_path, _tone(1.0, freq=220.0, amp=0.4), 1.0)
    _write_wav(job_dir / "intro.wav", _tone(1.0, freq=330.0, amp=0.4))
    JobStore(job_dir).update(
        lambda m: m
        | {"intro": m["intro"] | {"enabled": True, "text": "Dẫn thơ.", "audio": "intro.wav"}}
    )
    music = tmp_path / "bgm.wav"
    _write_wav(music, _tone(2.0, freq=1000.0, amp=0.3))

    manifest = mix_job(
        job_dir,
        preset="san_khau",
        music_path=music,
        intro_delay_sec=1.5,
        outro_tail_sec=1.0,
    )

    assert manifest["final"]["duration_s"] == pytest.approx(5.4, abs=0.2)
    samples, rate = _mono_samples(job_dir / "final.wav")
    assert _tone_amplitude(samples, rate, 330.0, 0.2, 1.2) < 0.005
    assert _tone_amplitude(samples, rate, 330.0, 1.7, 2.3) > 0.02
    assert _tone_amplitude(samples, rate, 220.0, 3.6, 4.2) > 0.02


@requires_ffmpeg
def test_cli_mix_accepts_intro_delay_and_outro_tail(tmp_path, capsys):
    job_dir = _job_with_take(tmp_path, duration_s=2.0)
    music = tmp_path / "bgm.wav"
    _write_wav(music, _tone(2.0, freq=800.0, amp=0.25))

    rc = mix_main(
        [
            str(job_dir),
            "--preset",
            "san_khau",
            "--music",
            str(music),
            "--intro-delay",
            "1.5",
            "--outro-tail",
            "2.5",
        ]
    )

    assert rc == 0
    manifest = JobStore(job_dir).read()
    assert manifest["intro_delay_sec"] == 1.5
    assert manifest["outro_tail_sec"] == 2.5
    assert manifest["final"]["duration_s"] == pytest.approx(6.0, abs=0.15)
    assert manifest["final"]["outro_fade_out_sec"] == pytest.approx(1.5, abs=0.01)
